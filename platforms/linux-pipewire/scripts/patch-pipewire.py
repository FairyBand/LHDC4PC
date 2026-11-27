#!/usr/bin/env python3
"""Idempotent, version-agnostic PipeWire (1.0.x - 1.6.x+) patcher for LHDC4PC."""

import argparse
from pathlib import Path

CODECS = [
    ("SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5", "lhdc_v5"),
    ("SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3", "lhdc_v3"),
    ("SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_96K", "lhdc_v5_96k"),
    ("SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_192K", "lhdc_v5_192k"),
    ("SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_44K", "lhdc_v5_44k"),
    ("SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3_96K", "lhdc_v3_96k"),
]


def patch_meson_options(pw_root: Path) -> None:
    p = pw_root / "meson_options.txt"
    txt = p.read_text(encoding="utf-8")
    new_opts = (
        "option('lhdc-root',\n"
        "       description: 'Path to LHDC4PC repository root',\n"
        "       type: 'string',\n"
        "       value: '')\n"
        "option('lhdc-backend',\n"
        "       description: 'LHDC4PC encoder backend (auto, opensource, native, or ipc)',\n"
        "       type: 'combo',\n"
        "       choices: ['auto', 'opensource', 'native', 'ipc'],\n"
        "       value: 'auto')\n"
    )
    if "option('lhdc-root'" in txt:
        if "'auto', 'opensource', 'native', 'ipc'" in txt:
            return
        idx = txt.find("option('lhdc-root'")
        txt = txt[:idx].rstrip() + "\n" + new_opts
        p.write_text(txt, encoding="utf-8")
        return
    txt = txt.rstrip() + "\n\n" + new_opts
    p.write_text(txt, encoding="utf-8")


def patch_audio_h(pw_root: Path) -> None:
    p = pw_root / "spa/include/spa/param/bluetooth/audio.h"
    txt = p.read_text(encoding="utf-8")
    if "SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5" in txt:
        return
    marker = "/* HFP */"
    if marker not in txt:
        marker = "SPA_BLUETOOTH_AUDIO_CODEC_CVSD"
    idx = txt.find(marker)
    if idx < 0:
        raise RuntimeError(f"Could not locate HFP/CVSD marker in {p}")
    ins = "".join(f"\t{enum_name},\n" for enum_name, _ in CODECS) + "\n"
    p.write_text(txt[:idx] + ins + txt[idx:], encoding="utf-8")


def patch_type_info_h(pw_root: Path) -> None:
    p = pw_root / "spa/include/spa/param/bluetooth/type-info.h"
    txt = p.read_text(encoding="utf-8")
    if "SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5" in txt:
        return
    marker = "{ SPA_BLUETOOTH_AUDIO_CODEC_CVSD,"
    idx = txt.find(marker)
    if idx < 0:
        raise RuntimeError(f"Could not locate CVSD entry in {p}")
    ins = "".join(
        f'\t{{ {enum_name}, SPA_TYPE_Int, SPA_TYPE_INFO_BLUETOOTH_AUDIO_CODEC_BASE "{name}", NULL }},\n'
        for enum_name, name in CODECS
    ) + "\n"
    p.write_text(txt[:idx] + ins + txt[idx:], encoding="utf-8")


def patch_codec_loader(pw_root: Path) -> None:
    p = pw_root / "spa/plugins/bluez5/codec-loader.c"
    txt = p.read_text(encoding="utf-8")
    if "SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5" not in txt:
        marker = "SPA_BLUETOOTH_AUDIO_CODEC_LDAC,"
        idx = txt.find(marker)
        if idx < 0:
            raise RuntimeError(f"Could not locate LDAC in codec_order() of {p}")
        ins = (
            "SPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5,\n"
            "\t\tSPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_96K,\n"
            "\t\tSPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_192K,\n"
            "\t\tSPA_BLUETOOTH_AUDIO_CODEC_LHDC_V5_44K,\n"
            "\t\tSPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3,\n"
            "\t\tSPA_BLUETOOTH_AUDIO_CODEC_LHDC_V3_96K,\n"
            "\t\t"
        )
        txt = txt[:idx] + ins + txt[idx:]

    if 'MEDIA_CODEC_FACTORY_LIB("lhdc")' not in txt:
        marker2 = 'MEDIA_CODEC_FACTORY_LIB("ldac"),'
        idx2 = txt.find(marker2)
        if idx2 < 0:
            raise RuntimeError(f'Could not locate MEDIA_CODEC_FACTORY_LIB("ldac") in {p}')
        txt = txt[:idx2] + 'MEDIA_CODEC_FACTORY_LIB("lhdc"),\n\t\t' + txt[idx2:]

    p.write_text(txt, encoding="utf-8")


def patch_meson_build(pw_root: Path) -> None:
    p = pw_root / "spa/plugins/bluez5/meson.build"
    txt = p.read_text(encoding="utf-8")
    block = (
        "lhdc_root = get_option('lhdc-root')\n"
        "lhdc_backend = get_option('lhdc-backend')\n"
        "if lhdc_root != ''\n"
        "  if lhdc_backend == 'ipc'\n"
        "    lhdc_c_args = codec_args + [\n"
        "      '-DLHDC_BACKEND_BIONIC_IPC',\n"
        "      '-I' + lhdc_root / 'core/include',\n"
        "      '-I' + lhdc_root / 'backends/android-bionic-qemu/client',\n"
        "    ]\n"
        "    lhdc_link_args = [ lhdc_root / 'backends/android-bionic-qemu/build/liblhdc_bridge.a' ]\n"
        "    lhdc_deps = [ spa_dep, bluez_dep ]\n"
        "  elif lhdc_backend == 'native'\n"
        "    lhdc_c_args = codec_args + [\n"
        "      '-DLHDC_BACKEND_NATIVE_AOT',\n"
        "      '-I' + lhdc_root / 'core/include',\n"
        "      '-I' + lhdc_root / 'backends/native-aot/include',\n"
        "    ]\n"
        "    lhdc_link_args = [ lhdc_root / 'backends/native-aot/build/liblhdc_native.a' ]\n"
        "    lhdc_deps = [ spa_dep, bluez_dep, mathlib ]\n"
        "  elif lhdc_backend == 'opensource'\n"
        "    lhdc_c_args = codec_args + [\n"
        "      '-DLHDC_BACKEND_OPENSOURCE',\n"
        "      '-I' + lhdc_root / 'core/include',\n"
        "      '-I' + lhdc_root / 'backends/opensource-lhdcv5/include',\n"
        "    ]\n"
        "    lhdc_link_args = [ lhdc_root / 'backends/opensource-lhdcv5/build/liblhdc_opensource.a' ]\n"
        "    lhdc_deps = [ spa_dep, bluez_dep, mathlib ]\n"
        "  else\n"
        "    lhdc_c_args = codec_args + [\n"
        "      '-DLHDC_BACKEND_UNIFIED',\n"
        "      '-I' + lhdc_root / 'core/include',\n"
        "      '-I' + lhdc_root / 'backends/opensource-lhdcv5/include',\n"
        "    ]\n"
        "    lhdc_link_args = [ lhdc_root / 'backends/opensource-lhdcv5/build/liblhdc_unified.a' ]\n"
        "    dl_dep = cc.find_library('dl', required: false)\n"
        "    lhdc_deps = [ spa_dep, bluez_dep, mathlib, dl_dep ]\n"
        "  endif\n"
        "  bluez_codec_lhdc = shared_library('spa-codec-bluez5-lhdc',\n"
        "    [ 'a2dp-codec-lhdc.c', 'media-codecs.c' ],\n"
        "    include_directories : [ configinc ],\n"
        "    c_args : lhdc_c_args,\n"
        "    link_args : lhdc_link_args,\n"
        "    dependencies : lhdc_deps,\n"
        "    install : true,\n"
        "    install_dir : spa_plugindir / 'bluez5')\n"
        "endif\n\n"
    )
    marker = "bluez_codec_hfp_cvsd = shared_library("
    if "bluez_codec_lhdc" in txt:
        if "LHDC_BACKEND_UNIFIED" in txt:
            return
        start = txt.find("lhdc_root = get_option('lhdc-root')")
        end = txt.find(marker)
        if start < 0 or end < 0:
            raise RuntimeError(f"Could not upgrade existing lhdc block in {p}")
        p.write_text(txt[:start] + block + txt[end:], encoding="utf-8")
        return
    idx = txt.find(marker)
    if idx < 0:
        raise RuntimeError(f"Could not locate bluez_codec_hfp_cvsd in {p}")
    p.write_text(txt[:idx] + block + txt[idx:], encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Patch PipeWire source tree for LHDC4PC.")
    parser.add_argument("pipewire_dir", type=Path, help="Path to PipeWire source tree")
    args = parser.parse_args()
    pw_root = args.pipewire_dir.resolve()
    patch_meson_options(pw_root)
    patch_audio_h(pw_root)
    patch_type_info_h(pw_root)
    patch_codec_loader(pw_root)
    patch_meson_build(pw_root)
    print(f"[patch-pipewire] Patched {pw_root} cleanly.")


if __name__ == "__main__":
    main()
