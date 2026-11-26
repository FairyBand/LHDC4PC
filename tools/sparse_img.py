#!/usr/bin/env python3
"""Pure-Python Android Sparse Image reader and unsparser."""

import shutil
import struct
import subprocess
import zlib
from pathlib import Path

SPARSE_HEADER_MAGIC = 0xED26FF3A
SPARSE_HEADER_FMT = "<I4H4I"
SPARSE_HEADER_SIZE = struct.calcsize(SPARSE_HEADER_FMT)  # 28 bytes

CHUNK_HEADER_FMT = "<2H2I"
CHUNK_HEADER_SIZE = struct.calcsize(CHUNK_HEADER_FMT)    # 12 bytes

CHUNK_TYPE_RAW = 0xCAC1
CHUNK_TYPE_FILL = 0xCAC2
CHUNK_TYPE_DONT_CARE = 0xCAC3
CHUNK_TYPE_CRC32 = 0xCAC4


def is_sparse(path: str | Path) -> bool:
    """Return True if the file starts with the Android sparse image magic."""
    p = Path(path)
    if not p.is_file() or p.stat().st_size < SPARSE_HEADER_SIZE:
        return False
    with p.open("rb") as f:
        magic = struct.unpack("<I", f.read(4))[0]
    return magic == SPARSE_HEADER_MAGIC


def unsparse(src_path: str | Path, dst_path: str | Path, use_simg2img: bool = True) -> Path:
    """Convert an Android sparse image to a raw image file."""
    src = Path(src_path)
    dst = Path(dst_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    if use_simg2img:
        simg2img_bin = shutil.which("simg2img")
        if simg2img_bin:
            subprocess.run([simg2img_bin, str(src), str(dst)], check=True)
            return dst

    with src.open("rb") as fin:
        hdr = fin.read(SPARSE_HEADER_SIZE)
        if len(hdr) < SPARSE_HEADER_SIZE:
            raise ValueError(f"{src}: truncated sparse header")
        (
            magic,
            major,
            minor,
            file_hdr_sz,
            chunk_hdr_sz,
            blk_sz,
            total_blks,
            total_chunks,
            image_checksum,
        ) = struct.unpack(SPARSE_HEADER_FMT, hdr)

        if magic != SPARSE_HEADER_MAGIC:
            raise ValueError(f"{src}: invalid sparse magic 0x{magic:08x}")
        if major != 1:
            raise ValueError(f"{src}: unsupported sparse version {major}.{minor}")
        if file_hdr_sz > SPARSE_HEADER_SIZE:
            fin.seek(file_hdr_sz - SPARSE_HEADER_SIZE, 1)

        total_out_bytes = total_blks * blk_sz
        with dst.open("wb") as fout:
            # Pre-size file cleanly (creates sparse file on supporting filesystems)
            if total_out_bytes > 0:
                fout.truncate(total_out_bytes)

            pos = 0
            for _ in range(total_chunks):
                chdr = fin.read(CHUNK_HEADER_SIZE)
                if len(chdr) < CHUNK_HEADER_SIZE:
                    raise ValueError(f"{src}: truncated chunk header")
                ctype, _res, chunk_sz, total_sz = struct.unpack(CHUNK_HEADER_FMT, chdr)
                if chunk_hdr_sz > CHUNK_HEADER_SIZE:
                    fin.seek(chunk_hdr_sz - CHUNK_HEADER_SIZE, 1)

                data_bytes = total_sz - chunk_hdr_sz
                out_bytes = chunk_sz * blk_sz

                if ctype == CHUNK_TYPE_RAW:
                    if data_bytes != out_bytes:
                        raise ValueError(f"{src}: RAW chunk size mismatch {data_bytes} != {out_bytes}")
                    fout.seek(pos)
                    left = data_bytes
                    while left > 0:
                        buf = fin.read(min(left, 4 * 1024 * 1024))
                        if not buf:
                            raise ValueError(f"{src}: unexpected EOF in RAW chunk")
                        fout.write(buf)
                        left -= len(buf)
                elif ctype == CHUNK_TYPE_FILL:
                    if data_bytes != 4:
                        raise ValueError(f"{src}: FILL chunk data_bytes={data_bytes} != 4")
                    fill_word = fin.read(4)
                    if fill_word == b"\x00\x00\x00\x00":
                        # Already zero via truncate()
                        pass
                    else:
                        fout.seek(pos)
                        pattern = fill_word * 1024  # 4 KiB
                        left = out_bytes
                        while left >= len(pattern):
                            fout.write(pattern)
                            left -= len(pattern)
                        if left > 0:
                            fout.write((fill_word * ((left // 4) + 1))[:left])
                elif ctype == CHUNK_TYPE_DONT_CARE:
                    if data_bytes != 0:
                        fin.seek(data_bytes, 1)
                elif ctype == CHUNK_TYPE_CRC32:
                    if data_bytes != 4:
                        raise ValueError(f"{src}: CRC32 chunk data_bytes={data_bytes} != 4")
                    _crc = struct.unpack("<I", fin.read(4))[0]
                else:
                    raise ValueError(f"{src}: unknown sparse chunk type 0x{ctype:04x}")

                pos += out_bytes

    return dst


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Convert Android sparse image to raw image.")
    parser.add_argument("src", help="Input sparse image")
    parser.add_argument("dst", help="Output raw image")
    parser.add_argument("--pure-python", action="store_true", help="Do not invoke system simg2img")
    args = parser.parse_args()
    unsparse(args.src, args.dst, use_simg2img=not args.pure_python)
    print(f"Unsparsed {args.src} -> {args.dst}")
