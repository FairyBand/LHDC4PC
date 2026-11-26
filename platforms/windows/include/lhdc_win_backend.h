/* SPDX-License-Identifier: MIT */
#ifndef LHDC_WIN_BACKEND_H
#define LHDC_WIN_BACKEND_H

#include <stddef.h>
#include <stdint.h>
#include "lhdc_codec_api.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum lhdc_win_transport_kind {
    LHDC_WIN_TRANSPORT_NAMED_PIPE   = 1, /* \\.\pipe\lhdc-codec */
    LHDC_WIN_TRANSPORT_AF_UNIX      = 2, /* Windows 10+ AF_UNIX socket */
    LHDC_WIN_TRANSPORT_TCP_LOOPBACK = 3, /* 127.0.0.1:<port> (e.g. QEMU/WSL2) */
    LHDC_WIN_TRANSPORT_WSL2_VSOCK   = 4, /* Hyper-V / WSL2 AF_VSOCK */
} lhdc_win_transport_kind_t;

typedef struct lhdc_win_config {
    lhdc_win_transport_kind_t transport;
    const char *endpoint;
    uint32_t connect_timeout_ms;
} lhdc_win_config_t;

/**
 * Returns the Windows encoder backend operations table implementing
 * core/include/lhdc_codec_api.h.
 *
 * When compiled with -DLHDC_WIN_HAS_NATIVE_AOT (on Windows x64 or ARM64),
 * returns the in-process Native AOT encoder (no WSL2/QEMU/IPC required).
 * Otherwise returns the IPC transport stub.
 */
const lhdc_encoder_ops_t *lhdc_win_get_encoder_ops(void);

/**
 * WASAPI PCM conversion helpers:
 * Windows audio pipelines typically deliver 24-bit audio as 32-bit containers
 * (S24_32LE / WAVE_FORMAT_EXTENSIBLE) or IEEE float32, whereas Savitech's
 * liblhdcv5.so / liblhdc.so require packed 3-byte little-endian S24LE.
 *
 * sample_count is total samples across all channels (frames * channels).
 * Returns number of bytes written to dst (sample_count * 3).
 */
size_t lhdc_win_pack_s24in32_to_s24le(const int32_t *src, uint8_t *dst, size_t sample_count);
size_t lhdc_win_pack_float32_to_s24le(const float *src, uint8_t *dst, size_t sample_count);

#ifdef __cplusplus
}
#endif

#endif /* LHDC_WIN_BACKEND_H */
