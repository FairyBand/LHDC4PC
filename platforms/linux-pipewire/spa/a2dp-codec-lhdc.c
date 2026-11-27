/* Spa A2DP LHDC V5 / V3 codec (backed by ARM64 Bionic IPC bridge) */
/* SPDX-License-Identifier: MIT */

#include <unistd.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <time.h>
#include <arpa/inet.h>

#include <spa/utils/string.h>
#include <spa/utils/dict.h>
#include <spa/pod/parser.h>
#include <spa/param/props.h>
#include <spa/param/audio/format.h>

#include "rtp.h"
#include "media-codecs.h"
#include "lhdc_a2dp_defs.h"
#include "lhdc_codec_api.h"

#ifdef LHDC_BACKEND_BIONIC_IPC
#include "lhdc_bridge.h"
static inline const lhdc_encoder_ops_t *lhdc_get_ops(void) {
	return lhdc_bionic_qemu_get_encoder_ops();
}
#elif defined(LHDC_BACKEND_NATIVE_AOT)
#include "lhdc_native_backend.h"
static inline const lhdc_encoder_ops_t *lhdc_get_ops(void) {
	return lhdc_native_aot_get_encoder_ops();
}
#elif defined(LHDC_BACKEND_OPENSOURCE)
#include "lhdc_opensource_backend.h"
static inline const lhdc_encoder_ops_t *lhdc_get_ops(void) {
	return lhdc_opensource_get_encoder_ops();
}
#else
#include "lhdc_unified_backend.h"
static inline const lhdc_encoder_ops_t *lhdc_get_ops(void) {
	return lhdc_unified_get_encoder_ops();
}
#endif

#define LHDC_ABR_SOCK_BUFFER_SIZE	(6 * 1024)

typedef struct {
	a2dp_vendor_codec_t info;
	lhdc_a2dp_v5_payload_t v5;
} __attribute__((packed)) a2dp_lhdcv5_t;

typedef struct {
	a2dp_vendor_codec_t info;
	lhdc_a2dp_v3_payload_t v3;
} __attribute__((packed)) a2dp_lhdcv3_t;

static struct spa_log *log_;

struct props {
	int bitrate_inx; /* 9 = auto, 8 = 1000kbps, 7 = 900kbps, 6 = 500kbps, 5 = 400kbps */
};

struct impl {
	const lhdc_encoder_ops_t *ops;
	void *enc_ctx;
	bool is_v5;

	struct rtp_header *header;
	lhdc_media_hdr_t *lhdc_hdr;

	uint32_t rate;
	uint32_t bits_per_sample;
	uint32_t spa_format;
	uint32_t samples_per_frame;
	uint32_t bytes_per_frame;
	uint32_t bitrate_inx;
	uint32_t max_bitrate_inx;
	uint32_t min_bitrate_inx;
	uint32_t mtu;
	uint32_t frame_count;
	uint8_t seq_no;
	bool enable_abr;

	const char *profile_name;
	uint32_t negotiated_features;
	uint32_t current_bitrate_kbps;
	uint64_t frames_encoded;
	uint64_t total_encode_ns;
	uint64_t last_telemetry_ms;
};

static uint64_t mono_ns(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

static uint64_t wall_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_REALTIME, &ts);
	return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000ULL);
}

static void write_telemetry(const struct impl *this, bool active)
{
	const char *rt = getenv("XDG_RUNTIME_DIR");
	char tmp_path[512], dst_path[512];
	FILE *fp;

	if (!rt || !rt[0] || !this || !this->ops)
		return;

	snprintf(tmp_path, sizeof(tmp_path), "%s/lhdc4pc-telemetry.json.tmp", rt);
	snprintf(dst_path, sizeof(dst_path), "%s/lhdc4pc-telemetry.json", rt);

	fp = fopen(tmp_path, "w");
	if (!fp)
		return;

	double avg_us = (this->frames_encoded > 0)
		? ((double)this->total_encode_ns / (double)this->frames_encoded / 1000.0)
		: 0.0;

	fprintf(fp,
		"{\n"
		"  \"active\": %s,\n"
		"  \"backend\": \"%s\",\n"
		"  \"capabilities\": %u,\n"
		"  \"codec\": \"%s\",\n"
		"  \"profile\": \"%s\",\n"
		"  \"sample_rate\": %u,\n"
		"  \"bits_per_sample\": %u,\n"
		"  \"bitrate_kbps\": %u,\n"
		"  \"target_bitrate_inx\": %u,\n"
		"  \"abr_enabled\": %s,\n"
		"  \"mtu\": %u,\n"
		"  \"features\": {\"ar\": %s, \"jas\": %s, \"meta\": %s, \"lossless\": %s},\n"
		"  \"frames_encoded\": %llu,\n"
		"  \"avg_encode_us\": %.2f,\n"
		"  \"timestamp_ms\": %llu\n"
		"}\n",
		active ? "true" : "false",
		this->ops->name ? this->ops->name : "unknown",
		this->ops->capabilities,
		this->is_v5 ? "LHDC V5" : "LHDC V3/V4",
		this->profile_name ? this->profile_name : "unknown",
		this->rate,
		this->bits_per_sample,
		this->current_bitrate_kbps,
		this->bitrate_inx,
		this->enable_abr ? "true" : "false",
		this->mtu,
		(this->negotiated_features & LHDC_FLAG_AR) ? "true" : "false",
		(this->negotiated_features & LHDC_FLAG_JAS) ? "true" : "false",
		(this->negotiated_features & LHDC_FLAG_META) ? "true" : "false",
		(this->negotiated_features & LHDC_FLAG_LOSSLESS) ? "true" : "false",
		(unsigned long long)this->frames_encoded,
		avg_us,
		(unsigned long long)wall_ms());

	fclose(fp);
	rename(tmp_path, dst_path);
}

static uint32_t codec_preferred_rate(enum spa_bluetooth_audio_codec id, uint32_t fallback)
{
	switch (id) {
	case SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_192K: return 192000;
	case SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_96K:
	case SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3_96K:  return 96000;
	case SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_44K:  return 44100;
	case SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5:
	case SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3:      return 48000;
	default:                                     return fallback;
	}
}

/* ==================== LHDC V5 Capabilities ==================== */

static int v5_fill_caps(const struct media_codec *codec, uint32_t flags,
		const struct spa_dict *settings, uint8_t caps[A2DP_MAX_CAPS_SIZE])
{
	uint32_t caps_mask = lhdc_get_ops()->capabilities;
	uint8_t bit_fmt = LHDCV5_BIT_FMT_16 | LHDCV5_BIT_FMT_24;
	uint8_t feats = 0x00;

	if (caps_mask & LHDC_CAP_V5_S32)
		bit_fmt |= LHDCV5_BIT_FMT_32;
	if (caps_mask & LHDC_CAP_V5_AR)
		feats |= LHDCV5_FEAT_AR;
	if (caps_mask & LHDC_CAP_V5_JAS)
		feats |= LHDCV5_FEAT_JAS;
	if (caps_mask & LHDC_CAP_V5_META)
		feats |= LHDCV5_FEAT_META;
	if (caps_mask & LHDC_CAP_V5_LOSSLESS)
		feats |= LHDCV5_FEAT_LOSSLESS;

	a2dp_lhdcv5_t a2dp_lhdcv5 = {
		.info.vendor_id = LHDC_VENDOR_ID,
		.info.codec_id = LHDCV5_CODEC_ID,
		.v5 = {
			.frequency = LHDCV5_FREQ_44100 | LHDCV5_FREQ_48000 |
				LHDCV5_FREQ_96000 | LHDCV5_FREQ_192000,
			.bit_depth_and_bitrate = bit_fmt |
				LHDCV5_MAX_BR_1000 | LHDCV5_MIN_BR_64,
			.version_and_frame_len = LHDCV5_VER_1 | LHDCV5_FRAME_LEN_5MS,
			.features = feats,
			.new_features = 0x00,
		},
	};
	memcpy(caps, &a2dp_lhdcv5, sizeof(a2dp_lhdcv5));
	return sizeof(a2dp_lhdcv5);
}

static const struct media_codec_config v5_frequencies[] = {
	{ LHDCV5_FREQ_44100,  44100,  0 },
	{ LHDCV5_FREQ_48000,  48000,  3 },
	{ LHDCV5_FREQ_96000,  96000,  2 },
	{ LHDCV5_FREQ_192000, 192000, 1 },
};

static int v5_select_config(const struct media_codec *codec, uint32_t flags,
		const void *caps, size_t caps_size,
		const struct media_codec_audio_info *info,
		const struct spa_dict *settings, uint8_t config[A2DP_MAX_CAPS_SIZE],
		void **config_data)
{
	a2dp_lhdcv5_t conf;
	int i;

	if (caps_size < sizeof(conf))
		return -EINVAL;

	memcpy(&conf, caps, sizeof(conf));
	if (codec->vendor.vendor_id != conf.info.vendor_id ||
	    codec->vendor.codec_id != conf.info.codec_id)
		return -ENOTSUP;

	uint32_t target_rate = codec_preferred_rate(codec->id,
			info ? info->rate : A2DP_CODEC_DEFAULT_RATE);

	/* For rate-pinned shared profiles, require exact remote support */
	if (codec->id == SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_96K &&
	    !(conf.v5.frequency & LHDCV5_FREQ_96000))
		return -ENOTSUP;
	if (codec->id == SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_192K &&
	    !(conf.v5.frequency & LHDCV5_FREQ_192000))
		return -ENOTSUP;
	if (codec->id == SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_44K &&
	    !(conf.v5.frequency & LHDCV5_FREQ_44100))
		return -ENOTSUP;

	if ((i = media_codec_select_config(v5_frequencies,
			SPA_N_ELEMENTS(v5_frequencies),
			conf.v5.frequency,
			target_rate)) < 0)
		return -ENOTSUP;
	conf.v5.frequency = v5_frequencies[i].config;

	uint32_t caps_mask = lhdc_get_ops()->capabilities;
	uint8_t bits = conf.v5.bit_depth_and_bitrate & 0x07;
	uint8_t sel_bit = 0;
	if (bits & LHDCV5_BIT_FMT_24)
		sel_bit = LHDCV5_BIT_FMT_24;
	else if (bits & LHDCV5_BIT_FMT_16)
		sel_bit = LHDCV5_BIT_FMT_16;
	else if ((bits & LHDCV5_BIT_FMT_32) && (caps_mask & LHDC_CAP_V5_S32))
		sel_bit = LHDCV5_BIT_FMT_32;
	else
		return -ENOTSUP;

	conf.v5.bit_depth_and_bitrate = sel_bit |
		(conf.v5.bit_depth_and_bitrate & (LHDCV5_MAX_BR_MASK | LHDCV5_MIN_BR_MASK));

	if ((conf.v5.version_and_frame_len & 0x0f) == 0)
		return -ENOTSUP;
	conf.v5.version_and_frame_len = LHDCV5_VER_1 | LHDCV5_FRAME_LEN_5MS;

	uint8_t allowed_feats = 0x00;
	if (caps_mask & LHDC_CAP_V5_AR)
		allowed_feats |= LHDCV5_FEAT_AR;
	if (caps_mask & LHDC_CAP_V5_JAS)
		allowed_feats |= LHDCV5_FEAT_JAS;
	if (caps_mask & LHDC_CAP_V5_META)
		allowed_feats |= LHDCV5_FEAT_META;
	if ((caps_mask & LHDC_CAP_V5_LOSSLESS) && conf.v5.frequency == LHDCV5_FREQ_48000)
		allowed_feats |= LHDCV5_FEAT_LOSSLESS;

	conf.v5.features &= allowed_feats;
	conf.v5.new_features = 0x00;

	memcpy(config, &conf, sizeof(conf));
	return sizeof(conf);
}

static int v5_enum_config(const struct media_codec *codec, uint32_t flags,
		const void *caps, size_t caps_size, uint32_t id, uint32_t idx,
		struct spa_pod_builder *b, struct spa_pod **param)
{
	a2dp_lhdcv5_t conf;
	struct spa_pod_frame f[2];
	struct spa_pod_choice *choice;
	uint32_t i = 0;
	uint32_t position[2] = { SPA_AUDIO_CHANNEL_FL, SPA_AUDIO_CHANNEL_FR };

	if (caps_size < sizeof(conf))
		return -EINVAL;
	if (idx > 0)
		return 0;

	memcpy(&conf, caps, sizeof(conf));

	spa_pod_builder_push_object(b, &f[0], SPA_TYPE_OBJECT_Format, id);
	spa_pod_builder_add(b,
			SPA_FORMAT_mediaType,    SPA_POD_Id(SPA_MEDIA_TYPE_audio),
			SPA_FORMAT_mediaSubtype, SPA_POD_Id(SPA_MEDIA_SUBTYPE_raw),
			0);

	/* IMPORTANT: liblhdcv5.so expects packed 3-byte S24LE for 24-bit! */
	spa_pod_builder_prop(b, SPA_FORMAT_AUDIO_format, 0);
	spa_pod_builder_push_choice(b, &f[1], SPA_CHOICE_None, 0);
	choice = (struct spa_pod_choice *)spa_pod_builder_frame(b, &f[1]);
	if (conf.v5.bit_depth_and_bitrate & LHDCV5_BIT_FMT_24) {
		if (i++ == 0)
			spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S24);
		spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S24);
	}
	if (conf.v5.bit_depth_and_bitrate & LHDCV5_BIT_FMT_16) {
		if (i++ == 0)
			spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S16);
		spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S16);
	}
	if (conf.v5.bit_depth_and_bitrate & LHDCV5_BIT_FMT_32) {
		if (i++ == 0)
			spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S32);
		spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S32);
	}
	if (i > 1)
		choice->body.type = SPA_CHOICE_Enum;
	spa_pod_builder_pop(b, &f[1]);
	if (i == 0)
		return -EINVAL;

	spa_pod_builder_prop(b, SPA_FORMAT_AUDIO_rate, 0);
	spa_pod_builder_push_choice(b, &f[1], SPA_CHOICE_None, 0);
	choice = (struct spa_pod_choice *)spa_pod_builder_frame(b, &f[1]);
	i = 0;
	if (conf.v5.frequency & LHDCV5_FREQ_48000) {
		if (i++ == 0) spa_pod_builder_int(b, 48000);
		spa_pod_builder_int(b, 48000);
	}
	if (conf.v5.frequency & LHDCV5_FREQ_96000) {
		if (i++ == 0) spa_pod_builder_int(b, 96000);
		spa_pod_builder_int(b, 96000);
	}
	if (conf.v5.frequency & LHDCV5_FREQ_192000) {
		if (i++ == 0) spa_pod_builder_int(b, 192000);
		spa_pod_builder_int(b, 192000);
	}
	if (conf.v5.frequency & LHDCV5_FREQ_44100) {
		if (i++ == 0) spa_pod_builder_int(b, 44100);
		spa_pod_builder_int(b, 44100);
	}
	if (i > 1)
		choice->body.type = SPA_CHOICE_Enum;
	spa_pod_builder_pop(b, &f[1]);
	if (i == 0)
		return -EINVAL;

	spa_pod_builder_add(b,
			SPA_FORMAT_AUDIO_channels, SPA_POD_Int(2),
			SPA_FORMAT_AUDIO_position, SPA_POD_Array(sizeof(uint32_t), SPA_TYPE_Id, 2, position),
			0);

	*param = spa_pod_builder_pop(b, &f[0]);
	return *param == NULL ? -EIO : 1;
}

/* ==================== LHDC V3/V4 Capabilities ==================== */

static int v3_fill_caps(const struct media_codec *codec, uint32_t flags,
		const struct spa_dict *settings, uint8_t caps[A2DP_MAX_CAPS_SIZE])
{
	if (!(lhdc_get_ops()->capabilities & LHDC_CAP_V3_V4))
		return -ENOTSUP;

	static const a2dp_lhdcv3_t a2dp_lhdcv3 = {
		.info.vendor_id = LHDC_VENDOR_ID,
		.info.codec_id = LHDCV3_CODEC_ID,
		.v3 = {
			.frequency_and_bits = LHDCV3_FREQ_44100 | LHDCV3_FREQ_48000 |
				LHDCV3_FREQ_96000 | LHDCV3_BIT_FMT_16 | LHDCV3_BIT_FMT_24,
			.version_and_bitrate = LHDCV3_VER_1 | LHDCV3_MAX_BR_900,
			.features = 0x00,
		},
	};
	memcpy(caps, &a2dp_lhdcv3, sizeof(a2dp_lhdcv3));
	return sizeof(a2dp_lhdcv3);
}

static const struct media_codec_config v3_frequencies[] = {
	{ LHDCV3_FREQ_44100, 44100, 0 },
	{ LHDCV3_FREQ_48000, 48000, 2 },
	{ LHDCV3_FREQ_96000, 96000, 1 },
};

static int v3_select_config(const struct media_codec *codec, uint32_t flags,
		const void *caps, size_t caps_size,
		const struct media_codec_audio_info *info,
		const struct spa_dict *settings, uint8_t config[A2DP_MAX_CAPS_SIZE],
		void **config_data)
{
	a2dp_lhdcv3_t conf;
	int i;

	if (!(lhdc_get_ops()->capabilities & LHDC_CAP_V3_V4))
		return -ENOTSUP;

	if (caps_size < sizeof(conf))
		return -EINVAL;

	memcpy(&conf, caps, sizeof(conf));
	if (codec->vendor.vendor_id != conf.info.vendor_id ||
	    codec->vendor.codec_id != conf.info.codec_id)
		return -ENOTSUP;

	if (codec->id == SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3_96K &&
	    !(conf.v3.frequency_and_bits & LHDCV3_FREQ_96000))
		return -ENOTSUP;

	uint32_t target_rate = codec_preferred_rate(codec->id,
			info ? info->rate : A2DP_CODEC_DEFAULT_RATE);

	if ((i = media_codec_select_config(v3_frequencies,
			SPA_N_ELEMENTS(v3_frequencies),
			conf.v3.frequency_and_bits & 0x0f,
			target_rate)) < 0)
		return -ENOTSUP;

	uint8_t bits = conf.v3.frequency_and_bits & 0x30;
	uint8_t sel_bit = 0;
	if (bits & LHDCV3_BIT_FMT_24)
		sel_bit = LHDCV3_BIT_FMT_24;
	else if (bits & LHDCV3_BIT_FMT_16)
		sel_bit = LHDCV3_BIT_FMT_16;
	else
		return -ENOTSUP;

	conf.v3.frequency_and_bits = v3_frequencies[i].config | sel_bit;
	conf.v3.version_and_bitrate = LHDCV3_VER_1 | (conf.v3.version_and_bitrate & 0x30);
	conf.v3.features = 0x00;

	memcpy(config, &conf, sizeof(conf));
	return sizeof(conf);
}

static int v3_enum_config(const struct media_codec *codec, uint32_t flags,
		const void *caps, size_t caps_size, uint32_t id, uint32_t idx,
		struct spa_pod_builder *b, struct spa_pod **param)
{
	a2dp_lhdcv3_t conf;
	struct spa_pod_frame f[2];
	struct spa_pod_choice *choice;
	uint32_t i = 0;
	uint32_t position[2] = { SPA_AUDIO_CHANNEL_FL, SPA_AUDIO_CHANNEL_FR };

	if (caps_size < sizeof(conf))
		return -EINVAL;
	if (idx > 0)
		return 0;

	memcpy(&conf, caps, sizeof(conf));

	spa_pod_builder_push_object(b, &f[0], SPA_TYPE_OBJECT_Format, id);
	spa_pod_builder_add(b,
			SPA_FORMAT_mediaType,    SPA_POD_Id(SPA_MEDIA_TYPE_audio),
			SPA_FORMAT_mediaSubtype, SPA_POD_Id(SPA_MEDIA_SUBTYPE_raw),
			0);

	spa_pod_builder_prop(b, SPA_FORMAT_AUDIO_format, 0);
	spa_pod_builder_push_choice(b, &f[1], SPA_CHOICE_None, 0);
	choice = (struct spa_pod_choice *)spa_pod_builder_frame(b, &f[1]);
	if (conf.v3.frequency_and_bits & LHDCV3_BIT_FMT_24) {
		if (i++ == 0)
			spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S24);
		spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S24);
	}
	if (conf.v3.frequency_and_bits & LHDCV3_BIT_FMT_16) {
		if (i++ == 0)
			spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S16);
		spa_pod_builder_id(b, SPA_AUDIO_FORMAT_S16);
	}
	if (i > 1)
		choice->body.type = SPA_CHOICE_Enum;
	spa_pod_builder_pop(b, &f[1]);
	if (i == 0)
		return -EINVAL;

	spa_pod_builder_prop(b, SPA_FORMAT_AUDIO_rate, 0);
	spa_pod_builder_push_choice(b, &f[1], SPA_CHOICE_None, 0);
	choice = (struct spa_pod_choice *)spa_pod_builder_frame(b, &f[1]);
	i = 0;
	if (conf.v3.frequency_and_bits & LHDCV3_FREQ_48000) {
		if (i++ == 0) spa_pod_builder_int(b, 48000);
		spa_pod_builder_int(b, 48000);
	}
	if (conf.v3.frequency_and_bits & LHDCV3_FREQ_96000) {
		if (i++ == 0) spa_pod_builder_int(b, 96000);
		spa_pod_builder_int(b, 96000);
	}
	if (conf.v3.frequency_and_bits & LHDCV3_FREQ_44100) {
		if (i++ == 0) spa_pod_builder_int(b, 44100);
		spa_pod_builder_int(b, 44100);
	}
	if (i > 1)
		choice->body.type = SPA_CHOICE_Enum;
	spa_pod_builder_pop(b, &f[1]);
	if (i == 0)
		return -EINVAL;

	spa_pod_builder_add(b,
			SPA_FORMAT_AUDIO_channels, SPA_POD_Int(2),
			SPA_FORMAT_AUDIO_position, SPA_POD_Array(sizeof(uint32_t), SPA_TYPE_Id, 2, position),
			0);

	*param = spa_pod_builder_pop(b, &f[0]);
	return *param == NULL ? -EIO : 1;
}

/* ==================== Common Props / Encode ==================== */

static int string_to_bitrate_inx(const char *s)
{
	if (!s || spa_streq("auto", s)) return 9;
	if (spa_streq("1000", s) || spa_streq("hq", s)) return 8;
	if (spa_streq("900", s)) return 7;
	if (spa_streq("500", s) || spa_streq("sq", s)) return 6;
	if (spa_streq("400", s) || spa_streq("mq", s)) return 5;
	return 9;
}

static void *codec_init_props(const struct media_codec *codec, uint32_t flags, const struct spa_dict *settings)
{
	struct props *p = calloc(1, sizeof(struct props));
	const char *str = NULL;
	if (!p)
		return NULL;
	if (settings)
		str = spa_dict_lookup(settings, "bluez5.a2dp.lhdc.quality");
	p->bitrate_inx = string_to_bitrate_inx(str);
	return p;
}

static void codec_clear_props(void *props)
{
	free(props);
}

static int codec_enum_props(void *props, const struct spa_dict *settings, uint32_t id, uint32_t idx,
		struct spa_pod_builder *b, struct spa_pod **param)
{
	struct props *p = props;
	struct spa_pod_frame f[2];
	switch (id) {
	case SPA_PARAM_PropInfo:
		if (idx != 0)
			return 0;
		spa_pod_builder_push_object(b, &f[0], SPA_TYPE_OBJECT_PropInfo, id);
		spa_pod_builder_prop(b, SPA_PROP_INFO_id, 0);
		spa_pod_builder_id(b, SPA_PROP_quality);
		spa_pod_builder_prop(b, SPA_PROP_INFO_description, 0);
		spa_pod_builder_string(b, "LHDC quality");
		spa_pod_builder_prop(b, SPA_PROP_INFO_type, 0);
		spa_pod_builder_push_choice(b, &f[1], SPA_CHOICE_Enum, 0);
		spa_pod_builder_int(b, p->bitrate_inx);
		spa_pod_builder_int(b, 9);
		spa_pod_builder_int(b, 8);
		spa_pod_builder_int(b, 7);
		spa_pod_builder_int(b, 6);
		spa_pod_builder_int(b, 5);
		spa_pod_builder_pop(b, &f[1]);
		spa_pod_builder_prop(b, SPA_PROP_INFO_labels, 0);
		spa_pod_builder_push_struct(b, &f[1]);
		spa_pod_builder_int(b, 9); spa_pod_builder_string(b, "auto");
		spa_pod_builder_int(b, 8); spa_pod_builder_string(b, "1000kbps");
		spa_pod_builder_int(b, 7); spa_pod_builder_string(b, "900kbps");
		spa_pod_builder_int(b, 6); spa_pod_builder_string(b, "500kbps");
		spa_pod_builder_int(b, 5); spa_pod_builder_string(b, "400kbps");
		spa_pod_builder_pop(b, &f[1]);
		*param = spa_pod_builder_pop(b, &f[0]);
		return 1;
	case SPA_PARAM_Props:
		if (idx != 0)
			return 0;
		*param = spa_pod_builder_add_object(b,
				SPA_TYPE_OBJECT_Props, id,
				SPA_PROP_quality, SPA_POD_Int(p->bitrate_inx));
		return 1;
	default:
		return -ENOENT;
	}
}

static int codec_set_props(void *props, const struct spa_pod *param)
{
	struct props *p = props;
	const int prev = p->bitrate_inx;
	if (!param) {
		p->bitrate_inx = 9;
	} else {
		spa_pod_parse_object(param,
				SPA_TYPE_OBJECT_Props, NULL,
				SPA_PROP_quality, SPA_POD_OPT_Int(&p->bitrate_inx));
		if (p->bitrate_inx < 0 || p->bitrate_inx > 13)
			p->bitrate_inx = prev;
	}
	return prev != p->bitrate_inx;
}

static void *codec_init(const struct media_codec *codec, uint32_t flags,
		void *config, size_t config_len, const struct spa_audio_info *info,
		void *props, size_t mtu)
{
	struct impl *this;
	struct props *p = props;
	int res = -EIO;

	this = calloc(1, sizeof(*this));
	if (!this)
		return NULL;

	this->is_v5 = (codec->vendor.codec_id == LHDCV5_CODEC_ID);
	this->mtu = (uint32_t)mtu;
	this->rate = info->info.raw.rate;
	this->spa_format = info->info.raw.format;

	switch (this->spa_format) {
	case SPA_AUDIO_FORMAT_S16:
		this->bits_per_sample = 16;
		break;
	case SPA_AUDIO_FORMAT_S24:
		this->bits_per_sample = 24;
		break;
	case SPA_AUDIO_FORMAT_S32:
		if (!this->is_v5) {
			res = -EINVAL;
			goto error;
		}
		this->bits_per_sample = 32;
		break;
	default:
		spa_log_error(log_, "unsupported PCM format %u", this->spa_format);
		res = -EINVAL;
		goto error;
	}

	uint32_t feature_flags = 0;
	if (this->is_v5 && config_len >= sizeof(a2dp_lhdcv5_t)) {
		a2dp_lhdcv5_t *conf = config;
		this->max_bitrate_inx = (uint32_t)lhdc_v5_max_br_bits_to_inx(conf->v5.bit_depth_and_bitrate);
		this->min_bitrate_inx = (uint32_t)lhdc_v5_min_br_bits_to_inx(conf->v5.bit_depth_and_bitrate);
		if (conf->v5.features & LHDCV5_FEAT_AR)
			feature_flags |= LHDC_FLAG_AR;
		if (conf->v5.features & LHDCV5_FEAT_JAS)
			feature_flags |= LHDC_FLAG_JAS;
		if (conf->v5.features & LHDCV5_FEAT_META)
			feature_flags |= LHDC_FLAG_META;
		if (conf->v5.features & LHDCV5_FEAT_LOSSLESS)
			feature_flags |= LHDC_FLAG_LOSSLESS;
	} else {
		this->max_bitrate_inx = 8;
		this->min_bitrate_inx = 0;
	}

	this->bitrate_inx = p ? (uint32_t)p->bitrate_inx : 9;
	this->enable_abr = (this->bitrate_inx == 9);
	if (this->bitrate_inx != 9 && this->bitrate_inx > this->max_bitrate_inx)
		this->bitrate_inx = this->max_bitrate_inx;

	this->ops = lhdc_get_ops();
	this->enc_ctx = this->ops->create(NULL);
	if (!this->enc_ctx) {
		spa_log_error(log_, "failed to initialize LHDC encoder backend (%s)", this->ops->name);
		res = -ECONNREFUSED;
		goto error;
	}

	lhdc_encoder_config_t req = {
		.codec_version = this->is_v5 ? LHDC_CODEC_V5 : LHDC_CODEC_V3,
		.sample_rate = this->rate,
		.pcm_format = (enum lhdc_pcm_format)this->bits_per_sample,
		.bitrate_inx = this->bitrate_inx,
		.max_bitrate_inx = this->max_bitrate_inx,
		.min_bitrate_inx = this->min_bitrate_inx,
		.mtu = (this->mtu > 32) ? (this->mtu - 16) : 656,
		.interval_ms = 20,
		.feature_flags = feature_flags,
	};
	lhdc_encoder_info_t resp;
	if (this->ops->open(this->enc_ctx, &req, &resp) != 0) {
		spa_log_error(log_, "LHDC %s open failed (ver=%u sr=%u bps=%u)",
				this->ops->name, req.codec_version, req.sample_rate,
				(uint32_t)req.pcm_format);
		res = -EIO;
		goto error;
	}

	uint32_t expected_bytes = resp.samples_per_frame * 2 * (this->bits_per_sample / 8);
	if (resp.bytes_per_frame != expected_bytes) {
		spa_log_error(log_, "LHDC block size mismatch: got %u expected %u",
				resp.bytes_per_frame, expected_bytes);
		res = -EINVAL;
		goto error;
	}

	this->samples_per_frame = resp.samples_per_frame;
	this->bytes_per_frame = resp.bytes_per_frame;
	this->profile_name = codec->name;
	this->negotiated_features = feature_flags;
	this->current_bitrate_kbps = resp.bitrate_bps;
	this->frames_encoded = 0;
	this->total_encode_ns = 0;
	this->last_telemetry_ms = mono_ns() / 1000000ULL;
	write_telemetry(this, true);

	spa_log_info(log_, "LHDC %s (%s) initialized: %u Hz, %u-bit, %u samples/frame (%u bytes), bitrate=%u kbps, mtu=%u",
			this->is_v5 ? "V5" : "V3", this->ops->name,
			this->rate, this->bits_per_sample,
			this->samples_per_frame, this->bytes_per_frame,
			resp.bitrate_bps, req.mtu);

	return this;

error:
	if (this->enc_ctx)
		this->ops->destroy(this->enc_ctx);
	free(this);
	errno = -res;
	return NULL;
}

static void codec_deinit(void *data)
{
	struct impl *this = data;
	write_telemetry(this, false);
	if (this->enc_ctx) {
		this->ops->close(this->enc_ctx);
		this->ops->destroy(this->enc_ctx);
	}
	free(this);
}

static int codec_update_props(void *data, void *props)
{
	struct impl *this = data;
	struct props *p = props;
	uint32_t br = 0;
	if (!p)
		return 0;
	this->bitrate_inx = (uint32_t)p->bitrate_inx;
	this->enable_abr = (this->bitrate_inx == 9);
	if (this->ops->set_bitrate(this->enc_ctx, this->bitrate_inx, &br) != 0)
		return -EIO;
	if (br > 0)
		this->current_bitrate_kbps = br;
	write_telemetry(this, true);
	return 0;
}

static int codec_get_block_size(void *data)
{
	struct impl *this = data;
	return (int)this->bytes_per_frame;
}

static int codec_abr_process(void *data, size_t unsent)
{
	struct impl *this = data;
	uint32_t br = 0;
	if (!this->enable_abr)
		return 0;
	int qlen = (int)(unsent / 1024);
	if (this->ops->adjust_bitrate(this->enc_ctx, qlen, &br) != 0)
		return -EIO;
	if (br > 0 && br != this->current_bitrate_kbps) {
		this->current_bitrate_kbps = br;
		write_telemetry(this, true);
	}
	return 0;
}

static int codec_start_encode(void *data,
		void *dst, size_t dst_size, uint16_t seqnum, uint32_t timestamp)
{
	struct impl *this = data;
	size_t hdr_sz = sizeof(struct rtp_header) + sizeof(lhdc_media_hdr_t);
	if (dst_size < hdr_sz)
		return -ENOSPC;

	this->header = (struct rtp_header *)dst;
	this->lhdc_hdr = SPA_PTROFF(dst, sizeof(struct rtp_header), lhdc_media_hdr_t);
	memset(this->header, 0, hdr_sz);

	this->header->v = 2;
	this->header->pt = 96;
	this->header->sequence_number = htons(seqnum);
	this->header->timestamp = htonl(timestamp);
	this->header->ssrc = htonl(1);

	this->frame_count = 0;
	lhdc_media_hdr_set(this->lhdc_hdr, 0, this->seq_no++);

	return (int)hdr_sz;
}

static int codec_encode(void *data,
		const void *src, size_t src_size,
		void *dst, size_t dst_size,
		size_t *dst_out, int *need_flush)
{
	struct impl *this = data;
	uint32_t written = 0, frames = 0, br = 0;
	size_t hdr_sz = sizeof(struct rtp_header) + sizeof(lhdc_media_hdr_t);
	size_t dst_cap = dst_size;

	if (this->mtu > hdr_sz && dst_cap > this->mtu - hdr_sz)
		dst_cap = this->mtu - hdr_sz;

	if (src_size < this->bytes_per_frame)
		return 0;

	uint64_t t0 = mono_ns();
	if (this->ops->encode(this->enc_ctx, src, this->bytes_per_frame,
			dst, (uint32_t)dst_cap, &written, &frames, &br) != 0)
		return -EIO;
	uint64_t dt = mono_ns() - t0;

	this->frames_encoded++;
	this->total_encode_ns += dt;
	if (br > 0)
		this->current_bitrate_kbps = br;

	uint64_t now_ms = mono_ns() / 1000000ULL;
	if (now_ms - this->last_telemetry_ms >= 500ULL) {
		this->last_telemetry_ms = now_ms;
		write_telemetry(this, true);
	}

	*dst_out = written;
	if (frames > 0) {
		this->frame_count += frames;
		this->lhdc_hdr->frame_count_and_flags = (uint8_t)(this->frame_count << 2);
		*need_flush = NEED_FLUSH_ALL;
	} else {
		*need_flush = NEED_FLUSH_NO;
	}

	return (int)this->bytes_per_frame;
}

static void codec_get_delay(void *data, uint32_t *encoder, uint32_t *decoder)
{
	struct impl *this = data;
	if (encoder)
		*encoder = this->samples_per_frame;
	if (decoder)
		*decoder = 0;
}

static void codec_set_log(struct spa_log *global_log)
{
	log_ = global_log;
	spa_log_topic_init(log_, &codec_plugin_log_topic);
}

#define LHDC_V5_COMMON_DEFS \
	.kind = MEDIA_CODEC_A2DP, \
	.codec_id = A2DP_CODEC_VENDOR, \
	.vendor = { .vendor_id = LHDC_VENDOR_ID, .codec_id = LHDCV5_CODEC_ID }, \
	.send_buf_size = LHDC_ABR_SOCK_BUFFER_SIZE, \
	.select_config = v5_select_config, \
	.enum_config = v5_enum_config, \
	.init_props = codec_init_props, \
	.enum_props = codec_enum_props, \
	.set_props = codec_set_props, \
	.clear_props = codec_clear_props, \
	.init = codec_init, \
	.deinit = codec_deinit, \
	.update_props = codec_update_props, \
	.get_block_size = codec_get_block_size, \
	.abr_process = codec_abr_process, \
	.start_encode = codec_start_encode, \
	.encode = codec_encode, \
	.get_delay = codec_get_delay, \
	.set_log = codec_set_log

const struct media_codec a2dp_codec_lhdc_v5 = {
	LHDC_V5_COMMON_DEFS,
	.id = SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5,
	.name = "lhdc_v5",
	.description = "LHDC V5 (48 kHz)",
	.endpoint_name = "a2dp_sink_lhdc_v5",
	.fill_caps = v5_fill_caps,
};

const struct media_codec a2dp_codec_lhdc_v5_96k = {
	LHDC_V5_COMMON_DEFS,
	.id = SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_96K,
	.name = "lhdc_v5_96k",
	.description = "LHDC V5 (96 kHz)",
	.endpoint_name = "a2dp_sink_lhdc_v5",
	.fill_caps = NULL,
};

const struct media_codec a2dp_codec_lhdc_v5_192k = {
	LHDC_V5_COMMON_DEFS,
	.id = SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_192K,
	.name = "lhdc_v5_192k",
	.description = "LHDC V5 (192 kHz)",
	.endpoint_name = "a2dp_sink_lhdc_v5",
	.fill_caps = NULL,
};

const struct media_codec a2dp_codec_lhdc_v5_44k = {
	LHDC_V5_COMMON_DEFS,
	.id = SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_44K,
	.name = "lhdc_v5_44k",
	.description = "LHDC V5 (44.1 kHz)",
	.endpoint_name = "a2dp_sink_lhdc_v5",
	.fill_caps = NULL,
};

#define LHDC_V3_COMMON_DEFS \
	.kind = MEDIA_CODEC_A2DP, \
	.codec_id = A2DP_CODEC_VENDOR, \
	.vendor = { .vendor_id = LHDC_VENDOR_ID, .codec_id = LHDCV3_CODEC_ID }, \
	.send_buf_size = LHDC_ABR_SOCK_BUFFER_SIZE, \
	.select_config = v3_select_config, \
	.enum_config = v3_enum_config, \
	.init_props = codec_init_props, \
	.enum_props = codec_enum_props, \
	.set_props = codec_set_props, \
	.clear_props = codec_clear_props, \
	.init = codec_init, \
	.deinit = codec_deinit, \
	.update_props = codec_update_props, \
	.get_block_size = codec_get_block_size, \
	.abr_process = codec_abr_process, \
	.start_encode = codec_start_encode, \
	.encode = codec_encode, \
	.get_delay = codec_get_delay, \
	.set_log = codec_set_log

const struct media_codec a2dp_codec_lhdc_v3 = {
	LHDC_V3_COMMON_DEFS,
	.id = SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3,
	.name = "lhdc_v3",
	.description = "LHDC V3/V4 (48 kHz)",
	.endpoint_name = "a2dp_sink_lhdc_v3",
	.fill_caps = v3_fill_caps,
};

const struct media_codec a2dp_codec_lhdc_v3_96k = {
	LHDC_V3_COMMON_DEFS,
	.id = SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3_96K,
	.name = "lhdc_v3_96k",
	.description = "LHDC V3/V4 (96 kHz)",
	.endpoint_name = "a2dp_sink_lhdc_v3",
	.fill_caps = NULL,
};

MEDIA_CODEC_EXPORT_DEF(
	"lhdc",
	&a2dp_codec_lhdc_v5,
	&a2dp_codec_lhdc_v5_96k,
	&a2dp_codec_lhdc_v5_192k,
	&a2dp_codec_lhdc_v5_44k,
	&a2dp_codec_lhdc_v3,
	&a2dp_codec_lhdc_v3_96k
);
