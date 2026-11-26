#define _POSIX_C_SOURCE 200809L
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

static void fill_sine_s24_packed(uint8_t *pcm, uint32_t samples_per_ch, uint32_t sr, uint32_t offset) {
    const double two_pi_f = 6.283185307179586 * 1000.0 / (double)sr;
    for (uint32_t i = 0; i < samples_per_ch; i++) {
        int32_t v = (int32_t)(sin(two_pi_f * (double)(offset + i)) * 0.5 * 8388607.0);
        uint8_t *p = pcm + i * 6;
        p[0] = (uint8_t)(v & 0xff);
        p[1] = (uint8_t)((v >> 8) & 0xff);
        p[2] = (uint8_t)((v >> 16) & 0xff);
        p[3] = p[0];
        p[4] = p[1];
        p[5] = p[2];
    }
}

int main(void) {
    const char *qemu = getenv("QEMU_AARCH64");
    if (!qemu || !qemu[0]) qemu = "/usr/bin/qemu-aarch64-static";
    const char *sysroot = getenv("LHDC_SYSROOT");
    if (!sysroot || !sysroot[0]) sysroot = "../../extracted/sysroot";
    const char *worker = getenv("LHDC_WORKER_BIN");
    if (!worker || !worker[0]) worker = "./build/lhdc-codec-worker";

    const char *sock = "/tmp/lhdc_bridge_test.sock";
    unlink(sock);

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

    lhdc_bridge_ctx_t *ctx = NULL;
    for (int i = 0; i < 50; i++) {
        ctx = lhdc_bridge_connect(sock);
        if (ctx) break;
        struct timespec ts = {0, 20000000L};
        nanosleep(&ts, NULL);
    }
    assert(ctx != NULL);
    assert(lhdc_bridge_ping(ctx) == 0);
    printf("PASS: PING\n");

    /* Test LHDC V5 96kHz / 24-bit / 1000 kbps */
    lhdc_open_req_t cfg = {
        .codec_version = LHDC_CODEC_V5,
        .sample_rate = 96000,
        .bits_per_sample = 24,
        .bitrate_inx = 8,
        .max_bitrate_inx = 8,
        .min_bitrate_inx = 3,
        .mtu = 1021,
        .interval = 20,
        .feature_flags = 0,
    };
    lhdc_open_resp_t info;
    assert(lhdc_bridge_open(ctx, &cfg, &info) == 0);
    assert(info.samples_per_frame == 480);
    assert(info.bytes_per_frame == 480 * 2 * 3);

    uint8_t *pcm = malloc(info.bytes_per_frame);
    uint8_t *out = malloc(8192);
    uint64_t lats[200];
    uint64_t total_bytes = 0;
    uint32_t total_frames = 0;

    for (int i = 0; i < 200; i++) {
        fill_sine_s24_packed(pcm, info.samples_per_frame, 96000, (uint32_t)i * info.samples_per_frame);
        uint32_t w = 0, f = 0, br = 0;
        uint64_t t0 = now_ns();
        int rc = lhdc_bridge_encode(ctx, pcm, info.bytes_per_frame, out, 8192, &w, &f, &br);
        uint64_t t1 = now_ns();
        assert(rc == 0);
        lats[i] = t1 - t0;
        total_bytes += w;
        total_frames += f;
    }
    qsort(lats, 200, sizeof(uint64_t), cmp_u64);
    printf("PASS: V5 96k/24b IPC encode: bytes=%llu frames=%u | lat us: p50=%llu p95=%llu p99=%llu max=%llu\n",
           (unsigned long long)total_bytes, total_frames,
           (unsigned long long)(lats[100] / 1000),
           (unsigned long long)(lats[190] / 1000),
           (unsigned long long)(lats[198] / 1000),
           (unsigned long long)(lats[199] / 1000));
    assert(total_bytes > 0 && total_frames == 200);

    /* Test bitrate change & ABR */
    uint32_t new_br = 0;
    assert(lhdc_bridge_set_bitrate(ctx, 6, &new_br) == 0);
    printf("PASS: SET_BITRATE -> %u bps\n", new_br);
    assert(lhdc_bridge_close(ctx) == 0);

    /* Test LHDC V3 48kHz / 24-bit */
    cfg.codec_version = LHDC_CODEC_V3;
    cfg.sample_rate = 48000;
    cfg.bitrate_inx = 6;
    assert(lhdc_bridge_open(ctx, &cfg, &info) == 0);
    assert(info.samples_per_frame == 256);
    uint32_t v3_bytes = 0, v3_frames = 0, br = 0;
    for (int i = 0; i < 10; i++) {
        uint32_t w = 0, f = 0;
        fill_sine_s24_packed(pcm, info.samples_per_frame, 48000, (uint32_t)i * info.samples_per_frame);
        assert(lhdc_bridge_encode(ctx, pcm, info.bytes_per_frame, out, 8192, &w, &f, &br) == 0);
        v3_bytes += w;
        v3_frames += f;
    }
    assert(v3_bytes > 0 && v3_frames > 0);
    printf("PASS: V3 48k/24b IPC encode (10 calls): bytes=%u frames=%u br=%u bps\n", v3_bytes, v3_frames, br);
    lhdc_bridge_disconnect(ctx);

    /* Test reconnect on same persistent worker */
    ctx = lhdc_bridge_connect(sock);
    assert(ctx != NULL);
    assert(lhdc_bridge_ping(ctx) == 0);
    lhdc_bridge_disconnect(ctx);
    printf("PASS: Reconnect\n");

    free(pcm);
    free(out);
    kill(pid, SIGTERM);
    waitpid(pid, NULL, 0);
    unlink(sock);
    printf("ALL BRIDGE TESTS PASSED\n");
    return 0;
}
