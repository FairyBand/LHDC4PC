/* SPDX-License-Identifier: MIT */
#ifndef LHDC_IPC_H
#define LHDC_IPC_H

#include <stdint.h>
#include "lhdc_a2dp_defs.h"

#define LHDC_IPC_MAGIC   0x4C484443U /* "LHDC" */
#define LHDC_IPC_VERSION 1U

#define LHDC_CODEC_V3 3U
#define LHDC_CODEC_V4 4U
#define LHDC_CODEC_V5 5U

#define LHDC_FLAG_LOSSLESS (1U << 0)
#define LHDC_FLAG_AR       (1U << 1)
#define LHDC_FLAG_JAS      (1U << 2)
#define LHDC_FLAG_META     (1U << 3)
#define LHDC_FLAG_LL       (1U << 4)

enum lhdc_ipc_cmd {
    LHDC_CMD_PING           = 1,
    LHDC_CMD_OPEN           = 2,
    LHDC_CMD_GET_BLOCK_SIZE = 3,
    LHDC_CMD_ENCODE         = 4,
    LHDC_CMD_SET_BITRATE    = 5,
    LHDC_CMD_ADJUST_BITRATE = 6,
    LHDC_CMD_CLOSE          = 7,
};

LHDC_PACKED_BEGIN
typedef struct LHDC_PACKED_ATTR {
    uint32_t magic;
    uint16_t cmd;
    uint16_t flags;
    uint32_t payload_len;
    int32_t  status;
    uint32_t arg0;
    uint32_t arg1;
    uint32_t arg2;
    uint32_t arg3;
} lhdc_ipc_hdr_t;

typedef struct LHDC_PACKED_ATTR {
    uint32_t codec_version;   /* LHDC_CODEC_V3 / V4 / V5 */
    uint32_t sample_rate;     /* 44100, 48000, 96000, 192000 */
    uint32_t bits_per_sample; /* 16, 24 (packed 3-byte S24LE), 32 */
    uint32_t bitrate_inx;     /* 0..13 (9=AUTO) */
    uint32_t max_bitrate_inx; /* 0..13 */
    uint32_t min_bitrate_inx; /* 0..13 */
    uint32_t mtu;             /* e.g. 672, 1021 */
    uint32_t interval;        /* 10 or 20 ms */
    uint32_t feature_flags;   /* LHDC_FLAG_* */
} lhdc_open_req_t;

typedef struct LHDC_PACKED_ATTR {
    uint32_t samples_per_frame; /* per channel */
    uint32_t bytes_per_frame;   /* stereo interleaved PCM bytes */
    uint32_t bitrate_kbps;
} lhdc_open_resp_t;
LHDC_PACKED_END

#endif /* LHDC_IPC_H */
