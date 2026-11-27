#define _POSIX_C_SOURCE 200809L
#include "lhdc_native_backend.h"
#include "lhdc_bridge.h"

#include <assert.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static pid_t g_qemu_pid = -1;
static const char *g_sock_path = "/tmp/lhdc_bitexact_oracle.sock";
static int g_test_all = 0;
static int g_failures = 0;

static void cleanup_qemu(void) {
    if (g_qemu_pid > 0) {
        kill(g_qemu_pid, SIGTERM);
        waitpid(g_qemu_pid, NULL, 0);
        g_qemu_pid = -1;
    }
    unlink(g_sock_path);
}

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
        } else if (bps == 24) {
            int32_t s = (int32_t)(v * 8388607.0);
            uint8_t *p = buf + i * 6;
            p[0] = (uint8_t)(s & 0xff);
            p[1] = (uint8_t)((s >> 8) & 0xff);
            p[2] = (uint8_t)((s >> 16) & 0xff);
            p[3] = p[0];
            p[4] = p[1];
            p[5] = p[2];
        } else {
            int32_t s = (int32_t)(v * 8388607.0) << 8;
            int32_t *p = (int32_t *)(buf + i * 8);
            p[0] = s;
            p[1] = s;
        }
    }
}

static void run_case(
    const lhdc_encoder_ops_t *qemu_ops, void *qctx,
    const lhdc_encoder_ops_t *nat_ops, void *nctx,
    const char *label, const lhdc_encoder_config_t *cfg)
{
    lhdc_encoder_info_t qinfo, ninfo;
    int qrc = qemu_ops->open(qctx, cfg, &qinfo);
    int nrc = nat_ops->open(nctx, cfg, &ninfo);
    if (qrc != 0 || nrc != 0) {
        fprintf(stderr, "FAIL open %s: qrc=%d nrc=%d\n", label, qrc, nrc);
        exit(1);
    }
    if (qinfo.samples_per_frame != ninfo.samples_per_frame ||
        qinfo.bytes_per_frame != ninfo.bytes_per_frame ||
        qinfo.bitrate_bps != ninfo.bitrate_bps) {
        fprintf(stderr, "FAIL info mismatch %s: q=(%u,%u,%u) n=(%u,%u,%u)\n",
                label, qinfo.samples_per_frame, qinfo.bytes_per_frame, qinfo.bitrate_bps,
                ninfo.samples_per_frame, ninfo.bytes_per_frame, ninfo.bitrate_bps);
        exit(1);
    }

    uint8_t *pcm = malloc(qinfo.bytes_per_frame);
    uint8_t *qout = malloc(8192);
    uint8_t *nout = malloc(8192);
    uint64_t qlats[200], nlats[200];

    for (int i = 0; i < 200; i++) {
        fill_sine_pcm(pcm, qinfo.samples_per_frame, cfg->sample_rate,
                      (uint32_t)cfg->pcm_format, (uint32_t)i * qinfo.samples_per_frame);

        uint32_t qw = 0, qf = 0, qbr = 0;
        uint64_t qt0 = now_ns();
        qrc = qemu_ops->encode(qctx, pcm, qinfo.bytes_per_frame, qout, 8192, &qw, &qf, &qbr);
        uint64_t qt1 = now_ns();

        uint32_t nw = 0, nf = 0, nbr = 0;
        uint64_t nt0 = now_ns();
        nrc = nat_ops->encode(nctx, pcm, ninfo.bytes_per_frame, nout, 8192, &nw, &nf, &nbr);
        uint64_t nt1 = now_ns();

        if (qrc != nrc || qw != nw || qf != nf || qbr != nbr || (qw > 0 && memcmp(qout, nout, qw) != 0)) {
            fprintf(stderr, "FAIL bit-exact %s frame=%d: rc=(%d,%d) w=(%u,%u) f=(%u,%u) br=(%u,%u)\n",
                    label, i, qrc, nrc, qw, nw, qf, nf, qbr, nbr);
            if (qw == nw && qw > 0) {
                for (uint32_t b = 0; b < qw; b++) {
                    if (qout[b] != nout[b]) {
                        fprintf(stderr, "  first diff at byte %u: qemu=0x%02x native=0x%02x\n", b, qout[b], nout[b]);
                        break;
                    }
                }
            }
            if (g_test_all) {
                g_failures++;
                assert(qemu_ops->close(qctx) == 0);
                assert(nat_ops->close(nctx) == 0);
                free(pcm);
                free(qout);
                free(nout);
                return;
            }
            exit(1);
        }
        qlats[i] = qt1 - qt0;
        nlats[i] = nt1 - nt0;
    }

    /* Test set_bitrate + adjust_bitrate */
    uint32_t qbr = 0, nbr = 0;
    int qsr = qemu_ops->set_bitrate(qctx, 6, &qbr);
    int nsr = nat_ops->set_bitrate(nctx, 6, &nbr);
    if (qsr != nsr || (qsr == 0 && qbr != nbr)) {
        fprintf(stderr, "FAIL set_bitrate %s: rc=(%d,%d) br=(%u,%u)\n", label, qsr, nsr, qbr, nbr);
        if (!g_test_all) exit(1);
        g_failures++;
    }
    int qar = qemu_ops->adjust_bitrate(qctx, 4, &qbr);
    int nar = nat_ops->adjust_bitrate(nctx, 4, &nbr);
    if (qar != nar || (qar == 0 && qbr != nbr)) {
        fprintf(stderr, "FAIL adjust_bitrate %s: rc=(%d,%d) br=(%u,%u)\n", label, qar, nar, qbr, nbr);
        if (!g_test_all) exit(1);
        g_failures++;
    }

    assert(qemu_ops->close(qctx) == 0);
    assert(nat_ops->close(nctx) == 0);

    qsort(qlats, 200, sizeof(uint64_t), cmp_u64);
    qsort(nlats, 200, sizeof(uint64_t), cmp_u64);
    double qp50 = (double)qlats[100] / 1000.0;
    double np50 = (double)nlats[100] / 1000.0;
    printf("PASS %-24s | 200/200 frames BIT-EXACT | QEMU p50=%6.1f us | Native p50=%5.1f us (%.1fx faster)\n",
           label, qp50, np50, np50 > 0.0 ? (qp50 / np50) : 0.0);

    free(pcm);
    free(qout);
    free(nout);
}

int main(void) {
    const char *qemu = getenv("QEMU_AARCH64");
    if (!qemu || !qemu[0]) qemu = "/usr/bin/qemu-aarch64-static";
    const char *sysroot = getenv("LHDC_SYSROOT");
    if (!sysroot || !sysroot[0]) sysroot = "../../extracted/sysroot";
    const char *worker = getenv("LHDC_WORKER_BIN");
    if (!worker || !worker[0]) worker = "../android-bionic-qemu/build/lhdc-codec-worker";

    const char *sock = g_sock_path;
    unlink(sock);
    g_test_all = getenv("LHDC_TEST_ALL") != NULL;
    atexit(cleanup_qemu);

    pid_t pid = fork();
    assert(pid >= 0);
    if (pid == 0) {
        execl(qemu,
              "qemu-aarch64-static",
              "-E", "LD_LIBRARY_PATH=/system/lib64",
              "-L", sysroot,
              worker,
              "--socket", sock,
              (char *)NULL);
        _exit(127);
    }
    g_qemu_pid = pid;

    const lhdc_encoder_ops_t *qemu_ops = lhdc_bionic_qemu_get_encoder_ops();
    const lhdc_encoder_ops_t *nat_ops = lhdc_native_aot_get_encoder_ops();

    void *qctx = NULL;
    for (int i = 0; i < 50; i++) {
        qctx = qemu_ops->create(sock);
        if (qctx) break;
        struct timespec ts = {0, 20000000L};
        nanosleep(&ts, NULL);
    }
    assert(qctx != NULL);
    void *nctx = nat_ops->create(NULL);
    assert(nctx != NULL);

    printf("=== LHDC4PC Bit-Exact Oracle Verification (Native AOT vs ARM64 QEMU) ===\n");
    const struct { const char *name; lhdc_encoder_config_t cfg; } cases[] = {
        { "V5 44.1k/24b 1000k", { LHDC_CODEC_V5, 44100,  LHDC_PCM_S24LE_PACKED, 8, 8, 0, 1021, 20, 0 } },
        { "V5 48k/16b 500k",    { LHDC_CODEC_V5, 48000,  LHDC_PCM_S16LE,        6, 8, 0, 1021, 20, 0 } },
        { "V5 48k/24b 500k",    { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 6, 8, 0, 1021, 20, 0 } },
        { "V5 48k/24b 1000k",   { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 8, 8, 0, 1021, 20, 0 } },
        { "V5 48k/24b AUTO",    { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 9, 8, 0, 1021, 20, 0 } },
        { "V5 96k/24b 1000k",   { LHDC_CODEC_V5, 96000,  LHDC_PCM_S24LE_PACKED, 8, 8, 3, 1021, 20, 0 } },
        { "V5 192k/24b 1000k",  { LHDC_CODEC_V5, 192000, LHDC_PCM_S24LE_PACKED, 8, 8, 3, 1021, 20, 0 } },
        { "V3 44.1k/24b 500k",  { LHDC_CODEC_V3, 44100,  LHDC_PCM_S24LE_PACKED, 6, 8, 0, 1021, 20, 0 } },
        { "V3 48k/16b 500k",    { LHDC_CODEC_V3, 48000,  LHDC_PCM_S16LE,        6, 8, 0, 1021, 20, 0 } },
        { "V3 48k/24b 500k",    { LHDC_CODEC_V3, 48000,  LHDC_PCM_S24LE_PACKED, 6, 8, 0, 1021, 20, 0 } },
        { "V3 96k/24b 900k",    { LHDC_CODEC_V3, 96000,  LHDC_PCM_S24LE_PACKED, 7, 8, 0, 1021, 20, 0 } },
        { "V4 48k/24b 500k",    { LHDC_CODEC_V4, 48000,  LHDC_PCM_S24LE_PACKED, 6, 8, 0, 1021, 20, 0 } },
        { "V5 48k/24b AR",      { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 8, 8, 0, 1021, 20, LHDC_FLAG_AR } },
        { "V5 48k/24b JAS",     { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 8, 8, 0, 1021, 20, LHDC_FLAG_JAS } },
        { "V5 48k/24b META",    { LHDC_CODEC_V5, 48000,  LHDC_PCM_S24LE_PACKED, 8, 8, 0, 1021, 20, LHDC_FLAG_META } },
        { "V5 48k/32b 1000k",   { LHDC_CODEC_V5, 48000,  LHDC_PCM_S32LE,        8, 8, 0, 1021, 20, 0 } },
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        run_case(qemu_ops, qctx, nat_ops, nctx, cases[i].name, &cases[i].cfg);
    }

    nat_ops->destroy(nctx);
    qemu_ops->destroy(qctx);
    cleanup_qemu();
    if (g_failures > 0) {
        fprintf(stderr, "%d CASE(S) FAILED!\n", g_failures);
        return 1;
    }
    printf("ALL %zu CASES (%zu FRAMES) 100%% BIT-EXACT!\n",
           sizeof(cases) / sizeof(cases[0]),
           (sizeof(cases) / sizeof(cases[0])) * 200);
    return 0;
}
