/* SPDX-License-Identifier: MIT */
#define _POSIX_C_SOURCE 200809L
#include "lhdc_unified_backend.h"
#include "lhdc_opensource_backend.h"

#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef const lhdc_encoder_ops_t *(*lhdc_get_ops_fn)(void);

static pthread_once_t g_init_once = PTHREAD_ONCE_INIT;
static const lhdc_encoder_ops_t *g_active_ops = NULL;
static void *g_native_dl = NULL;
static int g_native_loaded = 0;
static char g_loaded_path[512] = {0};

static int try_load_native(const char *path)
{
    if (!path || !path[0])
        return 0;

    void *dl = dlopen(path, RTLD_NOW | RTLD_LOCAL);
    if (!dl)
        return 0;

    lhdc_get_ops_fn get_ops = (lhdc_get_ops_fn)dlsym(dl, "lhdc_native_aot_get_encoder_ops");
    if (!get_ops) {
        dlclose(dl);
        return 0;
    }

    const lhdc_encoder_ops_t *ops = get_ops();
    if (!ops || !ops->create || !ops->destroy || !ops->ping || !ops->open ||
        !ops->encode || !ops->set_bitrate || !ops->adjust_bitrate || !ops->close) {
        dlclose(dl);
        return 0;
    }

    void *ctx = ops->create(NULL);
    int ok = (ctx != NULL && ops->ping(ctx) == 0);
    if (ctx)
        ops->destroy(ctx);

    if (!ok) {
        dlclose(dl);
        return 0;
    }

    g_native_dl = dl;
    g_active_ops = ops;
    g_native_loaded = 1;
    snprintf(g_loaded_path, sizeof(g_loaded_path), "%s", path);
    return 1;
}

static void unified_init(void)
{
    const char *force = getenv("LHDC_FORCE_BACKEND");
    if (force && strcmp(force, "opensource") == 0) {
        g_active_ops = lhdc_opensource_get_encoder_ops();
        g_native_loaded = 0;
        g_loaded_path[0] = '\0';
        return;
    }

    const char *env_so = getenv("LHDC_NATIVE_AOT_SO");
    if (env_so && env_so[0] && try_load_native(env_so))
        return;

    const char *home = getenv("HOME");
    if (home && home[0]) {
        char user_so[512];
        snprintf(user_so, sizeof(user_so), "%s/.local/lib/lhdc4pc/liblhdc_native.so", home);
        if (try_load_native(user_so))
            return;
    }

    if (try_load_native("/usr/local/lib/lhdc4pc/liblhdc_native.so"))
        return;

    if (try_load_native("liblhdc_native.so"))
        return;

    g_active_ops = lhdc_opensource_get_encoder_ops();
    g_native_loaded = 0;
    g_loaded_path[0] = '\0';
}

const lhdc_encoder_ops_t *lhdc_unified_get_encoder_ops(void)
{
    pthread_once(&g_init_once, unified_init);
    return g_active_ops;
}

int lhdc_unified_is_native_loaded(void)
{
    pthread_once(&g_init_once, unified_init);
    return g_native_loaded;
}

const char *lhdc_unified_loaded_path(void)
{
    pthread_once(&g_init_once, unified_init);
    return g_native_loaded ? g_loaded_path : NULL;
}
