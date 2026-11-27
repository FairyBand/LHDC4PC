/* SPDX-License-Identifier: MIT */
#define _POSIX_C_SOURCE 200809L
#include "lhdc_opensource_backend.h"
#include "lhdc_unified_backend.h"
#include "lhdc_dec.h"

#include <assert.h>
#include <dlfcn.h>
#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

int g_nzc_formula = 0;
int g_pkframe = 0;
int g_garble_count = 0;

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static int cmp_u64(const void *a, const void *b) {
    uint64_t x = *(const uint64_t *)a;
    uint64_t y = *(const uint64_t *)b;
    return (x > y) - (x < y);
}

static void fill_sine_pcm(uint8_t *buf, uint32_t samples_per_ch, uint32_t sr, uint32_t bps, uint32_t start_idx) {
    const double two_pi_f = 6.283185307179586 * 1000.0 / (double)sr;
    for (uint32_t i = 0; i < samples_per_ch; i++) {
        double v = sin(two_pi_f * (double)(start_idx + i)) * 0.5;
        if (bps == 16) {
            int16_t s = (int16_t)(v * 32767.0);
            int16_t *p = (int16_t *)(buf + i * 4);
            p[0] = s;
            p[1] = s;
        } else {
            int32_t s = (int32_t)(v * 8388607.0);
            uint8_t *p = buf + i * 6;
            p[0] = (uint8_t)(s & 0xff);
            p[1] = (uint8_t)((s >> 8) & 0xff);
            p[2] = (uint8_t)((s >> 16) & 0xff);
            p[3] = p[0];
            p[4] = p[1];
            p[5] = p[2];
        }
    }
}

static double compute_1khz_snr_db(const double *samples, size_t count, uint32_t sr) {
    if (count < 256)
        return -100.0;
    /* Hann-windowed DFT at 1 kHz vs residual power */
    const double two_pi_f = 6.283185307179586 * 1000.0 / (double)sr;
    double re = 0.0, im = 0.0, total_p = 0.0, win_sum = 0.0, win_sq_sum = 0.0;
    for (size_t i = 0; i < count; i++) {
        double w = 0.5 * (1.0 - cos(6.283185307179586 * (double)i / (double)(count - 1)));
        double x = samples[i] * w;
        total_p += x * x;
        re += x * cos(two_pi_f * (double)i);
        im -= x * sin(two_pi_f * (double)i);
        win_sum += w;
        win_sq_sum += w * w;
    }
    (void)win_sum;
    double tone_p = 2.0 * (re * re + im * im) / ((double)count * (double)count) * (double)count * (win_sq_sum / ((double)count * 0.25));
    /* Simpler exact Parseval-consistent tone energy for Hann window:
       For x[n] = A cos(w0 n), |sum(w[n] x[n] e^{-j w0 n})|^2 * 2 / sum(w[n]^2) ... wait:
       sum(w[n]^2 x[n]^2) ~= (A^2 / 2) * sum(w[n]^2), while
       |sum(w[n] x[n] e^{-j w0 n})|^2 ~= (A/2 * sum(w[n]))^2.
       So tone_p_in_windowed = 2.0 * (re*re + im*im) * win_sq_sum / (win_sum * win_sum). */
    tone_p = 2.0 * (re * re + im * im) * win_sq_sum / (win_sum * win_sum);
    double noise_p = total_p - tone_p;
    if (noise_p <= 1e-18)
        return 120.0;
    if (tone_p <= 1e-18)
        return -100.0;
    return 10.0 * log10(tone_p / noise_p);
}

static int decode_packet_to_double(lhdc_decoder_t *dec, const uint8_t *pkt, uint32_t pkt_len,
                                   uint32_t bps, double *dst, size_t dst_cap, size_t *dst_len) {
    uint8_t dec_pcm[4096 * 2 * 4];
    size_t off = 0;
    while (off < pkt_len) {
        size_t consumed = 0;
        uint32_t generated = 0;
        lhdc_dec_ret_t ret = lhdc_dec_decode_frame(dec, pkt + off, pkt_len - off,
                                                   dec_pcm, 4096, &consumed, &generated, NULL);
        if (ret != LHDC_DEC_OK || consumed == 0) {
            fprintf(stderr, "Decoder failed: ret=%d (%s) consumed=%zu\n",
                    ret, lhdc_dec_strerror(ret), consumed);
            return -1;
        }
        off += consumed;
        for (uint32_t i = 0; i < generated && *dst_len < dst_cap; i++) {
            double s = 0.0;
            if (bps == 16) {
                const int16_t *p = (const int16_t *)dec_pcm;
                s = (double)p[i * 2] / 32768.0;
            } else {
                const int32_t *p = (const int32_t *)dec_pcm;
                s = (double)p[i * 2] / 2147483648.0;
            }
            dst[(*dst_len)++] = s;
        }
    }
    return 0;
}

static void run_v5_profile(const lhdc_encoder_ops_t *os_ops, void *os_ctx,
                           const lhdc_encoder_ops_t *nat_ops, void *nat_ctx,
                           const char *label, const lhdc_encoder_config_t *cfg) {
    lhdc_encoder_info_t oinfo;
    assert(os_ops->open(os_ctx, cfg, &oinfo) == 0);

    lhdc_encoder_info_t ninfo = {0};
    if (nat_ops && nat_ctx) {
        assert(nat_ops->open(nat_ctx, cfg, &ninfo) == 0);
        assert(oinfo.samples_per_frame == ninfo.samples_per_frame);
        assert(oinfo.bytes_per_frame == ninfo.bytes_per_frame);
    }

    size_t ws_sz = lhdc_dec_get_workspace_size(cfg->sample_rate, 5);
    void *ws_os = calloc(1, ws_sz);
    void *ws_nat = calloc(1, ws_sz);
    lhdc_dec_config_t dcfg = {
        .sample_rate = (lhdc_dec_sample_rate_t)cfg->sample_rate,
        .bit_depth = (lhdc_dec_bitdepth_t)cfg->pcm_format,
        .frame_duration = LHDC_DEC_FRAME_5MS,
        .channels = 2,
        .max_frame_bytes = 16384,
        .lossless_enable = 0,
    };
    lhdc_decoder_t *dec_os = lhdc_dec_init(ws_os, &dcfg);
    assert(dec_os != NULL);
    lhdc_decoder_t *dec_nat = (nat_ops && nat_ctx) ? lhdc_dec_init(ws_nat, &dcfg) : NULL;

    uint8_t *pcm = malloc(oinfo.bytes_per_frame);
    uint8_t *oout = malloc(8192);
    uint8_t *nout = malloc(8192);
    double *os_samples = malloc(200 * oinfo.samples_per_frame * sizeof(double));
    double *nat_samples = malloc(200 * oinfo.samples_per_frame * sizeof(double));
    size_t os_nsamp = 0, nat_nsamp = 0;
    uint64_t olats[200], nlats[200];
    int bitexact_pkts = 0, total_pkts = 0;

    for (int i = 0; i < 200; i++) {
        fill_sine_pcm(pcm, oinfo.samples_per_frame, cfg->sample_rate,
                      (uint32_t)cfg->pcm_format, (uint32_t)i * oinfo.samples_per_frame);

        uint32_t ow = 0, of = 0, obr = 0;
        uint64_t ot0 = now_ns();
        assert(os_ops->encode(os_ctx, pcm, oinfo.bytes_per_frame, oout, 8192, &ow, &of, &obr) == 0);
        uint64_t ot1 = now_ns();
        olats[i] = ot1 - ot0;

        if (ow > 0) {
            assert(decode_packet_to_double(dec_os, oout, ow, (uint32_t)cfg->pcm_format,
                                           os_samples, 200 * oinfo.samples_per_frame, &os_nsamp) == 0);
        }

        if (nat_ops && nat_ctx) {
            uint32_t nw = 0, nf = 0, nbr = 0;
            uint64_t nt0 = now_ns();
            assert(nat_ops->encode(nat_ctx, pcm, ninfo.bytes_per_frame, nout, 8192, &nw, &nf, &nbr) == 0);
            uint64_t nt1 = now_ns();
            nlats[i] = nt1 - nt0;

            if (nw > 0) {
                total_pkts++;
                if (ow == nw && memcmp(oout, nout, ow) == 0)
                    bitexact_pkts++;
                assert(decode_packet_to_double(dec_nat, nout, nw, (uint32_t)cfg->pcm_format,
                                               nat_samples, 200 * ninfo.samples_per_frame, &nat_nsamp) == 0);
            }
        }
    }

    size_t skip = (size_t)oinfo.samples_per_frame * 8;
    double os_snr = compute_1khz_snr_db(os_samples + skip, os_nsamp - skip, cfg->sample_rate);
    qsort(olats, 200, sizeof(uint64_t), cmp_u64);
    double op50 = (double)olats[100] / 1000.0;

    if (nat_ops && nat_ctx) {
        double nat_snr = compute_1khz_snr_db(nat_samples + skip, nat_nsamp - skip, cfg->sample_rate);
        qsort(nlats, 200, sizeof(uint64_t), cmp_u64);
        double np50 = (double)nlats[100] / 1000.0;
        printf("%-5s %-20s | C99 p50=%5.1f us SNR=%5.1f dB | Native p50=%5.1f us SNR=%5.1f dB | pkt-exact=%d/%d\n",
               (os_snr > 25.0 && nat_snr > 25.0) ? "PASS" : "FAIL",
               label, op50, os_snr, np50, nat_snr, bitexact_pkts, total_pkts);
        assert(os_snr > 25.0);
        assert(nat_snr > 25.0);
        assert(nat_ops->close(nat_ctx) == 0);
    } else {
        printf("%-5s %-20s | C99 p50=%5.1f us SNR=%5.1f dB\n",
               (os_snr > 25.0) ? "PASS" : "FAIL", label, op50, os_snr);
        assert(os_snr > 25.0);
    }

    assert(os_ops->close(os_ctx) == 0);
    lhdc_dec_deinit(dec_os);
    if (dec_nat) lhdc_dec_deinit(dec_nat);
    free(ws_os);
    free(ws_nat);
    free(pcm);
    free(oout);
    free(nout);
    free(os_samples);
    free(nat_samples);
}

static void test_capability_gating(const lhdc_encoder_ops_t *os_ops, void *os_ctx) {
    assert(os_ops->capabilities == (LHDC_CAP_V5_LOSSY | LHDC_CAP_ABR));

    lhdc_encoder_info_t info;
    lhdc_encoder_config_t bad_v3 = { LHDC_CODEC_V3, 48000, LHDC_PCM_S24LE_PACKED, 6, 8, 0, 1021, 20, 0 };
    assert(os_ops->open(os_ctx, &bad_v3, &info) == -ENOTSUP);

    lhdc_encoder_config_t bad_v4 = { LHDC_CODEC_V4, 48000, LHDC_PCM_S24LE_PACKED, 6, 8, 0, 1021, 20, 0 };
    assert(os_ops->open(os_ctx, &bad_v4, &info) == -ENOTSUP);

    lhdc_encoder_config_t bad_s32 = { LHDC_CODEC_V5, 48000, LHDC_PCM_S32LE, 8, 8, 0, 1021, 20, 0 };
    assert(os_ops->open(os_ctx, &bad_s32, &info) == -ENOTSUP);

    uint32_t oem_flags[] = { LHDC_FLAG_LOSSLESS, LHDC_FLAG_AR, LHDC_FLAG_JAS, LHDC_FLAG_META };
    for (size_t i = 0; i < sizeof(oem_flags) / sizeof(oem_flags[0]); i++) {
        lhdc_encoder_config_t bad_flag = { LHDC_CODEC_V5, 48000, LHDC_PCM_S24LE_PACKED, 8, 8, 0, 1021, 20, oem_flags[i] };
        assert(os_ops->open(os_ctx, &bad_flag, &info) == -ENOTSUP);
    }

    /* Test ABR down & up */
    lhdc_encoder_config_t abr = { LHDC_CODEC_V5, 48000, LHDC_PCM_S24LE_PACKED, 9, 8, 0, 1021, 20, 0 };
    assert(os_ops->open(os_ctx, &abr, &info) == 0);
    uint8_t dummy_pcm[240 * 2 * 3];
    uint8_t dummy_out[4096];
    fill_sine_pcm(dummy_pcm, info.samples_per_frame, 48000, 24, 0);
    uint32_t br = 0, dw = 0, df = 0;
    assert(os_ops->set_bitrate(os_ctx, 8, &br) == 0);
    assert(os_ops->encode(os_ctx, dummy_pcm, info.bytes_per_frame, dummy_out, sizeof(dummy_out), &dw, &df, &br) == 0);
    assert(br == 1000);
    assert(os_ops->set_bitrate(os_ctx, 9, &br) == 0);
    for (int i = 0; i < 4; i++)
        assert(os_ops->adjust_bitrate(os_ctx, 4, &br) == 0);
    assert(os_ops->encode(os_ctx, dummy_pcm, info.bytes_per_frame, dummy_out, sizeof(dummy_out), &dw, &df, &br) == 0);
    assert(br <= 400);
    for (int i = 0; i < 1000; i++)
        assert(os_ops->adjust_bitrate(os_ctx, 0, &br) == 0);
    assert(os_ops->encode(os_ctx, dummy_pcm, info.bytes_per_frame, dummy_out, sizeof(dummy_out), &dw, &df, &br) == 0);
    assert(br == 1000);
    assert(os_ops->close(os_ctx) == 0);
    printf("PASS capability gating & ABR controller\n");
}

static void test_unified_dispatch(void) {
    /* Child 1: force opensource */
    pid_t p1 = fork();
    assert(p1 >= 0);
    if (p1 == 0) {
        setenv("LHDC_FORCE_BACKEND", "opensource", 1);
        const lhdc_encoder_ops_t *ops = lhdc_unified_get_encoder_ops();
        assert(ops != NULL);
        assert(strcmp(ops->name, "opensource-c99") == 0);
        assert(lhdc_unified_is_native_loaded() == 0);
        assert(lhdc_unified_loaded_path() == NULL);
        assert(ops->capabilities == (LHDC_CAP_V5_LOSSY | LHDC_CAP_ABR));
        _exit(0);
    }
    int st1 = 0;
    assert(waitpid(p1, &st1, 0) == p1 && WIFEXITED(st1) && WEXITSTATUS(st1) == 0);

    /* Child 2: upgrade to native-aot via LHDC_NATIVE_AOT_SO */
    pid_t p2 = fork();
    assert(p2 >= 0);
    if (p2 == 0) {
        unsetenv("LHDC_FORCE_BACKEND");
        setenv("LHDC_NATIVE_AOT_SO", "../native-aot/build/liblhdc_native.so", 1);
        const lhdc_encoder_ops_t *ops = lhdc_unified_get_encoder_ops();
        assert(ops != NULL);
        assert(strcmp(ops->name, "native-aot") == 0);
        assert(lhdc_unified_is_native_loaded() == 1);
        assert(lhdc_unified_loaded_path() != NULL);
        assert((ops->capabilities & (LHDC_CAP_V3_V4 | LHDC_CAP_V5_S32 | LHDC_CAP_V5_AR | LHDC_CAP_V5_JAS | LHDC_CAP_V5_META)) ==
               (LHDC_CAP_V3_V4 | LHDC_CAP_V5_S32 | LHDC_CAP_V5_AR | LHDC_CAP_V5_JAS | LHDC_CAP_V5_META));
        _exit(0);
    }
    int st2 = 0;
    assert(waitpid(p2, &st2, 0) == p2 && WIFEXITED(st2) && WEXITSTATUS(st2) == 0);
    printf("PASS unified auto-dispatch (opensource fallback + native-aot upgrade)\n");
}

int main(void) {
    const lhdc_encoder_ops_t *os_ops = lhdc_opensource_get_encoder_ops();
    void *os_ctx = os_ops->create(NULL);
    assert(os_ctx != NULL && os_ops->ping(os_ctx) == 0);

    void *nat_dl = dlopen("../native-aot/build/liblhdc_native.so", RTLD_NOW | RTLD_LOCAL);
    const lhdc_encoder_ops_t *nat_ops = NULL;
    void *nat_ctx = NULL;
    if (nat_dl) {
        typedef const lhdc_encoder_ops_t *(*fn_t)(void);
        fn_t fn = (fn_t)dlsym(nat_dl, "lhdc_native_aot_get_encoder_ops");
        if (fn) {
            nat_ops = fn();
            nat_ctx = nat_ops->create(NULL);
        }
    }

    printf("=== LHDC4PC Open-Source C99 vs Native AOT & Decoder Loopback ===\n");
    const struct { const char *name; lhdc_encoder_config_t cfg; } cases[] = {
        { "V5 44.1k/24b 1000k", { LHDC_CODEC_V5, 44100,  LHDC_PCM_S24LE_PACKED, 8, 8, 0, 1021, 20, 0 } },
        { "V5 48k/16b 500k",    { LHDC_CODEC_V5, 48000,  LHDC_PCM_S16LE,        6, 8, 0, 1021, 20, 0 } },
        { "V5 48k/24b 500k",    { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 6, 8, 0, 1021, 20, 0 } },
        { "V5 48k/24b 1000k",   { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 8, 8, 0, 1021, 20, 0 } },
        { "V5 48k/24b AUTO",    { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 9, 8, 0, 1021, 20, 0 } },
        { "V5 96k/24b 1000k",   { LHDC_CODEC_V5, 96000,  LHDC_PCM_S24LE_PACKED, 8, 8, 3, 1021, 20, 0 } },
        { "V5 192k/24b 1000k",  { LHDC_CODEC_V5, 192000, LHDC_PCM_S24LE_PACKED, 8, 8, 3, 1021, 20, 0 } },
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        run_v5_profile(os_ops, os_ctx, nat_ops, nat_ctx, cases[i].name, &cases[i].cfg);
    }

    test_capability_gating(os_ops, os_ctx);
    test_unified_dispatch();

    if (nat_ctx) nat_ops->destroy(nat_ctx);
    if (nat_dl) dlclose(nat_dl);
    os_ops->destroy(os_ctx);
    lhdc_dec_free_window();
    lhdc_dec_free_slot_scratch();
    printf("ALL OPENSOURCE & UNIFIED TESTS PASSED!\n");
    return 0;
}
