#!/usr/bin/env python3
"""Unified LHDC library & Bionic sysroot extractor.

Supports:
  - Android OTA ZIP archives (payload.bin)
  - Fastboot / flasher super.img (sparse or raw Dynamic Partitions)
  - Standalone partition images: system.img, system_ext.img, vendor.img,
    product.img, odm.img (sparse or raw; EROFS, ext2/3/4, or SquashFS)
  - Pre-extracted filesystem directories
"""

import argparse
import os
import shutil
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

from lp_extract import extract_lp_partitions, is_super_image
from payload_extract import extract_partition, get_payload_stream_info, parse_manifest
from sparse_img import is_sparse, unsparse

CORE_LHDC_LIBS = [
    "liblhdcv5.so",
    "liblhdcv5BT_enc.so",
    "liblhdc.so",
    "liblhdcBT_enc.so",
]

BIONIC_LIBS = [
    "libc.so",
    "libm.so",
    "libdl.so",
    "ld-android.so",
]

EXTRA_SYS_LIBS = [
    "liblog.so",
    "libstdc++.so",
    "libcutils.so",
    "libc++.so",
    "libbase.so",
]

DEFAULT_SUPER_PARTITIONS = {
    "system", "system_a",
    "system_ext", "system_ext_a",
    "vendor", "vendor_a",
    "product", "product_a",
    "odm", "odm_a",
}


def detect_fs_type(img_path: Path) -> str:
    size = img_path.stat().st_size
    with img_path.open("rb") as f:
        if size >= 4:
            f.seek(0)
            if f.read(4) == b"hsqs":
                return "squashfs"
        if size >= 1028:
            f.seek(1024)
            if struct.unpack("<I", f.read(4))[0] == 0xE0F5E1E2:
                return "erofs"
        if size >= 1082:
            f.seek(1080)
            if struct.unpack("<H", f.read(2))[0] == 0xEF53:
                return "ext4"
    return "unknown"


def find_file_in_tree(root: Path, filename: str) -> Path | None:
    """Prefer 64-bit (lib64 / bin) matches when scanning an extracted tree."""
    matches: list[Path] = []
    for p in root.rglob(filename):
        if p.is_file() and not p.is_symlink():
            matches.append(p)
    if not matches:
        return None
    matches.sort(key=lambda p: (0 if "lib64" in p.parts or "bin" in p.parts else 1, len(p.parts)))
    return matches[0]


def collect_from_tree(tree_dir: Path, libs_dir: Path, sysroot: Path) -> None:
    libs_dir.mkdir(parents=True, exist_ok=True)
    (sysroot / "apex/com.android.runtime/bin").mkdir(parents=True, exist_ok=True)
    (sysroot / "apex/com.android.runtime/lib64/bionic").mkdir(parents=True, exist_ok=True)
    (sysroot / "system/bin").mkdir(parents=True, exist_ok=True)
    (sysroot / "system/lib64").mkdir(parents=True, exist_ok=True)

    for lib in CORE_LHDC_LIBS:
        dst_libs = libs_dir / lib
        dst_sys = sysroot / "system/lib64" / lib
        if not dst_libs.exists():
            src = find_file_in_tree(tree_dir, lib)
            if src:
                shutil.copy2(src, dst_libs)
                shutil.copy2(src, dst_sys)
                print(f"  [+] Found {lib} ({src})")

    linker_dst = sysroot / "apex/com.android.runtime/bin/linker64"
    if not linker_dst.exists():
        src = find_file_in_tree(tree_dir, "linker64")
        if src:
            shutil.copy2(src, linker_dst)
            linker_dst.chmod(0o755)
            print(f"  [+] Found linker64 ({src})")

    for lib in BIONIC_LIBS:
        dst = sysroot / "apex/com.android.runtime/lib64/bionic" / lib
        if not dst.exists():
            src = find_file_in_tree(tree_dir, lib)
            if src:
                shutil.copy2(src, dst)
                print(f"  [+] Found {lib} ({src})")

    for lib in EXTRA_SYS_LIBS:
        dst = sysroot / "system/lib64" / lib
        if not dst.exists():
            src = find_file_in_tree(tree_dir, lib)
            if src:
                shutil.copy2(src, dst)


def unpack_partition_image(img_path: Path, work_dir: Path) -> Path | None:
    raw_img = img_path
    if is_sparse(img_path):
        raw_img = work_dir / f"{img_path.stem}_raw.img"
        print(f"[extract] Unsparsing {img_path.name}...")
        unsparse(img_path, raw_img)

    if is_super_image(raw_img):
        sub_dir = work_dir / f"{img_path.stem}_lp"
        parts = extract_lp_partitions(raw_img, sub_dir, wanted=DEFAULT_SUPER_PARTITIONS)
        out_root = work_dir / f"{img_path.stem}_fs"
        out_root.mkdir(parents=True, exist_ok=True)
        for p in parts:
            sub_fs = unpack_partition_image(p, work_dir / p.stem)
            if sub_fs:
                # Scan sub_fs directly via caller or merge
                pass
        return sub_dir

    fs = detect_fs_type(raw_img)
    out_fs = work_dir / f"{img_path.stem}_fs"
    out_fs.mkdir(parents=True, exist_ok=True)

    if fs == "erofs":
        extract_erofs_bin = shutil.which("extract.erofs")
        sevenz_bin = shutil.which("7z")
        if extract_erofs_bin:
            print(f"[extract] Unpacking EROFS {raw_img.name} via extract.erofs...")
            subprocess.run([extract_erofs_bin, "-i", str(raw_img), "-o", str(out_fs), "-x"],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return out_fs
        if sevenz_bin:
            print(f"[extract] Unpacking EROFS {raw_img.name} via 7z...")
            subprocess.run([sevenz_bin, "x", "-y", f"-o{out_fs}", str(raw_img)],
                           check=True, stdout=subprocess.DEVNULL)
            return out_fs
        raise RuntimeError(f"EROFS image {raw_img} requires 'extract.erofs' (erofs-utils) or '7z'")
    if fs == "ext4":
        debugfs_bin = shutil.which("debugfs")
        sevenz_bin = shutil.which("7z")
        if debugfs_bin:
            print(f"[extract] Unpacking ext4 {raw_img.name} via debugfs...")
            subprocess.run([debugfs_bin, "-R", f"rdump / {out_fs}", str(raw_img)],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return out_fs
        if sevenz_bin:
            print(f"[extract] Unpacking ext4 {raw_img.name} via 7z...")
            subprocess.run([sevenz_bin, "x", "-y", f"-o{out_fs}", str(raw_img)],
                           check=True, stdout=subprocess.DEVNULL)
            return out_fs
        raise RuntimeError(f"ext4 image {raw_img} requires 'debugfs' (e2fsprogs) or '7z' installed")
    if fs == "squashfs":
        unsquash = shutil.which("unsquashfs")
        sevenz_bin = shutil.which("7z")
        if unsquash:
            print(f"[extract] Unpacking SquashFS {raw_img.name}...")
            subprocess.run([unsquash, "-f", "-d", str(out_fs), str(raw_img)], check=True)
            return out_fs
        if sevenz_bin:
            subprocess.run([sevenz_bin, "x", "-y", f"-o{out_fs}", str(raw_img)], check=True)
            return out_fs
        raise RuntimeError(f"SquashFS image {raw_img} requires 'unsquashfs' or '7z'")

    print(f"  [!] Skipping {raw_img.name}: unrecognized filesystem")
    return None


def process_input(inp: Path, work_dir: Path, libs_dir: Path, sysroot: Path) -> None:
    if inp.is_dir():
        print(f"[extract] Scanning directory: {inp}")
        collect_from_tree(inp, libs_dir, sysroot)
        return

    if not inp.is_file():
        raise FileNotFoundError(f"Input not found: {inp}")

    if zipfile.is_zipfile(inp):
        print(f"[extract] Extracting OTA payload partitions from {inp.name}...")
        img_dir = work_dir / "payload_imgs"
        img_dir.mkdir(parents=True, exist_ok=True)
        payload_off, _ = get_payload_stream_info(inp)
        with open(inp, "rb") as pf:
            block_size, blob_offset, partitions = parse_manifest(pf, payload_off)
            for pname in ("system", "system_ext", "vendor"):
                if pname in partitions:
                    extract_partition(pf, blob_offset, block_size, pname, partitions[pname], img_dir / f"{pname}.img")
        for img in sorted(img_dir.glob("*.img")):
            fs_dir = unpack_partition_image(img, work_dir / img.stem)
            if fs_dir:
                collect_from_tree(fs_dir, libs_dir, sysroot)
        return

    # Sparse super.img / raw super.img / partition .img
    raw_or_src = inp
    if is_sparse(inp):
        raw_or_src = work_dir / f"{inp.stem}_unsparsed.img"
        print(f"[extract] Unsparsing {inp.name}...")
        unsparse(inp, raw_or_src)

    if is_super_image(raw_or_src):
        lp_dir = work_dir / "lp_imgs"
        parts = extract_lp_partitions(raw_or_src, lp_dir, wanted=DEFAULT_SUPER_PARTITIONS)
        for p in parts:
            fs_dir = unpack_partition_image(p, work_dir / p.stem)
            if fs_dir:
                collect_from_tree(fs_dir, libs_dir, sysroot)
        return

    fs_dir = unpack_partition_image(raw_or_src, work_dir / inp.stem)
    if fs_dir:
        collect_from_tree(fs_dir, libs_dir, sysroot)


def finalize_sysroot_symlinks(sysroot: Path) -> None:
    linker_link = sysroot / "system/bin/linker64"
    if (sysroot / "apex/com.android.runtime/bin/linker64").exists():
        if linker_link.is_symlink() or linker_link.exists():
            linker_link.unlink()
        os.symlink("../../apex/com.android.runtime/bin/linker64", linker_link)

    for lib in BIONIC_LIBS:
        bionic_file = sysroot / "apex/com.android.runtime/lib64/bionic" / lib
        sys_link = sysroot / "system/lib64" / lib
        if bionic_file.exists():
            if sys_link.is_symlink() or sys_link.exists():
                sys_link.unlink()
            os.symlink(f"../../apex/com.android.runtime/lib64/bionic/{lib}", sys_link)


def main():
    parser = argparse.ArgumentParser(
        description="Extract LHDC codecs & optional Bionic sysroot from OTA ZIP, super.img, partition .img, or directory."
    )
    parser.add_argument("inputs", nargs="+", help="OTA ZIP, super.img, system/vendor/system_ext .img, or directory")
    parser.add_argument("--out", default=None, help="Output directory (default: <repo>/extracted)")
    parser.add_argument("--keep-temp", action="store_true", help="Keep intermediate unpacked partition files")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    out_dir = Path(args.out) if args.out else (repo_root / "extracted")
    libs_dir = out_dir / "libs"
    sysroot = out_dir / "sysroot"

    tmp_ctx = tempfile.TemporaryDirectory(prefix="lhdc_extract_")
    work_dir = Path(tmp_ctx.name)
    try:
        for raw_inp in args.inputs:
            process_input(Path(raw_inp).resolve(), work_dir, libs_dir, sysroot)
        finalize_sysroot_symlinks(sysroot)
    finally:
        if args.keep_temp:
            kept = out_dir / "tmp_work"
            if kept.exists():
                shutil.rmtree(kept)
            shutil.copytree(work_dir, kept)
            print(f"[extract] Kept temporary files in {kept}")
        tmp_ctx.cleanup()

    missing = [lib for lib in CORE_LHDC_LIBS if not (libs_dir / lib).exists()]
    print(f"\n[extract] Core LHDC libraries in {libs_dir}:")
    for lib in CORE_LHDC_LIBS:
        p = libs_dir / lib
        status = f"OK ({p.stat().st_size} bytes)" if p.exists() else "MISSING"
        print(f"  - {lib:20s}: {status}")
    if missing:
        print("\nWARNING: Some LHDC libraries were not found. If they live in vendor.img or system_ext.img, pass those images as extra arguments.")


if __name__ == "__main__":
    main()
