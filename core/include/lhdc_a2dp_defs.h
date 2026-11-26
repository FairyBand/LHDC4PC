/* SPDX-License-Identifier: MIT */
#ifndef LHDC_A2DP_DEFS_H
#define LHDC_A2DP_DEFS_H

#include <stdint.h>

#ifdef _MSC_VER
#define LHDC_PACKED_BEGIN __pragma(pack(push, 1))
#define LHDC_PACKED_END   __pragma(pack(pop))
#define LHDC_PACKED_ATTR
#else
#define LHDC_PACKED_BEGIN
#define LHDC_PACKED_END
#define LHDC_PACKED_ATTR __attribute__((packed))
#endif

/* Savitech LHDC A2DP Vendor / Codec IDs (little-endian on wire) */
#define LHDC_VENDOR_ID          0x0000053AU
#define LHDCV5_CODEC_ID         0x4C35U
#define LHDCV3_CODEC_ID         0x4C33U

/* LHDC V5 Capabilities (Bytes 9..13 in A2DP Media Codec Capabilities IE) */
#define LHDCV5_FREQ_192000      0x01U
#define LHDCV5_FREQ_96000       0x04U
#define LHDCV5_FREQ_48000       0x10U
#define LHDCV5_FREQ_44100       0x20U

#define LHDCV5_BIT_FMT_32       0x01U
#define LHDCV5_BIT_FMT_24       0x02U
#define LHDCV5_BIT_FMT_16       0x04U

#define LHDCV5_MAX_BR_MASK      0x30U
#define LHDCV5_MAX_BR_1000      0x00U
#define LHDCV5_MAX_BR_400       0x10U
#define LHDCV5_MAX_BR_500       0x20U
#define LHDCV5_MAX_BR_900       0x30U

#define LHDCV5_MIN_BR_MASK      0xC0U
#define LHDCV5_MIN_BR_64        0x00U
#define LHDCV5_MIN_BR_160       0x40U
#define LHDCV5_MIN_BR_256       0x80U
#define LHDCV5_MIN_BR_400       0xC0U

#define LHDCV5_VER_1            0x01U
#define LHDCV5_FRAME_LEN_5MS    0x10U

#define LHDCV5_FEAT_AR          0x01U
#define LHDCV5_FEAT_JAS         0x02U
#define LHDCV5_FEAT_META        0x04U
#define LHDCV5_FEAT_LL_RAW      0x20U
#define LHDCV5_FEAT_LL          0x40U
#define LHDCV5_FEAT_LOSSLESS    0x80U

/* LHDC V3/V4 Capabilities (Bytes 9..11 in A2DP Media Codec Capabilities IE) */
#define LHDCV3_FREQ_96000       0x01U
#define LHDCV3_FREQ_88200       0x02U
#define LHDCV3_FREQ_48000       0x04U
#define LHDCV3_FREQ_44100       0x08U

#define LHDCV3_BIT_FMT_24       0x10U
#define LHDCV3_BIT_FMT_16       0x20U

#define LHDCV3_VER_1            0x01U
#define LHDCV3_MAX_BR_900       0x00U
#define LHDCV3_MAX_BR_500       0x10U
#define LHDCV3_MAX_BR_400       0x20U

LHDC_PACKED_BEGIN
typedef struct LHDC_PACKED_ATTR {
    uint8_t frequency;
    uint8_t bit_depth_and_bitrate;
    uint8_t version_and_frame_len;
    uint8_t features;
    uint8_t new_features;
} lhdc_a2dp_v5_payload_t;

typedef struct LHDC_PACKED_ATTR {
    uint8_t frequency_and_bits;
    uint8_t version_and_bitrate;
    uint8_t features;
} lhdc_a2dp_v3_payload_t;

/* 2-byte LHDC media payload header immediately following the 12-byte RTP header */
typedef struct LHDC_PACKED_ATTR {
    uint8_t frame_count_and_flags;
    uint8_t seq_no;
} lhdc_media_hdr_t;
LHDC_PACKED_END

static inline int lhdc_v5_max_br_bits_to_inx(uint8_t bit_depth_and_bitrate)
{
    switch (bit_depth_and_bitrate & LHDCV5_MAX_BR_MASK) {
    case LHDCV5_MAX_BR_400:  return 5;
    case LHDCV5_MAX_BR_500:  return 6;
    case LHDCV5_MAX_BR_900:  return 7;
    case LHDCV5_MAX_BR_1000:
    default:                 return 8;
    }
}

static inline int lhdc_v5_min_br_bits_to_inx(uint8_t bit_depth_and_bitrate)
{
    switch (bit_depth_and_bitrate & LHDCV5_MIN_BR_MASK) {
    case LHDCV5_MIN_BR_400:  return 5;
    case LHDCV5_MIN_BR_256:  return 3;
    case LHDCV5_MIN_BR_160:  return 1;
    case LHDCV5_MIN_BR_64:
    default:                 return 0;
    }
}

static inline void lhdc_media_hdr_set(lhdc_media_hdr_t *hdr, uint8_t frame_count, uint8_t seq_no)
{
    hdr->frame_count_and_flags = (uint8_t)(frame_count << 2);
    hdr->seq_no = seq_no;
}

#endif /* LHDC_A2DP_DEFS_H */
