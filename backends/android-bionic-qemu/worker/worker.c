#include <stdint.h>
#include <stddef.h>
#include "lhdc_ipc.h"

/* Minimal Bionic libc/libdl/libm declarations (no glibc headers!) */
#define AF_UNIX     1
#define SOCK_STREAM 1
#define RTLD_NOW    2
#define CLOCK_MONOTONIC 1
#define SOL_SOCKET  1
#define SO_RCVTIMEO 20
#define EINTR       4

struct sockaddr {
    uint16_t sa_family;
    char sa_data[14];
};

struct sockaddr_un {
    uint16_t sun_family;
    char sun_path[108];
};

struct timespec {
    int64_t tv_sec;
    int64_t tv_nsec;
};

typedef int64_t ssize_t;
typedef uint32_t socklen_t;

extern void *dlopen(const char *filename, int flags);
extern void *dlsym(void *handle, const char *symbol);
extern const char *dlerror(void);

extern void *malloc(size_t size);
extern void free(void *ptr);
extern void *memset(void *s, int c, size_t n);
extern void *memcpy(void *dest, const void *src, size_t n);
extern size_t strlen(const char *s);
extern int strcmp(const char *s1, const char *s2);
extern int printf(const char *fmt, ...);
extern int snprintf(char *str, size_t size, const char *fmt, ...);
extern void exit(int status) __attribute__((noreturn));
extern char *getenv(const char *name);

extern int socket(int domain, int type, int protocol);
extern int bind(int sockfd, const struct sockaddr *addr, socklen_t addrlen);
extern int listen(int sockfd, int backlog);
extern int accept(int sockfd, struct sockaddr *addr, socklen_t *addrlen);
extern ssize_t read(int fd, void *buf, size_t count);
extern ssize_t write(int fd, const void *buf, size_t count);
extern int close(int fd);
extern int unlink(const char *pathname);
extern int clock_gettime(int clk_id, struct timespec *tp);
extern int *__errno(void);
extern double sin(double x);

/* Function pointer types for liblhdcv5BT_enc.so */
typedef int (*fn_v5_get_handle)(int version, void **handle);
typedef int (*fn_v5_free_handle)(void *handle);
typedef int (*fn_v5_init_encoder)(void *handle, uint32_t sample_rate, uint32_t bits_per_sample,
                                  uint32_t bitrate_inx, uint32_t mtu, uint32_t interval);
typedef int (*fn_v5_get_block_size)(void *handle, int *samples_per_frame);
typedef int (*fn_v5_encode)(void *handle, const void *in_pcm, uint32_t in_bytes,
                            void *out_buf, uint32_t out_len, uint32_t *written, uint32_t *out_frames);
typedef int (*fn_v5_set_bitrate)(void *handle, uint32_t bitrate_inx);
typedef int (*fn_v5_get_bitrate)(void *handle, uint32_t *bitrate_kbps);
typedef int (*fn_v5_set_max_bitrate)(void *handle, uint32_t bitrate_inx);
typedef int (*fn_v5_set_min_bitrate)(void *handle, uint32_t bitrate_inx);
typedef int (*fn_v5_adjust_bitrate)(void *handle, int queue_len);
typedef int (*fn_v5_set_ext_func_state)(void *handle, uint32_t field, int enabled,
                                         const void *meta_buf, uint32_t meta_len);

/* Function pointer types for liblhdcBT_enc.so */
typedef void *(*fn_v3_get_handle)(int version);
typedef int (*fn_v3_free_handle)(void *handle);
typedef int (*fn_v3_init_encoder)(void *handle, int sample_rate, int bits_per_sample,
                                  int bitrate_inx, int dual_ch, int need_padding,
                                  int mtu, int interval);
typedef int (*fn_v3_get_block_size)(void *handle);
typedef int (*fn_v3_encode_v3)(void *handle, const void *in_pcm, void *out_buf,
                               uint32_t *written, uint32_t *out_frames);
typedef int (*fn_v3_set_bitrate)(void *handle, int bitrate_inx);
typedef int (*fn_v3_get_bitrate)(void *handle);
typedef int (*fn_v3_set_max_bitrate)(void *handle, int bitrate_inx);
typedef int (*fn_v3_adjust_bitrate)(void *handle, int queue_len);

static struct {
    void *so;
    fn_v5_get_handle get_handle;
    fn_v5_free_handle free_handle;
    fn_v5_init_encoder init_encoder;
    fn_v5_get_block_size get_block_size;
    fn_v5_encode encode;
    fn_v5_set_bitrate set_bitrate;
    fn_v5_get_bitrate get_bitrate;
    fn_v5_set_max_bitrate set_max_bitrate;
    fn_v5_set_min_bitrate set_min_bitrate;
    fn_v5_adjust_bitrate adjust_bitrate;
    fn_v5_set_ext_func_state set_ext_func_state;
} g_v5;

static struct {
    void *so;
    fn_v3_get_handle get_handle;
    fn_v3_free_handle free_handle;
    fn_v3_init_encoder init_encoder;
    fn_v3_get_block_size get_block_size;
    fn_v3_encode_v3 encode_v3;
    fn_v3_set_bitrate set_bitrate;
    fn_v3_get_bitrate get_bitrate;
    fn_v3_set_max_bitrate set_max_bitrate;
    fn_v3_adjust_bitrate adjust_bitrate;
} g_v3;

static int load_libs(void) {
    g_v5.so = dlopen("liblhdcv5BT_enc.so", RTLD_NOW);
    if (!g_v5.so) {
        printf("ERR: dlopen liblhdcv5BT_enc.so failed: %s\n", dlerror());
        return -1;
    }
    g_v5.get_handle = (fn_v5_get_handle)dlsym(g_v5.so, "lhdcv5BT_get_handle");
    g_v5.free_handle = (fn_v5_free_handle)dlsym(g_v5.so, "lhdcv5BT_free_handle");
    g_v5.init_encoder = (fn_v5_init_encoder)dlsym(g_v5.so, "lhdcv5BT_init_encoder");
    g_v5.get_block_size = (fn_v5_get_block_size)dlsym(g_v5.so, "lhdcv5BT_get_block_Size");
    g_v5.encode = (fn_v5_encode)dlsym(g_v5.so, "lhdcv5BT_encode");
    g_v5.set_bitrate = (fn_v5_set_bitrate)dlsym(g_v5.so, "lhdcv5BT_set_bitrate");
    g_v5.get_bitrate = (fn_v5_get_bitrate)dlsym(g_v5.so, "lhdcv5BT_get_bitrate");
    g_v5.set_max_bitrate = (fn_v5_set_max_bitrate)dlsym(g_v5.so, "lhdcv5BT_set_max_bitrate");
    g_v5.set_min_bitrate = (fn_v5_set_min_bitrate)dlsym(g_v5.so, "lhdcv5BT_set_min_bitrate");
    g_v5.adjust_bitrate = (fn_v5_adjust_bitrate)dlsym(g_v5.so, "lhdcv5BT_adjust_bitrate");
    g_v5.set_ext_func_state = (fn_v5_set_ext_func_state)dlsym(g_v5.so, "lhdcv5BT_set_ext_func_state");

    if (!g_v5.get_handle || !g_v5.free_handle || !g_v5.init_encoder ||
        !g_v5.get_block_size || !g_v5.encode || !g_v5.set_bitrate || !g_v5.get_bitrate) {
        printf("ERR: missing symbol in liblhdcv5BT_enc.so\n");
        return -1;
    }

    g_v3.so = dlopen("liblhdcBT_enc.so", RTLD_NOW);
    if (!g_v3.so) {
        printf("ERR: dlopen liblhdcBT_enc.so failed: %s\n", dlerror());
        return -1;
    }
    g_v3.get_handle = (fn_v3_get_handle)dlsym(g_v3.so, "lhdcBT_get_handle");
    g_v3.free_handle = (fn_v3_free_handle)dlsym(g_v3.so, "lhdcBT_free_handle");
    g_v3.init_encoder = (fn_v3_init_encoder)dlsym(g_v3.so, "lhdcBT_init_encoder");
    g_v3.get_block_size = (fn_v3_get_block_size)dlsym(g_v3.so, "lhdcBT_get_block_Size");
    g_v3.encode_v3 = (fn_v3_encode_v3)dlsym(g_v3.so, "lhdcBT_encodeV3");
    g_v3.set_bitrate = (fn_v3_set_bitrate)dlsym(g_v3.so, "lhdcBT_set_bitrate");
    g_v3.get_bitrate = (fn_v3_get_bitrate)dlsym(g_v3.so, "lhdcBT_get_bitrate");
    g_v3.set_max_bitrate = (fn_v3_set_max_bitrate)dlsym(g_v3.so, "lhdcBT_set_max_bitrate");
    g_v3.adjust_bitrate = (fn_v3_adjust_bitrate)dlsym(g_v3.so, "lhdcBT_adjust_bitrate");

    if (!g_v3.get_handle || !g_v3.free_handle || !g_v3.init_encoder ||
        !g_v3.get_block_size || !g_v3.encode_v3 || !g_v3.set_bitrate || !g_v3.get_bitrate) {
        printf("ERR: missing symbol in liblhdcBT_enc.so\n");
        return -1;
    }
    return 0;
}

static uint64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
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

static void sort_u64(uint64_t *arr, int n) {
    for (int i = 1; i < n; i++) {
        uint64_t k = arr[i];
        int j = i - 1;
        while (j >= 0 && arr[j] > k) {
            arr[j + 1] = arr[j];
            j--;
        }
        arr[j + 1] = k;
    }
}

static int test_v5_case(uint32_t sr, uint32_t bps, uint32_t bitrate_inx, uint32_t mtu, uint32_t interval) {
    void *h = NULL;
    int rc = g_v5.get_handle(1, &h);
    if (rc != 0 || !h) {
        printf("FAIL v5 get_handle sr=%u rc=%d\n", sr, rc);
        return -1;
    }
    rc = g_v5.init_encoder(h, sr, bps, bitrate_inx, mtu, interval);
    if (rc != 0) {
        printf("FAIL v5 init_encoder sr=%u bps=%u inx=%u rc=%d\n", sr, bps, bitrate_inx, rc);
        g_v5.free_handle(h);
        return -1;
    }
    int blk = 0;
    rc = g_v5.get_block_size(h, &blk);
    if (rc != 0 || blk <= 0) {
        printf("FAIL v5 get_block_Size rc=%d blk=%d\n", rc, blk);
        g_v5.free_handle(h);
        return -1;
    }
    uint32_t br = 0;
    g_v5.get_bitrate(h, &br);

    uint32_t ch_bytes = bps / 8;
    uint32_t pcm_bytes = (uint32_t)blk * 2 * ch_bytes;
    uint8_t *pcm = (uint8_t *)malloc(pcm_bytes);
    uint8_t *out = (uint8_t *)malloc(4096);
    uint64_t lats[200];
    uint64_t total_written = 0;
    uint32_t total_frames = 0;

    for (int i = 0; i < 200; i++) {
        fill_sine_pcm(pcm, (uint32_t)blk, sr, bps, (uint32_t)i * (uint32_t)blk);
        uint32_t written = 0, frames = 0;
        uint64_t t0 = now_ns();
        rc = g_v5.encode(h, pcm, pcm_bytes, out, 4096, &written, &frames);
        uint64_t t1 = now_ns();
        if (rc != 0) {
            printf("FAIL v5 encode frame=%d rc=%d\n", i, rc);
            free(pcm); free(out); g_v5.free_handle(h);
            return -1;
        }
        if (i < 3) {
            printf("  [v5 sr=%u inx=%u call=%d] written=%u frames=%u\n", sr, bitrate_inx, i, written, frames);
        }
        lats[i] = t1 - t0;
        total_written += written;
        total_frames += frames;
    }

    sort_u64(lats, 200);
    printf("PASS v5 sr=%u bps=%u inx=%u br=%u kbps blk=%d out_bytes=%llu out_frames=%u | lat us: p50=%llu p95=%llu p99=%llu max=%llu\n",
           sr, bps, bitrate_inx, br, blk, (unsigned long long)total_written, total_frames,
           (unsigned long long)(lats[100] / 1000),
           (unsigned long long)(lats[190] / 1000),
           (unsigned long long)(lats[198] / 1000),
           (unsigned long long)(lats[199] / 1000));

    free(pcm);
    free(out);
    g_v5.free_handle(h);
    return (total_written > 0 && total_frames > 0) ? 0 : -1;
}

static int test_v3_case(int ver, int sr, int bps, int bitrate_inx, int mtu, int interval) {
    void *h = g_v3.get_handle(ver);
    if (!h) {
        printf("FAIL v3 get_handle ver=%d\n", ver);
        return -1;
    }
    int rc = g_v3.init_encoder(h, sr, bps, bitrate_inx, 0, 0, mtu, interval);
    if (rc != 0) {
        printf("FAIL v3 init_encoder ver=%d sr=%d bps=%d inx=%d rc=%d\n", ver, sr, bps, bitrate_inx, rc);
        g_v3.free_handle(h);
        return -1;
    }
    int blk = g_v3.get_block_size(h);
    int br = g_v3.get_bitrate(h);
    if (blk <= 0) {
        printf("FAIL v3 get_block_Size=%d\n", blk);
        g_v3.free_handle(h);
        return -1;
    }
    uint32_t ch_bytes = (uint32_t)bps / 8;
    uint32_t pcm_bytes = (uint32_t)blk * 2 * ch_bytes;
    uint8_t *pcm = (uint8_t *)malloc(pcm_bytes);
    uint8_t *out = (uint8_t *)malloc(4096);
    uint64_t lats[200];
    uint64_t total_written = 0;
    uint32_t total_frames = 0;

    for (int i = 0; i < 200; i++) {
        fill_sine_pcm(pcm, (uint32_t)blk, (uint32_t)sr, (uint32_t)bps, (uint32_t)i * (uint32_t)blk);
        uint32_t written = 0, frames = 0;
        uint64_t t0 = now_ns();
        rc = g_v3.encode_v3(h, pcm, out, &written, &frames);
        uint64_t t1 = now_ns();
        if (rc < 0) {
            printf("FAIL v3 encodeV3 frame=%d rc=%d\n", i, rc);
            free(pcm); free(out); g_v3.free_handle(h);
            return -1;
        }
        lats[i] = t1 - t0;
        total_written += written;
        total_frames += frames;
    }

    sort_u64(lats, 200);
    printf("PASS v3(ver=%d) sr=%d bps=%d inx=%d br=%d kbps blk=%d out_bytes=%llu out_frames=%u | lat us: p50=%llu p95=%llu p99=%llu max=%llu\n",
           ver, sr, bps, bitrate_inx, br, blk, (unsigned long long)total_written, total_frames,
           (unsigned long long)(lats[100] / 1000),
           (unsigned long long)(lats[190] / 1000),
           (unsigned long long)(lats[198] / 1000),
           (unsigned long long)(lats[199] / 1000));

    free(pcm);
    free(out);
    g_v3.free_handle(h);
    return (total_written > 0 && total_frames > 0) ? 0 : -1;
}

static int run_self_test(void) {
    printf("=== LHDC ARM64 Bionic Worker Self-Test ===\n");
    if (test_v5_case(48000, 24, 6, 1021, 20) != 0) return 1;  /* 500 kbps */
    if (test_v5_case(48000, 24, 8, 1021, 20) != 0) return 1;  /* 1000 kbps */
    if (test_v5_case(48000, 24, 9, 1021, 20) != 0) return 1;  /* AUTO */
    if (test_v5_case(96000, 24, 8, 1021, 20) != 0) return 1;  /* 96k/24b 1000 kbps */
    if (test_v5_case(192000, 24, 8, 1021, 20) != 0) return 1; /* 192k/24b 1000 kbps */
    if (test_v5_case(48000, 16, 6, 1021, 20) != 0) return 1;  /* 48k/16b 500 kbps */
    if (test_v3_case(2, 48000, 24, 6, 1021, 20) != 0) return 1;
    if (test_v3_case(2, 48000, 24, 8, 1021, 20) != 0) return 1;
    if (test_v3_case(2, 96000, 24, 8, 1021, 20) != 0) return 1;
    printf("ALL SELF-TESTS PASSED\n");
    return 0;
}

static int read_exact(int fd, void *buf, size_t n) {
    uint8_t *p = (uint8_t *)buf;
    size_t got = 0;
    while (got < n) {
        ssize_t r = read(fd, p + got, n - got);
        if (r < 0) {
            if (*__errno() == EINTR) continue;
            return -1;
        }
        if (r == 0) return -1;
        got += (size_t)r;
    }
    return 0;
}

static int write_exact(int fd, const void *buf, size_t n) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t sent = 0;
    while (sent < n) {
        ssize_t w = write(fd, p + sent, n - sent);
        if (w < 0) {
            if (*__errno() == EINTR) continue;
            return -1;
        }
        sent += (size_t)w;
    }
    return 0;
}

static void handle_client(int cfd) {
    void *handle = NULL;
    uint32_t active_ver = 0;
    uint32_t samples_per_frame = 0;
    uint32_t bytes_per_frame = 0;

    uint8_t *rx_buf = (uint8_t *)malloc(65536);
    uint8_t *tx_buf = (uint8_t *)malloc(65536);
    if (!rx_buf || !tx_buf) {
        free(rx_buf);
        free(tx_buf);
        close(cfd);
        return;
    }

    for (;;) {
        lhdc_ipc_hdr_t req;
        if (read_exact(cfd, &req, sizeof(req)) != 0) break;
        if (req.magic != LHDC_IPC_MAGIC || req.payload_len > 65536) break;
        if (req.payload_len > 0 && read_exact(cfd, rx_buf, req.payload_len) != 0) break;

        lhdc_ipc_hdr_t resp;
        memset(&resp, 0, sizeof(resp));
        resp.magic = LHDC_IPC_MAGIC;
        resp.cmd = req.cmd;
        uint32_t resp_len = 0;

        switch (req.cmd) {
        case LHDC_CMD_PING:
            resp.status = 0;
            resp.arg0 = LHDC_IPC_VERSION;
            break;

        case LHDC_CMD_OPEN: {
            if (req.payload_len != sizeof(lhdc_open_req_t)) {
                resp.status = -1;
                break;
            }
            if (handle) {
                if (active_ver == LHDC_CODEC_V5) g_v5.free_handle(handle);
                else g_v3.free_handle(handle);
                handle = NULL;
            }
            lhdc_open_req_t *cfg = (lhdc_open_req_t *)rx_buf;
            active_ver = cfg->codec_version;
            uint32_t br = 0;
            int rc = -1;
            if (active_ver == LHDC_CODEC_V5) {
                rc = g_v5.get_handle(1, &handle);
                if (rc == 0 && handle) {
                    rc = g_v5.init_encoder(handle, cfg->sample_rate, cfg->bits_per_sample,
                                           cfg->bitrate_inx, cfg->mtu, cfg->interval);
                    if (rc == 0) {
                        if (cfg->max_bitrate_inx) g_v5.set_max_bitrate(handle, cfg->max_bitrate_inx);
                        if (cfg->min_bitrate_inx) g_v5.set_min_bitrate(handle, cfg->min_bitrate_inx);
                        if (g_v5.set_ext_func_state) {
                            static const uint8_t zero_meta[8] = {0};
                            g_v5.set_ext_func_state(handle, 0, (cfg->feature_flags & LHDC_FLAG_AR) ? 1 : 0, NULL, 0);
                            g_v5.set_ext_func_state(handle, 2, (cfg->feature_flags & LHDC_FLAG_JAS) ? 1 : 0, NULL, 0);
                            if (cfg->feature_flags & LHDC_FLAG_META)
                                g_v5.set_ext_func_state(handle, 3, 1, zero_meta, 8);
                        }
                        int blk = 0;
                        g_v5.get_block_size(handle, &blk);
                        samples_per_frame = (uint32_t)blk;
                        g_v5.get_bitrate(handle, &br);
                    }
                }
            } else {
                int ver_arg = (active_ver == LHDC_CODEC_V4) ? 4 : 2;
                handle = g_v3.get_handle(ver_arg);
                if (handle) {
                    rc = g_v3.init_encoder(handle, (int)cfg->sample_rate, (int)cfg->bits_per_sample,
                                           (int)cfg->bitrate_inx, 0, 0, (int)cfg->mtu, (int)cfg->interval);
                    if (rc == 0) {
                        if (cfg->max_bitrate_inx) g_v3.set_max_bitrate(handle, (int)cfg->max_bitrate_inx);
                        samples_per_frame = (uint32_t)g_v3.get_block_size(handle);
                        br = (uint32_t)g_v3.get_bitrate(handle);
                    }
                }
            }
            if (rc != 0 || !handle || samples_per_frame == 0) {
                if (handle) {
                    if (active_ver == LHDC_CODEC_V5) g_v5.free_handle(handle);
                    else g_v3.free_handle(handle);
                    handle = NULL;
                }
                resp.status = (rc != 0) ? rc : -1;
            } else {
                uint32_t ch_bytes = cfg->bits_per_sample / 8;
                bytes_per_frame = samples_per_frame * 2 * ch_bytes;
                lhdc_open_resp_t *or = (lhdc_open_resp_t *)tx_buf;
                or->samples_per_frame = samples_per_frame;
                or->bytes_per_frame = bytes_per_frame;
                or->bitrate_kbps = br;
                resp_len = sizeof(*or);
                resp.status = 0;
            }
            break;
        }

        case LHDC_CMD_GET_BLOCK_SIZE:
            if (!handle) {
                resp.status = -2;
            } else {
                resp.status = 0;
                resp.arg0 = samples_per_frame;
                resp.arg1 = bytes_per_frame;
            }
            break;

        case LHDC_CMD_ENCODE: {
            if (!handle) {
                resp.status = -2;
                break;
            }
            uint32_t written = 0, out_frames = 0, br = 0;
            int rc;
            if (active_ver == LHDC_CODEC_V5) {
                rc = g_v5.encode(handle, rx_buf, req.payload_len, tx_buf, 65536, &written, &out_frames);
                g_v5.get_bitrate(handle, &br);
            } else {
                rc = g_v3.encode_v3(handle, rx_buf, tx_buf, &written, &out_frames);
                br = (uint32_t)g_v3.get_bitrate(handle);
                if (rc >= 0) rc = 0;
            }
            resp.status = rc;
            resp.arg0 = written;
            resp.arg1 = out_frames;
            resp.arg2 = br;
            if (rc == 0 && written <= 65536) resp_len = written;
            break;
        }

        case LHDC_CMD_SET_BITRATE:
            if (!handle) {
                resp.status = -2;
            } else if (active_ver == LHDC_CODEC_V5) {
                uint32_t br = 0;
                resp.status = g_v5.set_bitrate(handle, req.arg0);
                g_v5.get_bitrate(handle, &br);
                resp.arg0 = br;
            } else {
                resp.status = g_v3.set_bitrate(handle, (int)req.arg0);
                resp.arg0 = (uint32_t)g_v3.get_bitrate(handle);
            }
            break;

        case LHDC_CMD_ADJUST_BITRATE:
            if (!handle) {
                resp.status = -2;
            } else if (active_ver == LHDC_CODEC_V5) {
                uint32_t br = 0;
                resp.status = g_v5.adjust_bitrate(handle, (int)req.arg0);
                g_v5.get_bitrate(handle, &br);
                resp.arg0 = br;
            } else {
                resp.status = g_v3.adjust_bitrate(handle, (int)req.arg0);
                resp.arg0 = (uint32_t)g_v3.get_bitrate(handle);
            }
            break;

        case LHDC_CMD_CLOSE:
            if (handle) {
                if (active_ver == LHDC_CODEC_V5) g_v5.free_handle(handle);
                else g_v3.free_handle(handle);
                handle = NULL;
            }
            resp.status = 0;
            break;

        default:
            resp.status = -1;
            break;
        }

        resp.payload_len = resp_len;
        if (write_exact(cfd, &resp, sizeof(resp)) != 0) break;
        if (resp_len > 0 && write_exact(cfd, tx_buf, resp_len) != 0) break;
    }

    if (handle) {
        if (active_ver == LHDC_CODEC_V5) g_v5.free_handle(handle);
        else g_v3.free_handle(handle);
    }
    free(rx_buf);
    free(tx_buf);
    close(cfd);
}

int main(int argc, char **argv, char **envp) {
    (void)envp;
    if (load_libs() != 0) return 1;

    if (argc >= 2 && strcmp(argv[1], "--self-test") == 0) {
        return run_self_test();
    }

    char sock_path[108];
    if (argc >= 3 && strcmp(argv[1], "--socket") == 0) {
        snprintf(sock_path, sizeof(sock_path), "%s", argv[2]);
    } else {
        const char *env_sock = getenv("LHDC_CODEC_SOCK");
        if (env_sock && env_sock[0]) {
            snprintf(sock_path, sizeof(sock_path), "%s", env_sock);
        } else {
            const char *xdg = getenv("XDG_RUNTIME_DIR");
            snprintf(sock_path, sizeof(sock_path), "%s/lhdc-codec.sock", xdg ? xdg : "/tmp");
        }
    }

    unlink(sock_path);
    int sfd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (sfd < 0) {
        printf("ERR: socket() failed\n");
        return 1;
    }
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", sock_path);

    if (bind(sfd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        printf("ERR: bind(%s) failed\n", sock_path);
        close(sfd);
        return 1;
    }
    if (listen(sfd, 8) != 0) {
        printf("ERR: listen() failed\n");
        close(sfd);
        return 1;
    }
    printf("lhdc-codec-worker listening on %s\n", sock_path);

    for (;;) {
        int cfd = accept(sfd, NULL, NULL);
        if (cfd < 0) {
            if (*__errno() == EINTR) continue;
            break;
        }
        handle_client(cfd);
    }
    close(sfd);
    return 0;
}
