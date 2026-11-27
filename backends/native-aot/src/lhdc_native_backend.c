/* SPDX-License-Identifier: MIT */
#include "lhdc_native_backend.h"
#include "lhdc_aot_rt.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>

extern void lhdcv5_aot_init(void);
extern void lhdcv5_aot_call(lhdc_cpu_t *cpu, const char *symbol);

extern void lhdcv3_aot_init(void);
extern void lhdcv3_aot_call(lhdc_cpu_t *cpu, const char *symbol);

#define AOT_STACK_SIZE (256U * 1024U)

struct lhdc_native_ctx {
    lhdc_cpu_t cpu;
    uint8_t *stack;
    void *handle;
    uint32_t active_ver;
    uint32_t samples_per_frame;
    uint32_t bytes_per_frame;
};

static void reset_call_frame(struct lhdc_native_ctx *ctx) {
    /* 16-byte aligned top of stack */
    uintptr_t sp = ((uintptr_t)(ctx->stack + AOT_STACK_SIZE)) & ~(uintptr_t)0xFULL;
    ctx->cpu.x[31] = (uint64_t)sp;
    ctx->cpu.x[29] = 0;
    ctx->cpu.x[30] = 0;
}

static void *native_create(const char *endpoint) {
    (void)endpoint;
    lhdcv5_aot_init();
    lhdcv3_aot_init();

    struct lhdc_native_ctx *ctx = (struct lhdc_native_ctx *)calloc(1, sizeof(*ctx));
    if (!ctx)
        return NULL;
    ctx->stack = (uint8_t *)malloc(AOT_STACK_SIZE);
    if (!ctx->stack) {
        free(ctx);
        return NULL;
    }
    return ctx;
}

static void native_close_handle(struct lhdc_native_ctx *ctx) {
    if (!ctx || !ctx->handle)
        return;
    reset_call_frame(ctx);
    ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
    if (ctx->active_ver == LHDC_CODEC_V5)
        lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_free_handle");
    else
        lhdcv3_aot_call(&ctx->cpu, "lhdcBT_free_handle");
    ctx->handle = NULL;
    ctx->active_ver = 0;
    ctx->samples_per_frame = 0;
    ctx->bytes_per_frame = 0;
}

static void native_destroy(void *raw) {
    struct lhdc_native_ctx *ctx = (struct lhdc_native_ctx *)raw;
    if (!ctx)
        return;
    native_close_handle(ctx);
    free(ctx->stack);
    free(ctx);
}

static int native_ping(void *raw) {
    return raw ? 0 : -EINVAL;
}

static int native_open(void *raw, const lhdc_encoder_config_t *cfg, lhdc_encoder_info_t *info_out) {
    struct lhdc_native_ctx *ctx = (struct lhdc_native_ctx *)raw;
    if (!ctx || !cfg || !info_out)
        return -EINVAL;

    native_close_handle(ctx);
    ctx->active_ver = cfg->codec_version;

    uint32_t br = 0;
    int rc = -1;

    if (cfg->codec_version == LHDC_CODEC_V5) {
        void *h_slot = NULL;
        reset_call_frame(ctx);
        ctx->cpu.x[0] = 1;
        ctx->cpu.x[1] = (uint64_t)(uintptr_t)&h_slot;
        lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_get_handle");
        rc = (int)(int32_t)ctx->cpu.x[0];
        ctx->handle = h_slot;

        if (rc == 0 && ctx->handle) {
            reset_call_frame(ctx);
            ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
            ctx->cpu.x[1] = cfg->sample_rate;
            ctx->cpu.x[2] = (uint32_t)cfg->pcm_format;
            ctx->cpu.x[3] = cfg->bitrate_inx;
            ctx->cpu.x[4] = cfg->mtu;
            ctx->cpu.x[5] = cfg->interval_ms;
            lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_init_encoder");
            rc = (int)(int32_t)ctx->cpu.x[0];

            if (rc == 0) {
                if (cfg->max_bitrate_inx) {
                    reset_call_frame(ctx);
                    ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
                    ctx->cpu.x[1] = cfg->max_bitrate_inx;
                    lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_set_max_bitrate");
                }
                if (cfg->min_bitrate_inx) {
                    reset_call_frame(ctx);
                    ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
                    ctx->cpu.x[1] = cfg->min_bitrate_inx;
                    lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_set_min_bitrate");
                }
                static const uint8_t zero_meta[8] = {0};
                static const struct { uint32_t flag; uint32_t field; int is_meta; } ext_map[] = {
                    { LHDC_FLAG_AR,   0, 0 },
                    { LHDC_FLAG_JAS,  2, 0 },
                    { LHDC_FLAG_META, 3, 1 },
                };
                for (size_t i = 0; i < sizeof(ext_map) / sizeof(ext_map[0]); i++) {
                    uint32_t enabled = (cfg->feature_flags & ext_map[i].flag) ? 1U : 0U;
                    if (ext_map[i].is_meta && !enabled)
                        continue;
                    reset_call_frame(ctx);
                    ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
                    ctx->cpu.x[1] = ext_map[i].field;
                    ctx->cpu.x[2] = enabled;
                    ctx->cpu.x[3] = ext_map[i].is_meta ? (uint64_t)(uintptr_t)zero_meta : 0ULL;
                    ctx->cpu.x[4] = ext_map[i].is_meta ? 8ULL : 0ULL;
                    lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_set_ext_func_state");
                }
                int blk = 0;
                reset_call_frame(ctx);
                ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
                ctx->cpu.x[1] = (uint64_t)(uintptr_t)&blk;
                lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_get_block_Size");
                ctx->samples_per_frame = (uint32_t)blk;

                reset_call_frame(ctx);
                ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
                ctx->cpu.x[1] = (uint64_t)(uintptr_t)&br;
                lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_get_bitrate");
            }
        }
    } else {
        int ver_arg = (cfg->codec_version == LHDC_CODEC_V4) ? 4 : 2;
        reset_call_frame(ctx);
        ctx->cpu.x[0] = (uint64_t)(int64_t)ver_arg;
        lhdcv3_aot_call(&ctx->cpu, "lhdcBT_get_handle");
        ctx->handle = (void *)(uintptr_t)ctx->cpu.x[0];

        if (ctx->handle) {
            reset_call_frame(ctx);
            ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
            ctx->cpu.x[1] = cfg->sample_rate;
            ctx->cpu.x[2] = (uint32_t)cfg->pcm_format;
            ctx->cpu.x[3] = cfg->bitrate_inx;
            ctx->cpu.x[4] = 0;
            ctx->cpu.x[5] = 0;
            ctx->cpu.x[6] = cfg->mtu;
            ctx->cpu.x[7] = cfg->interval_ms;
            lhdcv3_aot_call(&ctx->cpu, "lhdcBT_init_encoder");
            rc = (int)(int32_t)ctx->cpu.x[0];

            if (rc == 0) {
                if (cfg->max_bitrate_inx) {
                    reset_call_frame(ctx);
                    ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
                    ctx->cpu.x[1] = cfg->max_bitrate_inx;
                    lhdcv3_aot_call(&ctx->cpu, "lhdcBT_set_max_bitrate");
                }
                reset_call_frame(ctx);
                ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
                lhdcv3_aot_call(&ctx->cpu, "lhdcBT_get_block_Size");
                ctx->samples_per_frame = (uint32_t)ctx->cpu.x[0];

                reset_call_frame(ctx);
                ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
                lhdcv3_aot_call(&ctx->cpu, "lhdcBT_get_bitrate");
                br = (uint32_t)ctx->cpu.x[0];
            }
        }
    }

    if (rc != 0 || !ctx->handle || ctx->samples_per_frame == 0) {
        native_close_handle(ctx);
        return (rc != 0) ? rc : -EIO;
    }

    uint32_t ch_bytes = (uint32_t)cfg->pcm_format / 8U;
    ctx->bytes_per_frame = ctx->samples_per_frame * 2U * ch_bytes;

    info_out->samples_per_frame = ctx->samples_per_frame;
    info_out->bytes_per_frame   = ctx->bytes_per_frame;
    info_out->bitrate_bps       = br;
    return 0;
}

static int native_encode(void *raw,
                         const void *pcm, uint32_t pcm_bytes,
                         void *out_buf, uint32_t out_cap,
                         uint32_t *written_out, uint32_t *frames_out,
                         uint32_t *bitrate_bps_out) {
    struct lhdc_native_ctx *ctx = (struct lhdc_native_ctx *)raw;
    if (!ctx || !ctx->handle)
        return -EINVAL;

    uint32_t written = 0, out_frames = 0, br = 0;
    int rc;

    if (ctx->active_ver == LHDC_CODEC_V5) {
        reset_call_frame(ctx);
        ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
        ctx->cpu.x[1] = (uint64_t)(uintptr_t)pcm;
        ctx->cpu.x[2] = pcm_bytes;
        ctx->cpu.x[3] = (uint64_t)(uintptr_t)out_buf;
        ctx->cpu.x[4] = out_cap;
        ctx->cpu.x[5] = (uint64_t)(uintptr_t)&written;
        ctx->cpu.x[6] = (uint64_t)(uintptr_t)&out_frames;
        lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_encode");
        rc = (int)(int32_t)ctx->cpu.x[0];

        if (bitrate_bps_out) {
            reset_call_frame(ctx);
            ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
            ctx->cpu.x[1] = (uint64_t)(uintptr_t)&br;
            lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_get_bitrate");
        }
    } else {
        reset_call_frame(ctx);
        ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
        ctx->cpu.x[1] = (uint64_t)(uintptr_t)pcm;
        ctx->cpu.x[2] = (uint64_t)(uintptr_t)out_buf;
        ctx->cpu.x[3] = (uint64_t)(uintptr_t)&written;
        ctx->cpu.x[4] = (uint64_t)(uintptr_t)&out_frames;
        lhdcv3_aot_call(&ctx->cpu, "lhdcBT_encodeV3");
        rc = (int)(int32_t)ctx->cpu.x[0];
        if (rc >= 0)
            rc = 0;

        if (bitrate_bps_out) {
            reset_call_frame(ctx);
            ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
            lhdcv3_aot_call(&ctx->cpu, "lhdcBT_get_bitrate");
            br = (uint32_t)ctx->cpu.x[0];
        }
    }

    if (written_out) *written_out = written;
    if (frames_out)  *frames_out = out_frames;
    if (bitrate_bps_out) *bitrate_bps_out = br;
    return rc;
}

static int native_set_bitrate(void *raw, uint32_t bitrate_inx, uint32_t *bitrate_bps_out) {
    struct lhdc_native_ctx *ctx = (struct lhdc_native_ctx *)raw;
    if (!ctx || !ctx->handle)
        return -EINVAL;

    int rc;
    uint32_t br = 0;
    if (ctx->active_ver == LHDC_CODEC_V5) {
        reset_call_frame(ctx);
        ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
        ctx->cpu.x[1] = bitrate_inx;
        lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_set_bitrate");
        rc = (int)(int32_t)ctx->cpu.x[0];
        if (bitrate_bps_out) {
            reset_call_frame(ctx);
            ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
            ctx->cpu.x[1] = (uint64_t)(uintptr_t)&br;
            lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_get_bitrate");
        }
    } else {
        reset_call_frame(ctx);
        ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
        ctx->cpu.x[1] = bitrate_inx;
        lhdcv3_aot_call(&ctx->cpu, "lhdcBT_set_bitrate");
        rc = (int)(int32_t)ctx->cpu.x[0];
        if (bitrate_bps_out) {
            reset_call_frame(ctx);
            ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
            lhdcv3_aot_call(&ctx->cpu, "lhdcBT_get_bitrate");
            br = (uint32_t)ctx->cpu.x[0];
        }
    }
    if (bitrate_bps_out && rc == 0)
        *bitrate_bps_out = br;
    return rc;
}

static int native_adjust_bitrate(void *raw, int queue_len, uint32_t *bitrate_bps_out) {
    struct lhdc_native_ctx *ctx = (struct lhdc_native_ctx *)raw;
    if (!ctx || !ctx->handle)
        return -EINVAL;

    int rc;
    uint32_t br = 0;
    if (ctx->active_ver == LHDC_CODEC_V5) {
        reset_call_frame(ctx);
        ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
        ctx->cpu.x[1] = (uint64_t)(int64_t)queue_len;
        lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_adjust_bitrate");
        rc = (int)(int32_t)ctx->cpu.x[0];
        if (bitrate_bps_out && rc == 0) {
            reset_call_frame(ctx);
            ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
            ctx->cpu.x[1] = (uint64_t)(uintptr_t)&br;
            lhdcv5_aot_call(&ctx->cpu, "lhdcv5BT_get_bitrate");
        }
    } else {
        reset_call_frame(ctx);
        ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
        ctx->cpu.x[1] = (uint64_t)(int64_t)queue_len;
        lhdcv3_aot_call(&ctx->cpu, "lhdcBT_adjust_bitrate");
        rc = (int)(int32_t)ctx->cpu.x[0];
        if (bitrate_bps_out && rc == 0) {
            reset_call_frame(ctx);
            ctx->cpu.x[0] = (uint64_t)(uintptr_t)ctx->handle;
            lhdcv3_aot_call(&ctx->cpu, "lhdcBT_get_bitrate");
            br = (uint32_t)ctx->cpu.x[0];
        }
    }
    if (bitrate_bps_out && rc == 0)
        *bitrate_bps_out = br;
    return rc;
}

static int native_close(void *raw) {
    struct lhdc_native_ctx *ctx = (struct lhdc_native_ctx *)raw;
    if (!ctx)
        return -EINVAL;
    native_close_handle(ctx);
    return 0;
}

static const lhdc_encoder_ops_t g_native_aot_ops = {
    .name           = "native-aot",
    .create         = native_create,
    .destroy        = native_destroy,
    .ping           = native_ping,
    .open           = native_open,
    .encode         = native_encode,
    .set_bitrate    = native_set_bitrate,
    .adjust_bitrate = native_adjust_bitrate,
    .close          = native_close,
    .capabilities   = LHDC_CAP_V5_LOSSY | LHDC_CAP_V5_AR |
                      LHDC_CAP_V5_JAS | LHDC_CAP_V5_META | LHDC_CAP_V5_S32 |
                      LHDC_CAP_V3_V4 | LHDC_CAP_ABR,
};

const lhdc_encoder_ops_t *lhdc_native_aot_get_encoder_ops(void) {
    return &g_native_aot_ops;
}
