#!/usr/bin/env python3
"""Pure-Python Android Dynamic Partition (super.img / liblp) extractor."""

import argparse
import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

from sparse_img import is_sparse, unsparse

LP_PARTITION_RESERVED_BYTES = 4096
LP_METADATA_GEOMETRY_MAGIC = 0x616C4467  # "gDla"
LP_METADATA_HEADER_MAGIC = 0x414C5030    # "0PLA"
LP_SECTOR_SIZE = 512

LP_TARGET_TYPE_LINEAR = 0
LP_TARGET_TYPE_ZERO = 1


@dataclass
class LpExtent:
    num_sectors: int
    target_type: int
    target_data: int
    target_source: int


@dataclass
class LpPartition:
    name: str
    attributes: int
    extents: list[LpExtent]


def _find_geometry(f) -> tuple[int, int, int]:
    """Return (metadata_max_size, metadata_slot_count, logical_block_size)."""
    for off in (LP_PARTITION_RESERVED_BYTES, 0):
        f.seek(off)
        buf = f.read(52)
        if len(buf) < 52:
            continue
        magic, struct_size, _chk, max_size, slot_count, logical_blk_sz = struct.unpack("<II32sIII", buf)
        if magic == LP_METADATA_GEOMETRY_MAGIC and struct_size >= 52:
            return max_size, slot_count, logical_blk_sz
    raise ValueError("Not a valid Android super.img (LP_METADATA_GEOMETRY_MAGIC not found)")


def parse_lp_metadata(raw_super_path: str | Path) -> list[LpPartition]:
    """Parse logical partitions and their linear/zero extents from a raw super.img."""
    with open(raw_super_path, "rb") as f:
        meta_max_size, _slot_count, _blk_sz = _find_geometry(f)

        # Primary metadata slot 0 starts at 4096 (geometry) + 4096 (backup geometry) = 8192
        meta_off = LP_PARTITION_RESERVED_BYTES + 4096
        f.seek(meta_off)
        hdr_buf = f.read(256)
        magic, major, minor, header_size = struct.unpack_from("<I2HI", hdr_buf, 0)
        if magic != LP_METADATA_HEADER_MAGIC:
            # Some images place metadata immediately after 4096-byte geometry
            meta_off = LP_PARTITION_RESERVED_BYTES + 4096
            raise ValueError(f"Invalid LP metadata header magic 0x{magic:08x} at {meta_off}")
        if major != 10:
            raise ValueError(f"Unsupported LP metadata major version {major}.{minor}")

        # Table descriptors start at offset 44 in LpMetadataHeader:
        #   partitions, extents, groups, block_devices
        # Each descriptor is (offset: uint32, num_entries: uint32, entry_size: uint32)
        p_off, p_num, p_esz = struct.unpack_from("<3I", hdr_buf, 44)
        e_off, e_num, e_esz = struct.unpack_from("<3I", hdr_buf, 56)

        tables_base = meta_off + header_size
        f.seek(tables_base + e_off)
        extents: list[LpExtent] = []
        for _ in range(e_num):
            eb = f.read(e_esz)
            num_sec, ttype, tdata, tsrc = struct.unpack_from("<QIQI", eb, 0)
            extents.append(LpExtent(num_sec, ttype, tdata, tsrc))

        f.seek(tables_base + p_off)
        partitions: list[LpPartition] = []
        for _ in range(p_num):
            pb = f.read(p_esz)
            raw_name = pb[0:36]
            name = raw_name.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
            attrs, first_ext, num_exts, _grp = struct.unpack_from("<4I", pb, 36)
            part_exts = extents[first_ext : first_ext + num_exts]
            partitions.append(LpPartition(name=name, attributes=attrs, extents=part_exts))

        return partitions


def is_super_image(path: str | Path) -> bool:
    """Return True if path is a raw super.img with LP geometry magic."""
    p = Path(path)
    if not p.is_file() or p.stat().st_size < 16384:
        return False
    try:
        with p.open("rb") as f:
            _find_geometry(f)
        return True
    except ValueError:
        return False


def extract_lp_partitions(
    super_path: str | Path,
    out_dir: str | Path,
    wanted: set[str] | None = None,
) -> list[Path]:
    """Extract logical partitions from super.img (raw or sparse) into out_dir."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    src = Path(super_path)

    tmp_raw = None
    try:
        if is_sparse(src):
            fd, tmp_name = tempfile.mkstemp(prefix="lhdc_super_", suffix=".img")
            os.close(fd)
            tmp_raw = Path(tmp_name)
            print(f"[lp_extract] Unsparsing {src.name}...")
            unsparse(src, tmp_raw)
            raw_path = tmp_raw
        else:
            raw_path = src

        partitions = parse_lp_metadata(raw_path)
        extracted_paths: list[Path] = []
        with raw_path.open("rb") as fin:
            for part in partitions:
                if not part.extents:
                    continue
                if wanted is not None and part.name not in wanted:
                    continue
                dst = out / f"{part.name}.img"
                total_bytes = sum(e.num_sectors for e in part.extents) * LP_SECTOR_SIZE
                if total_bytes == 0:
                    continue
                print(f"[lp_extract] Extracting {part.name} ({total_bytes // (1024 * 1024)} MiB) -> {dst.name}")
                with dst.open("wb") as fout:
                    for ext in part.extents:
                        nbytes = ext.num_sectors * LP_SECTOR_SIZE
                        if ext.target_type == LP_TARGET_TYPE_ZERO:
                            fout.write(b"\x00" * nbytes)
                        elif ext.target_type == LP_TARGET_TYPE_LINEAR:
                            fin.seek(ext.target_data * LP_SECTOR_SIZE)
                            left = nbytes
                            while left > 0:
                                chunk = fin.read(min(left, 4 * 1024 * 1024))
                                if not chunk:
                                    raise EOFError(f"Unexpected EOF reading {part.name}")
                                fout.write(chunk)
                                left -= len(chunk)
                        else:
                            raise ValueError(f"Unsupported extent target_type {ext.target_type}")
                extracted_paths.append(dst)
        return extracted_paths
    finally:
        if tmp_raw is not None and tmp_raw.exists():
            tmp_raw.unlink()


def main():
    parser = argparse.ArgumentParser(description="Extract logical partitions from Android super.img.")
    parser.add_argument("super_img", help="Path to super.img (sparse or raw)")
    parser.add_argument("--out", default=".", help="Output directory")
    parser.add_argument("--partitions", nargs="*", help="Partition names to extract (default: all non-empty)")
    parser.add_argument("--list", action="store_true", help="List partitions and exit")
    args = parser.parse_args()

    if args.list:
        tmp_raw = None
        try:
            src = Path(args.super_img)
            if is_sparse(src):
                fd, tmp_name = tempfile.mkstemp(prefix="lhdc_super_", suffix=".img")
                os.close(fd)
                tmp_raw = Path(tmp_name)
                unsparse(src, tmp_raw)
                raw_path = tmp_raw
            else:
                raw_path = src
            for p in parse_lp_metadata(raw_path):
                sz = sum(e.num_sectors for e in p.extents) * LP_SECTOR_SIZE
                print(f"{p.name:24s} {sz // (1024 * 1024):6d} MiB ({len(p.extents)} extents)")
        finally:
            if tmp_raw is not None and tmp_raw.exists():
                tmp_raw.unlink()
        return

    wanted = set(args.partitions) if args.partitions else None
    extract_lp_partitions(args.super_img, args.out, wanted=wanted)


if __name__ == "__main__":
    main()
