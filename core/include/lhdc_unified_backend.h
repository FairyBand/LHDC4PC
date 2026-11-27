/* SPDX-License-Identifier: MIT */
#ifndef LHDC_UNIFIED_BACKEND_H
#define LHDC_UNIFIED_BACKEND_H

#include "lhdc_codec_api.h"

#ifdef __cplusplus
extern "C" {
#endif

/**
 * Resolve and return the active encoder operations table:
 * - If LHDC_FORCE_BACKEND=opensource, always returns the built-in C99
 *   open-source LHDC V5 encoder.
 * - Otherwise attempts to dynamically load liblhdc_native.so (Native AOT)
 *   and verify its vtable; if found and valid, returns it (full OEM features
 *   unlocked), else falls back to the built-in C99 open-source encoder.
 */
const lhdc_encoder_ops_t *lhdc_unified_get_encoder_ops(void);

/** Returns 1 if Native AOT (liblhdc_native.so) is active, 0 if open-source C99. */
int lhdc_unified_is_native_loaded(void);

/** Returns the loaded liblhdc_native.so path, or NULL if using open-source C99. */
const char *lhdc_unified_loaded_path(void);

#ifdef __cplusplus
}
#endif

#endif /* LHDC_UNIFIED_BACKEND_H */
