/* SPDX-License-Identifier: MIT */
#include "lhdc_opensource_backend.h"
#include "lhdcv5_enc.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>

#define OS_MAX_BITRATE_INX LHDC_QUALITY_HIGH1 /* 8 = 1000 kbps */
#define OS_MIN_BITRATE_CAP LHDC_QUALITY_LOW   /* 5 = 400 kbps */
#define OS_ABR_UP_TICKS    250U               /* ~5s at 20ms interval */
#define OS_ABR_DN_TICKS    3U

struct lhdc_os_ctx {
    lhdcv5_enc_t *enc;
    void *enc_mem;
    uint32_t samples_per_frame;
    uint32_t bytes_per_frame;
    uint32_t cur_inx;
    uint32_t min_inx;
    uint32_t max_inx;
    uint32_t up_ticks;
    uint32_t dn_ticks;
    int abr_enabled;
};

static uint32_t map_max_inx(uint32_t req_max)
{
    if (req_max == 0 || req_max > OS_MAX_BITRATE_INX)
        return OS_MAX_BITRATE_INX;
    if (req_max < OS_MIN_BITRATE_CAP)
        return OS_MIN_BITRATE_CAP;
    return req_max;
}

static uint32_t map_min_inx(uint32_t req_min)
{
    if (req_min > OS_MIN_BITRATE_CAP)
        return OS_MIN_BITRATE_CAP;
    return req_min;
}

static void *os_create(const char *endpoint)
{
    (void)endpoint;
    struct lhdc_os_ctx *ctx = (struct lhdc_os_ctx *)calloc(1, sizeof(*ctx));
    if (!ctx)
        return NULL;
    size_t sz = lhdcv5_enc_context_size();
    ctx->enc_mem = calloc(1, sz);
    if (!ctx->enc_mem) {
        free(ctx);
        return NULL;
    }
    return ctx;
}

static void os_close_handle(struct lhdc_os_ctx *ctx)
{
    if (!ctx)
        return;
    ctx->enc = NULL;
    ctx->samples_per_frame = 0;
    ctx->bytes_per_frame = 0;
    ctx->abr_enabled = 0;
    ctx->up_ticks = 0;
    ctx->dn_ticks = 0;
}

static void os_destroy(void *raw)
{
    struct lhdc_os_ctx *ctx = (struct lhdc_os_ctx *)raw;
    if (!ctx)
        return;
    os_close_handle(ctx);
    free(ctx->enc_mem);
    free(ctx);
}

static int os_ping(void *raw)
{
    return raw ? 0 : -EINVAL;
}

static int os_open(void *raw, const lhdc_encoder_config_t *cfg, lhdc_encoder_info_t *info_out)
{
    struct lhdc_os_ctx *ctx = (struct lhdc_os_ctx *)raw;
    if (!ctx || !cfg || !info_out)
        return -EINVAL;

    /* Strictly enforce open-source capability boundaries */
    if (cfg->codec_version != LHDC_CODEC_V5)
        return -ENOTSUP;
    if (cfg->pcm_format != LHDC_PCM_S16LE && cfg->pcm_format != LHDC_PCM_S24LE_PACKED)
        return -ENOTSUP;
    if (cfg->feature_flags & (LHDC_FLAG_LOSSLESS | LHDC_FLAG_AR | LHDC_FLAG_JAS | LHDC_FLAG_META))
        return -ENOTSUP;
    if (cfg->sample_rate != 44100U && cfg->sample_rate != 48000U &&
        cfg->sample_rate != 96000U && cfg->sample_rate != 192000U)
        return -EINVAL;

    os_close_handle(ctx);

    memset(ctx->enc_mem, 0, lhdcv5_enc_context_size());
    ctx->enc = lhdcv5_enc_setup_mem(ctx->enc_mem, LHDC_VERSION_1);
    if (!ctx->enc)
        return -EIO;

    uint32_t max_inx = map_max_inx(cfg->max_bitrate_inx);
    uint32_t min_inx = map_min_inx(cfg->min_bitrate_inx);
    if (min_inx > max_inx)
        min_inx = max_inx;

    int is_abr = (cfg->bitrate_inx == 9U || cfg->bitrate_inx == LHDC_QUALITY_AUTO);
    uint32_t init_inx;
    if (is_abr) {
        init_inx = LHDC_QUALITY_AUTO;
    } else {
        init_inx = (cfg->bitrate_inx > max_inx) ? max_inx : cfg->bitrate_inx;
    }

    uint32_t mtu = cfg->mtu;
    if (mtu < LHDC_MTU_MIN)
        mtu = LHDC_MTU_MIN;
    else if (mtu > LHDC_MTU_MAX)
        mtu = LHDC_MTU_MAX;

    uint32_t interval = (cfg->interval_ms == LHDC_ENC_INTERVAL_10MS)
                            ? LHDC_ENC_INTERVAL_10MS
                            : LHDC_ENC_INTERVAL_20MS;

    int32_t rc = lhdcv5_enc_init_encoder(ctx->enc, cfg->sample_rate,
                                         (uint32_t)cfg->pcm_format,
                                         init_inx, mtu, interval);
    if (rc != LHDC_FRET_SUCCESS) {
        os_close_handle(ctx);
        return (int)rc;
    }

    lhdcv5_enc_set_max_bitrate_index(ctx->enc, max_inx);
    lhdcv5_enc_set_min_bitrate_index(ctx->enc, min_inx);

    uint32_t spf = 0;
    if (lhdcv5_enc_get_block_size(ctx->enc, &spf) != LHDC_FRET_SUCCESS || spf == 0) {
        os_close_handle(ctx);
        return -EIO;
    }

    uint32_t br_kbps = 0;
    lhdcv5_enc_get_last_bitrate(ctx->enc, &br_kbps);

    ctx->samples_per_frame = spf;
    ctx->bytes_per_frame = spf * 2U * ((uint32_t)cfg->pcm_format / 8U);
    ctx->min_inx = min_inx;
    ctx->max_inx = max_inx;
    ctx->abr_enabled = is_abr;
    ctx->cur_inx = is_abr ? LHDC_QUALITY_LOW : init_inx;
    if (ctx->cur_inx < min_inx)
        ctx->cur_inx = min_inx;
    if (ctx->cur_inx > max_inx)
        ctx->cur_inx = max_inx;

    info_out->samples_per_frame = ctx->samples_per_frame;
    info_out->bytes_per_frame   = ctx->bytes_per_frame;
    info_out->bitrate_bps       = br_kbps;
    return 0;
}

static int os_encode(void *raw,
                     const void *pcm, uint32_t pcm_bytes,
                     void *out_buf, uint32_t out_cap,
                     uint32_t *written_out, uint32_t *frames_out,
                     uint32_t *bitrate_bps_out)
{
    struct lhdc_os_ctx *ctx = (struct lhdc_os_ctx *)raw;
    if (!ctx || !ctx->enc || !pcm || !out_buf)
        return -EINVAL;
    if (pcm_bytes < ctx->bytes_per_frame)
        return -EINVAL;

    uint32_t total_written = 0;
    uint32_t total_frames = 0;
    const uint8_t *in_p = (const uint8_t *)pcm;
    uint32_t rem_in = pcm_bytes;

    while (rem_in >= ctx->bytes_per_frame) {
        uint32_t w = 0, f = 0;
        if (total_written >= out_cap)
            return -ENOSPC;
        int32_t rc = lhdcv5_enc_encode(ctx->enc, in_p, ctx->bytes_per_frame,
                                       (uint8_t *)out_buf + total_written,
                                       out_cap - total_written, &w, &f);
        if (rc != LHDC_FRET_SUCCESS)
            return (int)rc;
        total_written += w;
        total_frames += f;
        in_p += ctx->bytes_per_frame;
        rem_in -= ctx->bytes_per_frame;
    }

    if (written_out)
        *written_out = total_written;
    if (frames_out)
        *frames_out = total_frames;
    if (bitrate_bps_out) {
        uint32_t br_kbps = 0;
        lhdcv5_enc_get_last_bitrate(ctx->enc, &br_kbps);
        *bitrate_bps_out = br_kbps;
    }
    return 0;
}

static int os_set_bitrate(void *raw, uint32_t bitrate_inx, uint32_t *bitrate_bps_out)
{
    struct lhdc_os_ctx *ctx = (struct lhdc_os_ctx *)raw;
    if (!ctx || !ctx->enc)
        return -EINVAL;

    int is_abr = (bitrate_inx == 9U || bitrate_inx == LHDC_QUALITY_AUTO);
    uint32_t target = is_abr ? LHDC_QUALITY_AUTO
                             : ((bitrate_inx > ctx->max_inx) ? ctx->max_inx : bitrate_inx);
    int32_t rc = lhdcv5_enc_set_bitrate_index(ctx->enc, target, true);
    if (rc == LHDC_FRET_SUCCESS) {
        ctx->abr_enabled = is_abr;
        ctx->cur_inx = is_abr ? LHDC_QUALITY_LOW : target;
        if (ctx->cur_inx < ctx->min_inx)
            ctx->cur_inx = ctx->min_inx;
        if (ctx->cur_inx > ctx->max_inx)
            ctx->cur_inx = ctx->max_inx;
        ctx->up_ticks = 0;
        ctx->dn_ticks = 0;
    }

    if (bitrate_bps_out) {
        uint32_t br_kbps = 0;
        lhdcv5_enc_get_last_bitrate(ctx->enc, &br_kbps);
        *bitrate_bps_out = br_kbps;
    }
    return (int)rc;
}

static int os_adjust_bitrate(void *raw, int queue_len, uint32_t *bitrate_bps_out)
{
    struct lhdc_os_ctx *ctx = (struct lhdc_os_ctx *)raw;
    if (!ctx || !ctx->enc)
        return -EINVAL;

    int32_t rc = LHDC_FRET_SUCCESS;
    if (ctx->abr_enabled) {
        if (queue_len > 0) {
            ctx->up_ticks = 0;
            ctx->dn_ticks++;
            if (ctx->dn_ticks >= OS_ABR_DN_TICKS && ctx->cur_inx > ctx->min_inx) {
                ctx->cur_inx--;
                ctx->dn_ticks = 0;
                rc = lhdcv5_enc_set_bitrate_index(ctx->enc, ctx->cur_inx, false);
            }
        } else {
            ctx->dn_ticks = 0;
            ctx->up_ticks++;
            if (ctx->up_ticks >= OS_ABR_UP_TICKS && ctx->cur_inx < ctx->max_inx) {
                ctx->cur_inx++;
                ctx->up_ticks = 0;
                rc = lhdcv5_enc_set_bitrate_index(ctx->enc, ctx->cur_inx, false);
            }
        }
    }

    if (bitrate_bps_out) {
        uint32_t br_kbps = 0;
        lhdcv5_enc_get_last_bitrate(ctx->enc, &br_kbps);
        *bitrate_bps_out = br_kbps;
    }
    return (int)rc;
}

static int os_close(void *raw)
{
    struct lhdc_os_ctx *ctx = (struct lhdc_os_ctx *)raw;
    if (!ctx)
        return -EINVAL;
    os_close_handle(ctx);
    return 0;
}

static const lhdc_encoder_ops_t g_opensource_ops = {
    .name           = "opensource-c99",
    .create         = os_create,
    .destroy        = os_destroy,
    .ping           = os_ping,
    .open           = os_open,
    .encode         = os_encode,
    .set_bitrate    = os_set_bitrate,
    .adjust_bitrate = os_adjust_bitrate,
    .close          = os_close,
    .capabilities   = LHDC_CAP_V5_LOSSY | LHDC_CAP_ABR,
};

const lhdc_encoder_ops_t *lhdc_opensource_get_encoder_ops(void)
{
    return &g_opensource_ops;
}
