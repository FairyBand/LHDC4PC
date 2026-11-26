#!/usr/bin/env python3
"""Extract partitions from Android OTA payload.bin inside ZIP archives and verify SHA-256."""

import argparse
import bz2
import hashlib
import lzma
import os
import struct
import sys
import zipfile
from pathlib import Path

OP_REPLACE = 0
OP_REPLACE_BZ = 1
OP_ZERO = 6
OP_DISCARD = 7
OP_REPLACE_XZ = 8


def read_varint(buf: bytes, idx: int) -> tuple[int, int]:
    res = 0
    shift = 0
    while True:
        b = buf[idx]
        idx += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, idx
        shift += 7


def parse_fields(buf: bytes):
    idx = 0
    n = len(buf)
    while idx < n:
        tag, idx = read_varint(buf, idx)
        fn = tag >> 3
        wt = tag & 7
        if wt == 0:
            val, idx = read_varint(buf, idx)
        elif wt == 1:
            val = buf[idx : idx + 8]
            idx += 8
        elif wt == 2:
            length, idx = read_varint(buf, idx)
            val = buf[idx : idx + length]
            idx += length
        elif wt == 5:
            val = buf[idx : idx + 4]
            idx += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type {wt} at field {fn}")
        yield fn, wt, val


def get_payload_stream_info(zip_path: Path) -> tuple[int, int]:
    """Return (payload_start_offset_in_zip, payload_size) if payload.bin is ZIP_STORED."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        info = zf.getinfo("payload.bin")
        if info.compress_type != zipfile.ZIP_STORED:
            raise RuntimeError(f"{zip_path}: payload.bin is compressed ({info.compress_type}), expected STORED")
        header_offset = info.header_offset
        payload_size = info.file_size
    with open(zip_path, "rb") as f:
        f.seek(header_offset)
        lh = f.read(30)
        sig, _, _, _, _, _, _, _, _, fname_len, extra_len = struct.unpack("<IHHHHHIIIHH", lh)
        if sig != 0x04034B50:
            raise RuntimeError(f"Invalid zip local header sig: {sig:#x}")
        data_offset = header_offset + 30 + fname_len + extra_len
    return data_offset, payload_size


def parse_manifest(f, payload_offset: int):
    f.seek(payload_offset)
    magic = f.read(4)
    if magic != b"CrAU":
        raise RuntimeError(f"Bad payload magic: {magic!r}")
    ver, mlen, mslen = struct.unpack(">QQL", f.read(20))
    if ver != 2:
        raise RuntimeError(f"Unsupported payload version: {ver}")
    manifest_bytes = f.read(mlen)
    blob_offset = payload_offset + 24 + mlen + mslen

    block_size = 4096
    partitions = {}
    for fn, wt, val in parse_fields(manifest_bytes):
        if fn == 3 and wt == 0:
            block_size = val
        elif fn == 13 and wt == 2:
            pname = ""
            psize = 0
            phash = b""
            ops = []
            for pfn, pwt, pv in parse_fields(val):
                if pfn == 1 and pwt == 2:
                    pname = pv.decode("utf-8")
                elif pfn == 7 and pwt == 2:
                    for ifn, iwt, iv in parse_fields(pv):
                        if ifn == 1 and iwt == 0:
                            psize = iv
                        elif ifn == 2 and iwt == 2:
                            phash = iv
                elif pfn == 8 and pwt == 2:
                    op_type = None
                    data_off = 0
                    data_len = 0
                    data_sha = b""
                    extents = []
                    for ofn, owt, ov in parse_fields(pv):
                        if ofn == 1 and owt == 0:
                            op_type = ov
                        elif ofn == 2 and owt == 0:
                            data_off = ov
                        elif ofn == 3 and owt == 0:
                            data_len = ov
                        elif ofn == 6 and owt == 2:
                            sb = 0
                            nb = 0
                            for efn, ewt, ev in parse_fields(ov):
                                if efn == 1 and ewt == 0:
                                    sb = ev
                                elif efn == 2 and ewt == 0:
                                    nb = ev
                            extents.append((sb, nb))
                        elif ofn == 7 and owt == 2:
                            data_sha = ov
                    ops.append((op_type, data_off, data_len, extents, data_sha))
            partitions[pname] = {
                "size": psize,
                "sha256": phash.hex(),
                "operations": ops,
            }
    return block_size, blob_offset, partitions


def extract_partition(f, blob_offset: int, block_size: int, part_name: str, part_info: dict, out_path: Path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(".img.tmp")
    target_size = part_info["size"]
    expected_sha = part_info["sha256"]

    with open(tmp_path, "wb") as out:
        out.truncate(target_size)
        for op_type, data_off, data_len, extents, data_sha in part_info["operations"]:
            total_ext_bytes = sum(nb * block_size for _, nb in extents)
            if op_type in (OP_ZERO, OP_DISCARD):
                zero_chunk = b"\x00" * block_size
                for sb, nb in extents:
                    out.seek(sb * block_size)
                    for _ in range(nb):
                        out.write(zero_chunk)
                continue

            f.seek(blob_offset + data_off)
            raw = f.read(data_len)
            if len(raw) != data_len:
                raise RuntimeError(f"{part_name}: short read at offset {data_off}")
            if data_sha:
                actual_blob_sha = hashlib.sha256(raw).digest()
                if actual_blob_sha != data_sha:
                    raise RuntimeError(f"{part_name}: blob sha256 mismatch at offset {data_off}")

            if op_type == OP_REPLACE:
                dec = raw
            elif op_type == OP_REPLACE_BZ:
                dec = bz2.decompress(raw)
            elif op_type == OP_REPLACE_XZ:
                dec = lzma.decompress(raw)
            else:
                raise RuntimeError(f"{part_name}: unsupported op_type {op_type}")

            if len(dec) < total_ext_bytes:
                dec = dec + b"\x00" * (total_ext_bytes - len(dec))
            elif len(dec) > total_ext_bytes:
                # Some payloads write exact partition tail or aligned blocks; check extents cover data
                if len(dec) > total_ext_bytes:
                    raise RuntimeError(
                        f"{part_name}: decompressed {len(dec)} > extent bytes {total_ext_bytes}"
                    )

            pos = 0
            for sb, nb in extents:
                sz = nb * block_size
                out.seek(sb * block_size)
                out.write(dec[pos : pos + sz])
                pos += sz

        out.truncate(target_size)

    h = hashlib.sha256()
    actual_size = os.path.getsize(tmp_path)
    if actual_size != target_size:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"{part_name}: size mismatch {actual_size} != {target_size}")
    with open(tmp_path, "rb") as chk:
        while True:
            buf = chk.read(4 * 1024 * 1024)
            if not buf:
                break
            h.update(buf)
    actual_sha = h.hexdigest()
    if actual_sha != expected_sha:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(f"{part_name}: sha256 mismatch {actual_sha} != {expected_sha}")

    tmp_path.replace(out_path)
    print(f"OK {part_name:18s} size={actual_size:11d} sha256={actual_sha}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zip_path", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("partitions", nargs="+")
    args = ap.parse_args()

    payload_off, _ = get_payload_stream_info(args.zip_path)
    with open(args.zip_path, "rb") as f:
        block_size, blob_offset, partitions = parse_manifest(f, payload_off)
        for p in args.partitions:
            if p not in partitions:
                raise SystemExit(f"Partition {p} not found in {args.zip_path}")
            extract_partition(f, blob_offset, block_size, p, partitions[p], args.out_dir / f"{p}.img")


if __name__ == "__main__":
    main()
