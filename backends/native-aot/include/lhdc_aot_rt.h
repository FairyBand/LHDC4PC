/* SPDX-License-Identifier: MIT */
#ifndef LHDC_AOT_RT_H
#define LHDC_AOT_RT_H

#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _MSC_VER
#define LHDC_ALIGNAS(n) __declspec(align(n))
#define LHDC_INLINE     __forceinline
#else
#define LHDC_ALIGNAS(n) _Alignas(n)
#define LHDC_INLINE     static inline __attribute__((always_inline))
#endif

typedef union {
    uint8_t  u8[16];
    int8_t   s8[16];
    uint16_t u16[8];
    int16_t  s16[8];
    uint32_t u32[4];
    int32_t  s32[4];
    uint64_t u64[2];
    int64_t  s64[2];
    float    f32[4];
    double   f64[2];
} lhdc_vreg_t;

typedef struct lhdc_cpu {
    uint64_t x[32];     /* x[0..30], x[31] = SP (or 0 when read as XZR) */
    lhdc_vreg_t v[32];  /* 128-bit NEON/FP registers */
    uint8_t  n;
    uint8_t  z;
    uint8_t  c;
    uint8_t  v_flag;
    uint32_t fpcr;
    uint32_t fpsr;
    uint64_t tls[8];
} lhdc_cpu_t;

/* Register accessors */
#define AOT_X(r)      ((r) == 31 ? 0ULL : cpu->x[r])
#define AOT_W(r)      ((uint32_t)AOT_X(r))
#define AOT_SP        (cpu->x[31])
#define AOT_SET_X(r, val) do { uint64_t _aot_v = (uint64_t)(val); if ((r) != 31) cpu->x[r] = _aot_v; } while (0)
#define AOT_SET_W(r, val) do { uint32_t _aot_v = (uint32_t)(val); if ((r) != 31) cpu->x[r] = (uint64_t)_aot_v; } while (0)
#define AOT_SET_SP(val)   do { cpu->x[31] = (uint64_t)(val); } while (0)

/* Unaligned-safe memory helpers */
LHDC_INLINE uint8_t  lhdc_ld8(uint64_t addr)  { return *(const uint8_t *)(uintptr_t)addr; }
LHDC_INLINE uint16_t lhdc_ld16(uint64_t addr) { uint16_t v; memcpy(&v, (const void *)(uintptr_t)addr, 2); return v; }
LHDC_INLINE uint32_t lhdc_ld32(uint64_t addr) { uint32_t v; memcpy(&v, (const void *)(uintptr_t)addr, 4); return v; }
LHDC_INLINE uint64_t lhdc_ld64(uint64_t addr) { uint64_t v; memcpy(&v, (const void *)(uintptr_t)addr, 8); return v; }
LHDC_INLINE lhdc_vreg_t lhdc_ld128(uint64_t addr) {
    lhdc_vreg_t v; memcpy(&v, (const void *)(uintptr_t)addr, 16); return v;
}

LHDC_INLINE void lhdc_st8(uint64_t addr, uint8_t v)   { *(uint8_t *)(uintptr_t)addr = v; }
LHDC_INLINE void lhdc_st16(uint64_t addr, uint16_t v) { memcpy((void *)(uintptr_t)addr, &v, 2); }
LHDC_INLINE void lhdc_st32(uint64_t addr, uint32_t v) { memcpy((void *)(uintptr_t)addr, &v, 4); }
LHDC_INLINE void lhdc_st64(uint64_t addr, uint64_t v) { memcpy((void *)(uintptr_t)addr, &v, 8); }
LHDC_INLINE void lhdc_st128(uint64_t addr, lhdc_vreg_t v) { memcpy((void *)(uintptr_t)addr, &v, 16); }

LHDC_INLINE float lhdc_u32_to_f32(uint32_t u) { float f; memcpy(&f, &u, 4); return f; }
LHDC_INLINE uint32_t lhdc_f32_bits(float f) { uint32_t u; memcpy(&u, &f, 4); return u; }
LHDC_INLINE double lhdc_u64_to_f64(uint64_t u) { double d; memcpy(&d, &u, 8); return d; }
LHDC_INLINE uint64_t lhdc_f64_bits(double d) { uint64_t u; memcpy(&u, &d, 8); return u; }

/* Scalar FP register helpers (zero-extending upper bits per ARMv8 spec) */
LHDC_INLINE void lhdc_set_f32(lhdc_cpu_t *cpu, int r, float f) {
    cpu->v[r].u64[0] = 0;
    cpu->v[r].u64[1] = 0;
    cpu->v[r].f32[0] = f;
}
LHDC_INLINE void lhdc_set_f64(lhdc_cpu_t *cpu, int r, double d) {
    cpu->v[r].u64[1] = 0;
    cpu->v[r].f64[0] = d;
}
LHDC_INLINE void lhdc_set_s32_vec(lhdc_cpu_t *cpu, int r, uint32_t u) {
    cpu->v[r].u64[0] = (uint64_t)u;
    cpu->v[r].u64[1] = 0;
}
LHDC_INLINE void lhdc_set_d64_vec(lhdc_cpu_t *cpu, int r, uint64_t u) {
    cpu->v[r].u64[0] = u;
    cpu->v[r].u64[1] = 0;
}

/* Flag helpers */
LHDC_INLINE void lhdc_set_nz32(lhdc_cpu_t *cpu, uint32_t r) {
    cpu->n = (r >> 31) & 1U;
    cpu->z = (r == 0) ? 1U : 0U;
    cpu->c = 0;
    cpu->v_flag = 0;
}
LHDC_INLINE void lhdc_set_nz64(lhdc_cpu_t *cpu, uint64_t r) {
    cpu->n = (uint8_t)((r >> 63) & 1ULL);
    cpu->z = (r == 0) ? 1U : 0U;
    cpu->c = 0;
    cpu->v_flag = 0;
}

LHDC_INLINE uint32_t lhdc_adds32(lhdc_cpu_t *cpu, uint32_t a, uint32_t b, uint32_t cin) {
    uint64_t sum = (uint64_t)a + (uint64_t)b + (uint64_t)cin;
    uint32_t res = (uint32_t)sum;
    cpu->n = (res >> 31) & 1U;
    cpu->z = (res == 0) ? 1U : 0U;
    cpu->c = (sum >> 32) ? 1U : 0U;
    cpu->v_flag = (uint8_t)((((a ^ res) & (b ^ res)) >> 31) & 1U);
    return res;
}

LHDC_INLINE uint64_t lhdc_adds64(lhdc_cpu_t *cpu, uint64_t a, uint64_t b, uint64_t cin) {
    uint64_t res = a + b + cin;
    cpu->n = (uint8_t)((res >> 63) & 1ULL);
    cpu->z = (res == 0) ? 1U : 0U;
    cpu->c = (cin ? (res <= a) : (res < a)) ? 1U : 0U;
    cpu->v_flag = (uint8_t)((((a ^ res) & (b ^ res)) >> 63) & 1ULL);
    return res;
}

LHDC_INLINE uint32_t lhdc_subs32(lhdc_cpu_t *cpu, uint32_t a, uint32_t b) {
    return lhdc_adds32(cpu, a, ~b, 1U);
}

LHDC_INLINE uint64_t lhdc_subs64(lhdc_cpu_t *cpu, uint64_t a, uint64_t b) {
    return lhdc_adds64(cpu, a, ~b, 1ULL);
}

LHDC_INLINE uint32_t lhdc_sbcs32(lhdc_cpu_t *cpu, uint32_t a, uint32_t b) {
    return lhdc_adds32(cpu, a, ~b, cpu->c);
}

LHDC_INLINE uint64_t lhdc_sbcs64(lhdc_cpu_t *cpu, uint64_t a, uint64_t b) {
    return lhdc_adds64(cpu, a, ~b, cpu->c);
}

LHDC_INLINE void lhdc_fcmp32(lhdc_cpu_t *cpu, float a, float b) {
    if (isnan(a) || isnan(b)) {
        cpu->n = 0; cpu->z = 0; cpu->c = 1; cpu->v_flag = 1;
    } else if (a == b) {
        cpu->n = 0; cpu->z = 1; cpu->c = 1; cpu->v_flag = 0;
    } else if (a < b) {
        cpu->n = 1; cpu->z = 0; cpu->c = 0; cpu->v_flag = 0;
    } else {
        cpu->n = 0; cpu->z = 0; cpu->c = 1; cpu->v_flag = 0;
    }
}

LHDC_INLINE void lhdc_fcmp64(lhdc_cpu_t *cpu, double a, double b) {
    if (isnan(a) || isnan(b)) {
        cpu->n = 0; cpu->z = 0; cpu->c = 1; cpu->v_flag = 1;
    } else if (a == b) {
        cpu->n = 0; cpu->z = 1; cpu->c = 1; cpu->v_flag = 0;
    } else if (a < b) {
        cpu->n = 1; cpu->z = 0; cpu->c = 0; cpu->v_flag = 0;
    } else {
        cpu->n = 0; cpu->z = 0; cpu->c = 1; cpu->v_flag = 0;
    }
}

LHDC_INLINE int lhdc_cond(const lhdc_cpu_t *cpu, int cc) {
    switch (cc) {
    case 0:  return cpu->z == 1;                          /* eq */
    case 1:  return cpu->z == 0;                          /* ne */
    case 2:  return cpu->c == 1;                          /* cs/hs */
    case 3:  return cpu->c == 0;                          /* cc/lo */
    case 4:  return cpu->n == 1;                          /* mi */
    case 5:  return cpu->n == 0;                          /* pl */
    case 6:  return cpu->v_flag == 1;                     /* vs */
    case 7:  return cpu->v_flag == 0;                     /* vc */
    case 8:  return cpu->c == 1 && cpu->z == 0;           /* hi */
    case 9:  return cpu->c == 0 || cpu->z == 1;           /* ls */
    case 10: return cpu->n == cpu->v_flag;                /* ge */
    case 11: return cpu->n != cpu->v_flag;                /* lt */
    case 12: return cpu->z == 0 && cpu->n == cpu->v_flag; /* gt */
    case 13: return cpu->z == 1 || cpu->n != cpu->v_flag; /* le */
    default: return 1;                                    /* al/nv */
    }
}

LHDC_INLINE uint32_t lhdc_ror32(uint32_t v, unsigned r) {
    r &= 31U;
    return r ? ((v >> r) | (v << (32U - r))) : v;
}

LHDC_INLINE uint64_t lhdc_ror64(uint64_t v, unsigned r) {
    r &= 63U;
    return r ? ((v >> r) | (v << (64U - r))) : v;
}

LHDC_INLINE uint32_t lhdc_rbit32(uint32_t v) {
    v = ((v >> 1) & 0x55555555U) | ((v & 0x55555555U) << 1);
    v = ((v >> 2) & 0x33333333U) | ((v & 0x33333333U) << 2);
    v = ((v >> 4) & 0x0F0F0F0FU) | ((v & 0x0F0F0F0FU) << 4);
    v = ((v >> 8) & 0x00FF00FFU) | ((v & 0x00FF00FFU) << 8);
    return (v >> 16) | (v << 16);
}

LHDC_INLINE uint64_t lhdc_rbit64(uint64_t v) {
    return ((uint64_t)lhdc_rbit32((uint32_t)v) << 32) | lhdc_rbit32((uint32_t)(v >> 32));
}

LHDC_INLINE uint32_t lhdc_bswap32(uint32_t v) {
    return ((v & 0x000000FFU) << 24) | ((v & 0x0000FF00U) << 8) |
           ((v & 0x00FF0000U) >> 8)  | ((v & 0xFF000000U) >> 24);
}

LHDC_INLINE uint64_t lhdc_bswap64(uint64_t v) {
    return ((uint64_t)lhdc_bswap32((uint32_t)v) << 32) | lhdc_bswap32((uint32_t)(v >> 32));
}

LHDC_INLINE uint32_t lhdc_clz32(uint32_t v) {
    if (v == 0) return 32U;
    uint32_t c = 0;
    while ((v & 0x80000000U) == 0) { c++; v <<= 1; }
    return c;
}

LHDC_INLINE uint64_t lhdc_clz64(uint64_t v) {
    if (v == 0) return 64ULL;
    uint64_t c = 0;
    while ((v & 0x8000000000000000ULL) == 0) { c++; v <<= 1; }
    return c;
}

/* Saturating FP-to-integer conversions matching ARMv8 semantics */
LHDC_INLINE int32_t lhdc_f64_to_s32(double d) {
    if (isnan(d)) return 0;
    if (d >= 2147483647.0) return INT32_MAX;
    if (d <= -2147483648.0) return INT32_MIN;
    return (int32_t)d;
}
LHDC_INLINE uint32_t lhdc_f64_to_u32(double d) {
    if (isnan(d) || d <= 0.0) return 0;
    if (d >= 4294967295.0) return UINT32_MAX;
    return (uint32_t)d;
}
LHDC_INLINE int64_t lhdc_f64_to_s64(double d) {
    if (isnan(d)) return 0;
    if (d >= 9223372036854775808.0) return INT64_MAX;
    if (d < -9223372036854775808.0) return INT64_MIN;
    return (int64_t)d;
}
LHDC_INLINE uint64_t lhdc_f64_to_u64(double d) {
    if (isnan(d) || d <= 0.0) return 0;
    if (d >= 18446744073709551616.0) return UINT64_MAX;
    return (uint64_t)d;
}

LHDC_INLINE int32_t lhdc_f32_to_s32(float f) { return lhdc_f64_to_s32((double)f); }
LHDC_INLINE uint32_t lhdc_f32_to_u32(float f) { return lhdc_f64_to_u32((double)f); }
LHDC_INLINE int64_t lhdc_f32_to_s64(float f) { return lhdc_f64_to_s64((double)f); }
LHDC_INLINE uint64_t lhdc_f32_to_u64(float f) { return lhdc_f64_to_u64((double)f); }

LHDC_INLINE int64_t lhdc_sat_s32(int64_t v) {
    if (v > INT32_MAX) return INT32_MAX;
    if (v < INT32_MIN) return INT32_MIN;
    return v;
}

LHDC_INLINE int64_t lhdc_smulh(int64_t a, int64_t b) {
#if defined(__SIZEOF_INT128__)
    return (int64_t)(((__int128)a * (__int128)b) >> 64);
#else
    uint64_t ua = (uint64_t)a, ub = (uint64_t)b;
    uint64_t alo = ua & 0xFFFFFFFFULL, ahi = (uint64_t)(a >> 32);
    uint64_t blo = ub & 0xFFFFFFFFULL, bhi = (uint64_t)(b >> 32);
    int64_t p00 = (int64_t)(alo * blo);
    int64_t p01 = (int64_t)alo * (int64_t)(b >> 32);
    int64_t p10 = (int64_t)(a >> 32) * (int64_t)blo;
    int64_t p11 = (int64_t)(a >> 32) * (int64_t)(b >> 32);
    (void)ahi; (void)bhi;
    int64_t mid = ((uint64_t)p00 >> 32) + (p01 & 0xFFFFFFFFLL) + (p10 & 0xFFFFFFFFLL);
    return p11 + (p01 >> 32) + (p10 >> 32) + (mid >> 32);
#endif
}

LHDC_INLINE uint64_t lhdc_umulh(uint64_t a, uint64_t b) {
#if defined(__SIZEOF_INT128__)
    return (uint64_t)((((unsigned __int128)a) * ((unsigned __int128)b)) >> 64);
#else
    uint64_t alo = a & 0xFFFFFFFFULL, ahi = a >> 32;
    uint64_t blo = b & 0xFFFFFFFFULL, bhi = b >> 32;
    uint64_t p00 = alo * blo;
    uint64_t p01 = alo * bhi;
    uint64_t p10 = ahi * blo;
    uint64_t p11 = ahi * bhi;
    uint64_t mid = (p00 >> 32) + (p01 & 0xFFFFFFFFULL) + (p10 & 0xFFFFFFFFULL);
    return p11 + (p01 >> 32) + (p10 >> 32) + (mid >> 32);
#endif
}

/* ==================== Host libc/libm Shims (AAPCS64) ==================== */

#ifdef _MSC_VER
static uint64_t lhdc_aot_stack_guard = 0x5A5A5A5A5A5A5A5AULL;
static uint8_t  lhdc_aot_dummy_sF[256];
#else
static uint64_t __attribute__((unused)) lhdc_aot_stack_guard = 0x5A5A5A5A5A5A5A5AULL;
static uint8_t  __attribute__((unused)) lhdc_aot_dummy_sF[256];
#endif

LHDC_INLINE void lhdc_shim_malloc(lhdc_cpu_t *cpu) {
    cpu->x[0] = (uint64_t)(uintptr_t)calloc(1, (size_t)cpu->x[0] ? (size_t)cpu->x[0] : 1);
}
LHDC_INLINE void lhdc_shim_calloc(lhdc_cpu_t *cpu) {
    cpu->x[0] = (uint64_t)(uintptr_t)calloc((size_t)cpu->x[0], (size_t)cpu->x[1]);
}
LHDC_INLINE void lhdc_shim_free(lhdc_cpu_t *cpu) {
    free((void *)(uintptr_t)cpu->x[0]);
}
LHDC_INLINE void lhdc_shim_memcpy(lhdc_cpu_t *cpu) {
    cpu->x[0] = (uint64_t)(uintptr_t)memcpy((void *)(uintptr_t)cpu->x[0], (const void *)(uintptr_t)cpu->x[1], (size_t)cpu->x[2]);
}
LHDC_INLINE void lhdc_shim_memmove(lhdc_cpu_t *cpu) {
    cpu->x[0] = (uint64_t)(uintptr_t)memmove((void *)(uintptr_t)cpu->x[0], (const void *)(uintptr_t)cpu->x[1], (size_t)cpu->x[2]);
}
LHDC_INLINE void lhdc_shim___memmove_chk(lhdc_cpu_t *cpu) { lhdc_shim_memmove(cpu); }
LHDC_INLINE void lhdc_shim_memset(lhdc_cpu_t *cpu) {
    cpu->x[0] = (uint64_t)(uintptr_t)memset((void *)(uintptr_t)cpu->x[0], (int)cpu->x[1], (size_t)cpu->x[2]);
}
LHDC_INLINE void lhdc_shim___memset_chk(lhdc_cpu_t *cpu) { lhdc_shim_memset(cpu); }
LHDC_INLINE void lhdc_shim_sin(lhdc_cpu_t *cpu)   { lhdc_set_f64(cpu, 0, sin(cpu->v[0].f64[0])); }
LHDC_INLINE void lhdc_shim_cos(lhdc_cpu_t *cpu)   { lhdc_set_f64(cpu, 0, cos(cpu->v[0].f64[0])); }
LHDC_INLINE void lhdc_shim_sinf(lhdc_cpu_t *cpu)  { lhdc_set_f32(cpu, 0, sinf(cpu->v[0].f32[0])); }
LHDC_INLINE void lhdc_shim_cosf(lhdc_cpu_t *cpu)  { lhdc_set_f32(cpu, 0, cosf(cpu->v[0].f32[0])); }
LHDC_INLINE void lhdc_shim_sincos(lhdc_cpu_t *cpu) {
    double x = cpu->v[0].f64[0];
    double *sp = (double *)(uintptr_t)cpu->x[0];
    double *cp = (double *)(uintptr_t)cpu->x[1];
    *sp = sin(x);
    *cp = cos(x);
}
LHDC_INLINE void lhdc_shim_sincosf(lhdc_cpu_t *cpu) {
    float x = cpu->v[0].f32[0];
    float *sp = (float *)(uintptr_t)cpu->x[0];
    float *cp = (float *)(uintptr_t)cpu->x[1];
    *sp = sinf(x);
    *cp = cosf(x);
}
LHDC_INLINE void lhdc_shim_exp2(lhdc_cpu_t *cpu)   { lhdc_set_f64(cpu, 0, exp2(cpu->v[0].f64[0])); }
LHDC_INLINE void lhdc_shim_exp2f(lhdc_cpu_t *cpu)  { lhdc_set_f32(cpu, 0, exp2f(cpu->v[0].f32[0])); }
LHDC_INLINE void lhdc_shim_frexp(lhdc_cpu_t *cpu)  { lhdc_set_f64(cpu, 0, frexp(cpu->v[0].f64[0], (int *)(uintptr_t)cpu->x[0])); }
LHDC_INLINE void lhdc_shim_log2f(lhdc_cpu_t *cpu)  { lhdc_set_f32(cpu, 0, log2f(cpu->v[0].f32[0])); }
LHDC_INLINE void lhdc_shim_log10(lhdc_cpu_t *cpu)  { lhdc_set_f64(cpu, 0, log10(cpu->v[0].f64[0])); }
LHDC_INLINE void lhdc_shim_log10f(lhdc_cpu_t *cpu) { lhdc_set_f32(cpu, 0, log10f(cpu->v[0].f32[0])); }
LHDC_INLINE void lhdc_shim_logf(lhdc_cpu_t *cpu)   { lhdc_set_f32(cpu, 0, logf(cpu->v[0].f32[0])); }
LHDC_INLINE void lhdc_shim_pow(lhdc_cpu_t *cpu)    { lhdc_set_f64(cpu, 0, pow(cpu->v[0].f64[0], cpu->v[1].f64[0])); }
LHDC_INLINE void lhdc_shim_powf(lhdc_cpu_t *cpu)   { lhdc_set_f32(cpu, 0, powf(cpu->v[0].f32[0], cpu->v[1].f32[0])); }
LHDC_INLINE void lhdc_shim_puts(lhdc_cpu_t *cpu)   { (void)cpu; cpu->x[0] = 0; }
LHDC_INLINE void lhdc_shim_printf(lhdc_cpu_t *cpu) { (void)cpu; cpu->x[0] = 0; }
LHDC_INLINE void lhdc_shim___vsprintf_chk(lhdc_cpu_t *cpu) { (void)cpu; cpu->x[0] = 0; }
LHDC_INLINE void lhdc_shim___android_log_print(lhdc_cpu_t *cpu) { (void)cpu; cpu->x[0] = 0; }
LHDC_INLINE void lhdc_shim___cxa_atexit(lhdc_cpu_t *cpu)   { (void)cpu; cpu->x[0] = 0; }
LHDC_INLINE void lhdc_shim___cxa_finalize(lhdc_cpu_t *cpu) { (void)cpu; }
LHDC_INLINE void lhdc_shim___stack_chk_fail(lhdc_cpu_t *cpu) { (void)cpu; abort(); }
LHDC_INLINE void lhdc_shim_exit(lhdc_cpu_t *cpu)   { exit((int)cpu->x[0]); }
LHDC_INLINE void lhdc_shim_fopen(lhdc_cpu_t *cpu)  { (void)cpu; cpu->x[0] = 0; }
LHDC_INLINE void lhdc_shim_fclose(lhdc_cpu_t *cpu) { (void)cpu; cpu->x[0] = 0; }
LHDC_INLINE void lhdc_shim_fscanf(lhdc_cpu_t *cpu) { (void)cpu; cpu->x[0] = 0; }
LHDC_INLINE void lhdc_shim_fwrite(lhdc_cpu_t *cpu) { (void)cpu; cpu->x[0] = 0; }

#endif /* LHDC_AOT_RT_H */
