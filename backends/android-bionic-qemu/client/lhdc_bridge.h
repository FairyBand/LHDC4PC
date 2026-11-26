/* SPDX-License-Identifier: MIT */
#ifndef LHDC_BRIDGE_H
#define LHDC_BRIDGE_H

#include <stdint.h>
#include <stddef.h>
#include "lhdc_ipc.h"
#include "lhdc_codec_api.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct lhdc_bridge_ctx lhdc_bridge_ctx_t;

lhdc_bridge_ctx_t *lhdc_bridge_connect(const char *sock_path);
void lhdc_bridge_disconnect(lhdc_bridge_ctx_t *ctx);

int lhdc_bridge_ping(lhdc_bridge_ctx_t *ctx);

int lhdc_bridge_open(lhdc_bridge_ctx_t *ctx,
                     const lhdc_open_req_t *cfg,
                     lhdc_open_resp_t *info_out);

int lhdc_bridge_encode(lhdc_bridge_ctx_t *ctx,
                       const void *pcm, uint32_t pcm_bytes,
                       void *out_buf, uint32_t out_buf_cap,
                       uint32_t *written_out, uint32_t *frames_out,
                       uint32_t *bitrate_bps_out);

int lhdc_bridge_set_bitrate(lhdc_bridge_ctx_t *ctx, uint32_t bitrate_inx, uint32_t *bitrate_bps_out);
int lhdc_bridge_adjust_bitrate(lhdc_bridge_ctx_t *ctx, int queue_len, uint32_t *bitrate_bps_out);
int lhdc_bridge_close(lhdc_bridge_ctx_t *ctx);

const lhdc_encoder_ops_t *lhdc_bionic_qemu_get_encoder_ops(void);

#ifdef __cplusplus
}
#endif

#endif /* LHDC_BRIDGE_H */
