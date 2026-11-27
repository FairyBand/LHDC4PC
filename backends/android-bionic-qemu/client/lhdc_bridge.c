/* SPDX-License-Identifier: MIT */
#define _GNU_SOURCE
#include "lhdc_bridge.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

struct lhdc_bridge_ctx {
    int fd;
};

static int read_exact(int fd, void *buf, size_t n) {
    uint8_t *p = (uint8_t *)buf;
    size_t got = 0;
    while (got < n) {
        ssize_t r = read(fd, p + got, n - got);
        if (r < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (r == 0) return -1;
        got += (size_t)r;
    }
    return 0;
}

static int write_exact(int fd, const void *buf, size_t n) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t sent = 0;
    while (sent < n) {
        ssize_t w = write(fd, p + sent, n - sent);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        sent += (size_t)w;
    }
    return 0;
}

lhdc_bridge_ctx_t *lhdc_bridge_connect(const char *sock_path) {
    char path_buf[108];
    if (!sock_path || !sock_path[0]) {
        const char *env_sock = getenv("LHDC_CODEC_SOCK");
        if (env_sock && env_sock[0]) {
            snprintf(path_buf, sizeof(path_buf), "%s", env_sock);
        } else {
            const char *xdg = getenv("XDG_RUNTIME_DIR");
            snprintf(path_buf, sizeof(path_buf), "%s/lhdc-codec.sock", xdg ? xdg : "/tmp");
        }
        sock_path = path_buf;
    }

    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return NULL;

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", sock_path);

    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        close(fd);
        return NULL;
    }

    lhdc_bridge_ctx_t *ctx = (lhdc_bridge_ctx_t *)calloc(1, sizeof(*ctx));
    if (!ctx) {
        close(fd);
        return NULL;
    }
    ctx->fd = fd;
    return ctx;
}

void lhdc_bridge_disconnect(lhdc_bridge_ctx_t *ctx) {
    if (!ctx) return;
    if (ctx->fd >= 0) close(ctx->fd);
    free(ctx);
}

static int rpc_call(lhdc_bridge_ctx_t *ctx,
                    uint16_t cmd,
                    uint32_t arg0,
                    const void *req_payload, uint32_t req_len,
                    lhdc_ipc_hdr_t *resp_hdr,
                    void *resp_payload, uint32_t resp_cap) {
    if (!ctx || ctx->fd < 0) return -EINVAL;

    lhdc_ipc_hdr_t req;
    memset(&req, 0, sizeof(req));
    req.magic = LHDC_IPC_MAGIC;
    req.cmd = cmd;
    req.payload_len = req_len;
    req.arg0 = arg0;

    if (write_exact(ctx->fd, &req, sizeof(req)) != 0) return -EIO;
    if (req_len > 0 && write_exact(ctx->fd, req_payload, req_len) != 0) return -EIO;

    lhdc_ipc_hdr_t resp;
    if (read_exact(ctx->fd, &resp, sizeof(resp)) != 0) return -EIO;
    if (resp.magic != LHDC_IPC_MAGIC) return -EPROTO;

    if (resp.payload_len > 0) {
        if (resp.payload_len <= resp_cap && resp_payload) {
            if (read_exact(ctx->fd, resp_payload, resp.payload_len) != 0) return -EIO;
        } else {
            uint8_t sink[512];
            uint32_t left = resp.payload_len;
            while (left > 0) {
                uint32_t chunk = left > sizeof(sink) ? sizeof(sink) : left;
                if (read_exact(ctx->fd, sink, chunk) != 0) return -EIO;
                left -= chunk;
            }
            if (resp_hdr) *resp_hdr = resp;
            return -ENOBUFS;
        }
    }
    if (resp_hdr) *resp_hdr = resp;
    return resp.status;
}

int lhdc_bridge_ping(lhdc_bridge_ctx_t *ctx) {
    lhdc_ipc_hdr_t resp;
    int rc = rpc_call(ctx, LHDC_CMD_PING, 0, NULL, 0, &resp, NULL, 0);
    if (rc != 0) return rc;
    return (resp.arg0 == LHDC_IPC_VERSION) ? 0 : -EPROTO;
}

int lhdc_bridge_open(lhdc_bridge_ctx_t *ctx,
                     const lhdc_open_req_t *cfg,
                     lhdc_open_resp_t *info_out) {
    if (!cfg || !info_out) return -EINVAL;
    lhdc_ipc_hdr_t resp;
    return rpc_call(ctx, LHDC_CMD_OPEN, 0, cfg, sizeof(*cfg), &resp, info_out, sizeof(*info_out));
}

int lhdc_bridge_encode(lhdc_bridge_ctx_t *ctx,
                       const void *pcm, uint32_t pcm_bytes,
                       void *out_buf, uint32_t out_buf_cap,
                       uint32_t *written_out, uint32_t *frames_out,
                       uint32_t *bitrate_bps_out) {
    lhdc_ipc_hdr_t resp;
    int rc = rpc_call(ctx, LHDC_CMD_ENCODE, 0, pcm, pcm_bytes, &resp, out_buf, out_buf_cap);
    if (rc == 0) {
        if (written_out) *written_out = resp.arg0;
        if (frames_out) *frames_out = resp.arg1;
        if (bitrate_bps_out) *bitrate_bps_out = resp.arg2;
    }
    return rc;
}

int lhdc_bridge_set_bitrate(lhdc_bridge_ctx_t *ctx, uint32_t bitrate_inx, uint32_t *bitrate_bps_out) {
    lhdc_ipc_hdr_t resp;
    int rc = rpc_call(ctx, LHDC_CMD_SET_BITRATE, bitrate_inx, NULL, 0, &resp, NULL, 0);
    if (rc == 0 && bitrate_bps_out) *bitrate_bps_out = resp.arg0;
    return rc;
}

int lhdc_bridge_adjust_bitrate(lhdc_bridge_ctx_t *ctx, int queue_len, uint32_t *bitrate_bps_out) {
    lhdc_ipc_hdr_t resp;
    int rc = rpc_call(ctx, LHDC_CMD_ADJUST_BITRATE, (uint32_t)queue_len, NULL, 0, &resp, NULL, 0);
    if (rc == 0 && bitrate_bps_out) *bitrate_bps_out = resp.arg0;
    return rc;
}

int lhdc_bridge_close(lhdc_bridge_ctx_t *ctx) {
    lhdc_ipc_hdr_t resp;
    return rpc_call(ctx, LHDC_CMD_CLOSE, 0, NULL, 0, &resp, NULL, 0);
}

/* ==================== lhdc_encoder_ops_t Adapter ==================== */

static void *ops_create(const char *endpoint) {
    return lhdc_bridge_connect(endpoint);
}

static void ops_destroy(void *ctx) {
    lhdc_bridge_disconnect((lhdc_bridge_ctx_t *)ctx);
}

static int ops_ping(void *ctx) {
    return lhdc_bridge_ping((lhdc_bridge_ctx_t *)ctx);
}

static int ops_open(void *ctx, const lhdc_encoder_config_t *cfg, lhdc_encoder_info_t *info_out) {
    if (!cfg || !info_out) return -EINVAL;
    lhdc_open_req_t req = {
        .codec_version   = cfg->codec_version,
        .sample_rate     = cfg->sample_rate,
        .bits_per_sample = (uint32_t)cfg->pcm_format,
        .bitrate_inx     = cfg->bitrate_inx,
        .max_bitrate_inx = cfg->max_bitrate_inx,
        .min_bitrate_inx = cfg->min_bitrate_inx,
        .mtu             = cfg->mtu,
        .interval        = cfg->interval_ms,
        .feature_flags   = cfg->feature_flags,
    };
    lhdc_open_resp_t resp;
    int rc = lhdc_bridge_open((lhdc_bridge_ctx_t *)ctx, &req, &resp);
    if (rc == 0) {
        info_out->samples_per_frame = resp.samples_per_frame;
        info_out->bytes_per_frame   = resp.bytes_per_frame;
        info_out->bitrate_bps       = resp.bitrate_kbps;
    }
    return rc;
}

static int ops_encode(void *ctx,
                      const void *pcm, uint32_t pcm_bytes,
                      void *out_buf, uint32_t out_cap,
                      uint32_t *written_out, uint32_t *frames_out,
                      uint32_t *bitrate_bps_out) {
    return lhdc_bridge_encode((lhdc_bridge_ctx_t *)ctx, pcm, pcm_bytes,
                              out_buf, out_cap, written_out, frames_out, bitrate_bps_out);
}

static int ops_set_bitrate(void *ctx, uint32_t bitrate_inx, uint32_t *bitrate_bps_out) {
    return lhdc_bridge_set_bitrate((lhdc_bridge_ctx_t *)ctx, bitrate_inx, bitrate_bps_out);
}

static int ops_adjust_bitrate(void *ctx, int queue_len, uint32_t *bitrate_bps_out) {
    return lhdc_bridge_adjust_bitrate((lhdc_bridge_ctx_t *)ctx, queue_len, bitrate_bps_out);
}

static int ops_close(void *ctx) {
    return lhdc_bridge_close((lhdc_bridge_ctx_t *)ctx);
}

static const lhdc_encoder_ops_t g_bionic_qemu_ops = {
    .name           = "android-bionic-qemu",
    .create         = ops_create,
    .destroy        = ops_destroy,
    .ping           = ops_ping,
    .open           = ops_open,
    .encode         = ops_encode,
    .set_bitrate    = ops_set_bitrate,
    .adjust_bitrate = ops_adjust_bitrate,
    .close          = ops_close,
    .capabilities   = LHDC_CAP_V5_LOSSY | LHDC_CAP_V5_AR |
                      LHDC_CAP_V5_JAS | LHDC_CAP_V5_META | LHDC_CAP_V5_S32 |
                      LHDC_CAP_V3_V4 | LHDC_CAP_ABR,
};

const lhdc_encoder_ops_t *lhdc_bionic_qemu_get_encoder_ops(void) {
    return &g_bionic_qemu_ops;
}
