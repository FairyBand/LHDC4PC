/* SPDX-License-Identifier: MIT */
#ifndef LHDC_CODEC_API_H
#define LHDC_CODEC_API_H

#include <stddef.h>
#include <stdint.h>
#include "lhdc_a2dp_defs.h"
#include "lhdc_ipc.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * PCM sample layout expected by the LHDC encoder libraries.
 *
 * IMPORTANT: For 24-bit audio, both liblhdcv5.so and liblhdc.so require packed
 * 3-byte little-endian samples (S24LE, 6 bytes per stereo frame), NOT 4-byte
 * padded S24_32LE.
 */
enum lhdc_pcm_format {
    LHDC_PCM_S16LE        = 16,
    LHDC_PCM_S24LE_PACKED = 24,
    LHDC_PCM_S32LE        = 32,
};

typedef struct lhdc_encoder_config {
    uint32_t codec_version;   /* LHDC_CODEC_V3 / V4 / V5 */
    uint32_t sample_rate;     /* 44100, 48000, 96000, 192000 */
    enum lhdc_pcm_format pcm_format;
    uint32_t bitrate_inx;     /* 0..13 (9 = AUTO / ABR) */
    uint32_t max_bitrate_inx; /* 0..13 */
    uint32_t min_bitrate_inx; /* 0..13 */
    uint32_t mtu;             /* A2DP payload MTU (excluding RTP + media hdr) */
    uint32_t interval_ms;     /* 10 or 20 ms */
    uint32_t feature_flags;   /* LHDC_FLAG_* */
} lhdc_encoder_config_t;

typedef struct lhdc_encoder_info {
    uint32_t samples_per_frame;
    uint32_t bytes_per_frame;
    uint32_t bitrate_bps;
} lhdc_encoder_info_t;

/**
 * Platform-neutral LHDC encoder backend operations table.
 * Implemented by backends/android-bionic-qemu on Linux and by future
 * Windows / macOS backends.
 */
typedef struct lhdc_encoder_ops {
    const char *name;
    void *(*create)(const char *endpoint);
    void (*destroy)(void *ctx);
    int (*ping)(void *ctx);
    int (*open)(void *ctx, const lhdc_encoder_config_t *cfg, lhdc_encoder_info_t *info_out);
    int (*encode)(void *ctx,
                  const void *pcm, uint32_t pcm_bytes,
                  void *out_buf, uint32_t out_cap,
                  uint32_t *written_out, uint32_t *frames_out,
                  uint32_t *bitrate_bps_out);
    int (*set_bitrate)(void *ctx, uint32_t bitrate_inx, uint32_t *bitrate_bps_out);
    int (*adjust_bitrate)(void *ctx, int queue_len, uint32_t *bitrate_bps_out);
    int (*close)(void *ctx);
} lhdc_encoder_ops_t;

/**
 * Optional byte-stream IPC transport abstraction (Unix socket on Linux,
 * Named Pipe / AF_UNIX / TCP / vsock on Windows).
 */
typedef struct lhdc_transport_ops {
    const char *name;
    void *(*connect)(const char *endpoint, uint32_t timeout_ms);
    void (*disconnect)(void *conn);
    int (*read_exact)(void *conn, void *buf, size_t len);
    int (*write_exact)(void *conn, const void *buf, size_t len);
} lhdc_transport_ops_t;

#ifdef __cplusplus
}
#endif

#endif /* LHDC_CODEC_API_H */
