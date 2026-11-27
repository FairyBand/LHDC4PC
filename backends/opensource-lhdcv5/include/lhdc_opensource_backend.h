/* SPDX-License-Identifier: MIT */
#ifndef LHDC_OPENSOURCE_BACKEND_H
#define LHDC_OPENSOURCE_BACKEND_H

#include "lhdc_codec_api.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * Returns the pure C99 open-source LHDC V5 encoder operations table
 * (strictly scoped to LHDC_CAP_V5_LOSSY | LHDC_CAP_ABR).
 */
const lhdc_encoder_ops_t *lhdc_opensource_get_encoder_ops(void);

#ifdef __cplusplus
}
#endif

#endif /* LHDC_OPENSOURCE_BACKEND_H */
