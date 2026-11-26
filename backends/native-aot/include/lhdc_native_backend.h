/* SPDX-License-Identifier: MIT */
#ifndef LHDC_NATIVE_BACKEND_H
#define LHDC_NATIVE_BACKEND_H

#include "lhdc_codec_api.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * Returns the in-process Native AOT LHDC encoder operations table.
 * Works on x86_64 and ARM64 (Linux & Windows) without QEMU or IPC.
 */
const lhdc_encoder_ops_t *lhdc_native_aot_get_encoder_ops(void);

#ifdef __cplusplus
}
#endif

#endif /* LHDC_NATIVE_BACKEND_H */
