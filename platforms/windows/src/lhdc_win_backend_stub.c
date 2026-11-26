/* SPDX-License-Identifier: MIT */
#include "lhdc_win_backend.h"

#include <errno.h>
#include <stddef.h>
#include <stdint.h>

#ifndef ENOSYS
#define ENOSYS 38
#endif

size_t lhdc_win_pack_s24in32_to_s24le(const int32_t *src, uint8_t *dst, size_t sample_count)
{
    if (!src || !dst)
        return 0;

    for (size_t i = 0; i < sample_count; i++) {
        /* Top 24 bits in 32-bit container (WASAPI / S24_32LE standard) */
        int32_t s = src[i] >> 8;
        uint8_t *p = dst + (i * 3U);
        p[0] = (uint8_t)(s & 0xFF);
        p[1] = (uint8_t)((s >> 8) & 0xFF);
        p[2] = (uint8_t)((s >> 16) & 0xFF);
    }
    return sample_count * 3U;
}

size_t lhdc_win_pack_float32_to_s24le(const float *src, uint8_t *dst, size_t sample_count)
{
    if (!src || !dst)
        return 0;

    for (size_t i = 0; i < sample_count; i++) {
        float x = src[i];
        if (x > 1.0f) x = 1.0f;
        if (x < -1.0f) x = -1.0f;
        int32_t s = (int32_t)(x * 8388607.0f);
        if (s > 8388607) s = 8388607;
        if (s < -8388608) s = -8388608;
        uint8_t *p = dst + (i * 3U);
        p[0] = (uint8_t)(s & 0xFF);
        p[1] = (uint8_t)((s >> 8) & 0xFF);
        p[2] = (uint8_t)((s >> 16) & 0xFF);
    }
    return sample_count * 3U;
}

/* ==================== Windows Backend Stub ==================== */
/*
 * TODO(windows):
 *   1. Implement lhdc_transport_ops_t using Windows Named Pipes
 *      (\\.\pipe\lhdc-codec), AF_UNIX, or WSL2/QEMU TCP loopback.
 *   2. Speak the binary RPC protocol defined in core/include/lhdc_ipc.h
 *      (LHDC_CMD_PING / OPEN / ENCODE / SET_BITRATE / ADJUST_BITRATE / CLOSE).
 *   3. Wire lhdc_win_get_encoder_ops() into a Windows A2DP Driver / APO /
 *      Alternative A2DP Driver codec plugin, packing 24-bit PCM with
 *      lhdc_win_pack_*_to_s24le() before calling encode().
 */

static void *win_stub_create(const char *endpoint)
{
    (void)endpoint;
    return NULL;
}

static void win_stub_destroy(void *ctx)
{
    (void)ctx;
}

static int win_stub_ping(void *ctx)
{
    (void)ctx;
    return -ENOSYS;
}

static int win_stub_open(void *ctx, const lhdc_encoder_config_t *cfg, lhdc_encoder_info_t *info_out)
{
    (void)ctx;
    (void)cfg;
    (void)info_out;
    return -ENOSYS;
}

static int win_stub_encode(void *ctx,
                           const void *pcm, uint32_t pcm_bytes,
                           void *out_buf, uint32_t out_cap,
                           uint32_t *written_out, uint32_t *frames_out,
                           uint32_t *bitrate_bps_out)
{
    (void)ctx;
    (void)pcm;
    (void)pcm_bytes;
    (void)out_buf;
    (void)out_cap;
    (void)written_out;
    (void)frames_out;
    (void)bitrate_bps_out;
    return -ENOSYS;
}

static int win_stub_set_bitrate(void *ctx, uint32_t bitrate_inx, uint32_t *bitrate_bps_out)
{
    (void)ctx;
    (void)bitrate_inx;
    (void)bitrate_bps_out;
    return -ENOSYS;
}

static int win_stub_adjust_bitrate(void *ctx, int queue_len, uint32_t *bitrate_bps_out)
{
    (void)ctx;
    (void)queue_len;
    (void)bitrate_bps_out;
    return -ENOSYS;
}

static int win_stub_close(void *ctx)
{
    (void)ctx;
    return -ENOSYS;
}

static const lhdc_encoder_ops_t g_win_stub_ops = {
    .name           = "windows-stub",
    .create         = win_stub_create,
    .destroy        = win_stub_destroy,
    .ping           = win_stub_ping,
    .open           = win_stub_open,
    .encode         = win_stub_encode,
    .set_bitrate    = win_stub_set_bitrate,
    .adjust_bitrate = win_stub_adjust_bitrate,
    .close          = win_stub_close,
};

const lhdc_encoder_ops_t *lhdc_win_get_encoder_ops(void)
{
    return &g_win_stub_ops;
}
