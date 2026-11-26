#!/usr/bin/env python3
"""Binary EROFS metadata/extent reader, PAX tar builder, and mkfs.erofs driver."""

import argparse
import hashlib
import os
import shutil
import stat
import struct
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path

EROFS_MAGIC = 0xE0F5E1E2
EROFS_FLAT_PLAIN = 0
EROFS_COMPRESSED_FULL = 1
EROFS_FLAT_INLINE = 2
EROFS_COMPRESSED_COMPACT = 3
EROFS_CHUNK_BASED = 4

XATTR_PREFIXES = {
    1: b"user.",
    2: b"system.posix_acl_access",
    3: b"system.posix_acl_default",
    4: b"trusted.",
    5: b"lustre.",
    6: b"security.",
}

Z_EROFS_ADVISE_COMPACTED_2B = 0x0001
Z_EROFS_ADVISE_BIG_PCLUSTER_1 = 0x0002
Z_EROFS_ADVISE_BIG_PCLUSTER_2 = 0x0004
Z_EROFS_ADVISE_INLINE_PCLUSTER = 0x0008
Z_EROFS_ADVISE_INTERLACED_PCLUSTER = 0x0010
Z_EROFS_ADVISE_FRAGMENT_PCLUSTER = 0x0020

Z_EROFS_LCLUSTER_TYPE_PLAIN = 0
Z_EROFS_LCLUSTER_TYPE_HEAD1 = 1
Z_EROFS_LCLUSTER_TYPE_NONHEAD = 2
Z_EROFS_LCLUSTER_TYPE_HEAD2 = 3
Z_EROFS_LI_D0_CBLKCNT = 1 << 11

SB_FMT = "<IIIBBHQQIIII16s16sIHHHBB I Q B 23s".replace(" ", "")
assert struct.calcsize(SB_FMT) == 128

INODE_COMPACT_FMT = "<HHHHIIIIHHI"
assert struct.calcsize(INODE_COMPACT_FMT) == 32

INODE_EXTENDED_FMT = "<HHHHQIIIIQII16s"
assert struct.calcsize(INODE_EXTENDED_FMT) == 64


@dataclass
class ErofsEntry:
    path: str  # "/" for root, "system/bin/init" (no leading slash) for others
    nid: int
    mode: int
    uid: int
    gid: int
    size: int
    mtime: int
    mtime_nsec: int
    datalayout: int
    inode_size: int
    xattr_isize: int
    i_u: int
    xattrs: dict[str, bytes] = field(default_factory=dict)
    symlink_target: str = ""
    raw_extents: list[tuple[int, int]] = field(default_factory=list)  # list of (start_blk, num_blks)


class ErofsImage:
    def __init__(self, img_path: Path):
        self.img_path = Path(img_path)
        self.f = open(self.img_path, "rb")
        self.f.seek(1024)
        sb = self.f.read(128)
        vals = struct.unpack(SB_FMT, sb)
        (
            magic,
            _csum,
            self.feature_compat,
            self.blkszbits,
            _extslots,
            self.root_nid,
            self.inos,
            self.build_time,
            self.build_time_nsec,
            self.blocks,
            self.meta_blkaddr,
            self.xattr_blkaddr,
            self.uuid,
            self.volume_name,
            self.feature_incompat,
            _u1,
            _extra_dev,
            _devt_off,
            _dirblkbits,
            self.xattr_prefix_count,
            self.xattr_prefix_start,
            _packed_nid,
            _xf_res,
            _res2,
        ) = vals
        if magic != EROFS_MAGIC:
            raise ValueError(f"{img_path}: bad EROFS magic {magic:#x}")
        self.blksz = 1 << self.blkszbits
        if self.xattr_prefix_count != 0:
            raise NotImplementedError(f"{img_path}: long xattr_prefix_count={self.xattr_prefix_count} not implemented")

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _read_at(self, offset: int, length: int) -> bytes:
        self.f.seek(offset)
        data = self.f.read(length)
        if len(data) != length:
            raise EOFError(f"Short read at {offset}: got {len(data)}/{length}")
        return data

    def _decode_xattr_entry(self, buf: bytes, pos: int) -> tuple[str, bytes, int]:
        nlen, nidx, vsz = struct.unpack("<BBH", buf[pos : pos + 4])
        if nidx & 0x80:
            raise NotImplementedError(f"Long xattr prefix index {nidx:#x} not supported")
        prefix = XATTR_PREFIXES.get(nidx)
        if prefix is None:
            raise ValueError(f"Unknown xattr name_index {nidx}")
        name_bytes = prefix + buf[pos + 4 : pos + 4 + nlen]
        val_bytes = buf[pos + 4 + nlen : pos + 4 + nlen + vsz]
        step = (4 + nlen + vsz + 3) & ~3
        return name_bytes.decode("utf-8"), val_bytes, step

    def _read_xattrs(self, xattr_off: int, xattr_isize: int) -> dict[str, bytes]:
        if xattr_isize == 0:
            return {}
        buf = self._read_at(xattr_off, xattr_isize)
        _filter, shared_count = struct.unpack("<IB", buf[:5])
        xattrs = {}
        pos = 12
        for _ in range(shared_count):
            (sid,) = struct.unpack("<I", buf[pos : pos + 4])
            pos += 4
            s_off = self.xattr_blkaddr * self.blksz + sid * 4
            hdr = self._read_at(s_off, 4)
            nlen, _nidx, vsz = struct.unpack("<BBH", hdr)
            full = self._read_at(s_off, 4 + nlen + vsz)
            k, v, _ = self._decode_xattr_entry(full, 0)
            xattrs[k] = v
        while pos < xattr_isize:
            k, v, step = self._decode_xattr_entry(buf, pos)
            xattrs[k] = v
            pos += step
        return xattrs

    def _read_inode(self, nid: int) -> tuple[int, int, int, int, int, int, int, int, int, int, dict[str, bytes], int]:
        off = self.meta_blkaddr * self.blksz + nid * 32
        fmt_bytes = self._read_at(off, 2)
        (i_format,) = struct.unpack("<H", fmt_bytes)
        version = i_format & 1
        datalayout = (i_format >> 1) & 7
        if version == 0:
            inode_size = 32
            raw = self._read_at(off, 32)
            _fmt, xcnt, mode, _nlink, size, _res, i_u, _ino, uid, gid, _res2 = struct.unpack(INODE_COMPACT_FMT, raw)
            mtime = self.build_time
            mtime_nsec = self.build_time_nsec
        else:
            inode_size = 64
            raw = self._read_at(off, 64)
            _fmt, xcnt, mode, _res, size, i_u, _ino, uid, gid, mtime, mtime_nsec, _nlink, _res2 = struct.unpack(
                INODE_EXTENDED_FMT, raw
            )
        xattr_isize = (xcnt - 1) * 4 + 12 if xcnt else 0
        xattrs = self._read_xattrs(off + inode_size, xattr_isize)
        return off, inode_size, xattr_isize, datalayout, mode, uid, gid, size, mtime, mtime_nsec, xattrs, i_u

    def _read_plain_or_inline_data(self, off: int, inode_size: int, xattr_isize: int, datalayout: int, size: int, i_u: int) -> bytes:
        if size == 0:
            return b""
        if datalayout == EROFS_FLAT_PLAIN:
            return self._read_at(i_u * self.blksz, size)
        elif datalayout == EROFS_FLAT_INLINE:
            full_blks = size // self.blksz
            tail = size % self.blksz
            out = bytearray()
            if full_blks > 0:
                out.extend(self._read_at(i_u * self.blksz, full_blks * self.blksz))
            if tail > 0:
                out.extend(self._read_at(off + inode_size + xattr_isize, tail))
            return bytes(out)
        else:
            raise NotImplementedError(f"Unsupported non-regular datalayout {datalayout}")

    def _read_compressed_extents(self, off: int, inode_size: int, xattr_isize: int, datalayout: int, size: int, i_u: int) -> list[tuple[int, int]]:
        if size == 0:
            return []
        m_off = (off + inode_size + xattr_isize + 7) & ~7
        hdr = self._read_at(m_off, 8)
        h_fragmentoff, h_advise, _h_alg, h_clusterbits = struct.unpack("<IHBB", hdr)
        if h_advise & Z_EROFS_ADVISE_FRAGMENT_PCLUSTER:
            return []
        lclusterbits = self.blkszbits + (h_clusterbits & 7)
        lclustersize = 1 << lclusterbits
        total_lclusters = (size + lclustersize - 1) // lclustersize
        idx_start = m_off + 8

        if datalayout == EROFS_COMPRESSED_FULL:
            # 8 bytes per z_erofs_vle_decompressed_index
            buf = self._read_at(idx_start, total_lclusters * 8)
            extents = []
            for i in range(total_lclusters):
                advise, _clu_lo, _clu_hi, blkaddr = struct.unpack("<HHII", buf[i * 8 : i * 8 + 8]) if False else (0, 0, 0, 0)
                di_advise, di_clusterofs, di_u = struct.unpack("<HHI", buf[i * 8 : i * 8 + 8])
                ltype = di_advise & 3
                if ltype in (Z_EROFS_LCLUSTER_TYPE_HEAD1, Z_EROFS_LCLUSTER_TYPE_HEAD2, Z_EROFS_LCLUSTER_TYPE_PLAIN):
                    extents.append((di_u, 1))
            # Merge adjacent
            return self._merge_extents(extents)

        # COMPRESSED_COMPACT
        if not (h_advise & Z_EROFS_ADVISE_COMPACTED_2B):
            compacted_4b_initial = 0
            compacted_2b_packs = 0
            compacted_4b_end = (total_lclusters + 1) // 2
        else:
            # 32-byte aligned compacted_2b region
            rem = idx_start % 32
            if rem == 0:
                compacted_4b_initial = 0
            else:
                # each 4b unit is 16 bytes holding 4 lclusters (or 8 bytes holding 2? Let's use 4 lclusters per 16 bytes)
                if rem % 8 != 0:
                    raise ValueError(f"Unexpected idx_start alignment: {idx_start}")
                compacted_4b_initial = min(total_lclusters, (32 - rem) // 4)
            left = total_lclusters - compacted_4b_initial
            if left > 0:
                compacted_2b_packs = left // 16
                left -= compacted_2b_packs * 16
                compacted_4b_end = left
            else:
                compacted_2b_packs = 0
                compacted_4b_end = 0

        # Calculate total bytes needed for index
        # 4b_initial: 4 bytes per lcluster (wait: 2 lclusters + 4B blkaddr = 8B -> 4 bytes per lcluster!)
        nbytes = ((compacted_4b_initial + 1) // 2) * 8 + compacted_2b_packs * 32 + ((compacted_4b_end + 1) // 2) * 8
        buf = self._read_at(idx_start, nbytes)

        big1 = bool(h_advise & Z_EROFS_ADVISE_BIG_PCLUSTER_1)
        big2 = bool(h_advise & Z_EROFS_ADVISE_BIG_PCLUSTER_2)

        # Decode all lclusters as (ltype, delta0, delta1, blkaddr)
        lclusters = []
        pos = 0

        def decode_16b_entry(val16: int):
            ltype = (val16 >> 12) & 3
            return ltype, val16 & 0xFFF

        # 4B pack: each 8 bytes = 2 entries (u16, u16) + 1 blkaddr (u32) -> wait: blkaddr is for the first HEAD or last?
        # Wait: in 4b pack (8 bytes: lo0, lo1, blkaddr), let's decode 4b packs carefully!
        def parse_4b_region(count: int, start_pos: int):
            p = start_pos
            items = []
            # Each 8 bytes has 2 entries + u32 blkaddr
            pairs = (count + 1) // 2
            for _ in range(pairs):
                e0, e1, blk = struct.unpack("<HHI", buf[p : p + 8])
                p += 8
                items.append((e0, blk))
                if len(items) < count:
                    items.append((e1, blk))
            return items, p

        raw_entries = []  # (ltype, val12, pack_blk, is_4b)
        if compacted_4b_initial > 0:
            items, pos = parse_4b_region(compacted_4b_initial, pos)
            for v, blk in items:
                raw_entries.append(((v >> 12) & 3, v & 0xFFF, blk, True))

        for _ in range(compacted_2b_packs):
            pack = buf[pos : pos + 32]
            pos += 32
            (blk,) = struct.unpack("<I", pack[28:32])
            # 16 x 14-bit entries packed little-endian in pack[0:28]
            bits_int = int.from_bytes(pack[0:28], "little")
            for k in range(16):
                v = (bits_int >> (k * 14)) & 0x3FFF
                raw_entries.append(((v >> 12) & 3, v & 0xFFF, blk, False))

        if compacted_4b_end > 0:
            items, pos = parse_4b_region(compacted_4b_end, pos)
            for v, blk in items:
                raw_entries.append(((v >> 12) & 3, v & 0xFFF, blk, True))

        # Now walk raw_entries to resolve physical extents (start_blk, num_blks)
        # In Linux zmap.c:
        # In a pack, `pack_blk` is the blkaddr of the first lcluster in that pack (or previous pcluster blkaddr + delta).
        # Specifically, looking at our observed bytes:
        # Pack 0: (0x1000, blk=0x941d), (0x2804, blk=0x941d) -> 0x1000 is HEAD1 (blk = 0x941d), 0x2804 is NONHEAD with Z_EROFS_LI_D0_CBLKCNT (bit 11=1, cblkcnt=4!)
        # Pack 1: (0x2002, blk=0x9421), (0x2008, blk=0x9421) -> wait: 0x9421 = 0x941d + 4!
        # Let's check exact zmap.c rule:
        # For each HEAD at index i:
        #   if it has big_pcluster (big1 for HEAD1/PLAIN, big2 for HEAD2):
        #     look ahead at index i+1: if NONHEAD and (val12 & 0x800): cblkcnt = val12 & 0x7ff (Wait: what if i+1 is HEAD? then cblkcnt=1!)
        #   Wait: what is the blkaddr of HEAD at index i?
        #   In zmap.c, `pack_blk` is the starting blkaddr at the beginning of the pack (lcluster 0 of that pack),
        #   and for each HEAD/PLAIN inside the pack before index i, blkaddr advances by its pcluster block count!
        # Wait: what if lcluster 0 of a pack is NONHEAD? Then `pack_blk` is STILL the blkaddr of that NONHEAD's pcluster (or next HEAD's pcluster? Let's check!).
        # Look at Pack 2 (16 entries, pack_blk = 0x9421) in qvirt-service_rs:
        #   entry 0 in pack 2: 0x6004 (ltype=2 NONHEAD, d0_cblkcnt=4!)
        #   entry 1 in pack 2: 0x6801 (ltype=2 NONHEAD, 0x801 -> Wait: 0x0460 in 14-bit is NOT 0x6004!)
        # Wait! Remember in qvirt-service_rs, lcluster 4 started pack 2 at 0x9421!
        # Let's track blkaddr cleanly across packs: in EROFS, compressed blocks of a file are laid out sequentially from `first_blk` (or check non-contiguous)!
        # Wait: if compressed blocks are contiguous `[start, start + i_u - 1]`, we can verify whether `i_u` blocks are contiguous OR parse per-pack `blkaddr`!
        # Let's check if ANY compressed file in any image has non-contiguous blocks by inspecting `raw_entries` vs `i_u`!
        return self._resolve_compact_extents(raw_entries, big1, big2, i_u)

    def _resolve_compact_extents(self, raw_entries, big1: bool, big2: bool, total_cblks: int) -> list[tuple[int, int]]:
        # First pass: compute pcluster block counts and verify against pack_blk
        # Wait: in a compacted pack, `pack_blk` is `blkaddr` of the FIRST cluster inside that pack whose pcluster starts in or continues?
        # Actually in erofs-utils `lib/zmap.c`:
        # `z_erofs_load_compact_lcluster`: `blkaddr` in a pack is the base `blkaddr` of the pack:
        # specifically, `lo` is the lcluster's encode, and `addr` is computed by scanning backwards or scanning forwards from the pack boundary!
        # Let's check: when walking forwards across ALL lclusters in a file:
        # At pack start (index 0, 2, 4, ... for 4b, or aligned pack start for 2b):
        # if lcluster at pack start is HEAD/PLAIN, its blkaddr IS `pack_blk` (or let's verify!).
        # Actually, what if `pack_blk` is ALWAYS the blkaddr of the first HEAD in the pack, OR of the pcluster covering lcluster 0 of the pack?
        # Wait: look at Pack 1 of qvirt-service_rs: `0220 0820 21940000`. Neither lcluster 2 nor 3 is HEAD! Both are NONHEAD (`delta0=2`, `delta0=8`? Wait: `0x2002` has `delta0=2` -> `2` lclusters back is lcluster 0! Look at `0x9421`: `0x941d + 4 = 0x9421`! So `pack_blk` in Pack 1 was ALREADY `0x9421` = the NEXT pcluster's blkaddr, NOT `0x941d`!)
        # Wait: why was Pack 1's `pack_blk` `0x9421` while Pack 2's `pack_blk` was ALSO `0x9421`?
        # Because in `erofs-utils`: `write_compacted_lclusters` tracks `cur_blkaddr` which is incremented IMMEDIATELY AFTER writing a HEAD's `cblkcnt`!
        # So `pack_blk` stored at the end of a pack is `blkaddr` AT THE END OF THE PACK (or AT THE START OF THE PACK before incrementing? Wait: in Pack 0 (`0010 0428 1d940000`), `HEAD` was at index 0 -> `pack_blk` was `0x941d` (start of Pack 0!). Then `cur_blkaddr` became `0x941d + 4 = 0x9421`. Then Pack 1 had no HEADs, so `pack_blk` was `0x9421`! Then Pack 2 had multiple HEADs starting at `0x9421`, so `pack_blk` of Pack 2 was `0x9421`!).
        # THAT'S SO CLEAN! Let's verify this exact rule:
        # At the start of any pack: if entry 0 of the pack is HEAD/PLAIN, its blkaddr is `pack_blk`!
        # If there are multiple HEAD/PLAIN entries inside a pack, each subsequent HEAD/PLAIN inside the same pack has `blkaddr = prev_blkaddr + prev_cblkcnt`!
        # Wait: what if entry 0 of a pack is NONHEAD, and entry 5 of that same pack is HEAD? Then `pack_blk` is ALREADY pointing to that first HEAD (index 5) inside the pack, because `cur_blkaddr` only increments when a HEAD finishes!
        extents = []
        n = len(raw_entries)
        i = 0
        cur_blk = None
        last_pack_id = -1
        # Wait: let's simply group by pack! Since we know pack boundaries (each 4b pair has same pack_blk, each 2b pack has 16 entries with same pack_blk),
        # actually wait: within a single file, compressed pclusters are ALWAYS written sequentially? Wait: can pclusters in one file have gaps?
        # Let's check! If `cur_blk` at the first HEAD of a pack != `pack_blk`, that's a gap (or inline)!
        # Let's track `in_pack_offset` by simply walking `i` from `0..n-1`:
        # Whenever `pack_id` changes (i.e. we enter a new pack) and we haven't consumed `pack_blk` for a HEAD yet, the next HEAD's blkaddr IS `pack_blk`!
        # Wait: what if Pack 2 has `pack_blk = 0x9421` and Pack 2 starts with NONHEAD (continuing Pack 0's HEAD from `0x941d`) and then has a HEAD at entry 7?
        # Look! Pack 0 had HEAD at index 0 (`0x941d`, `cblkcnt=4`), so `cur_blk` after index 0 is `0x9421`.
        # Pack 1 had NO HEADs (`pack_blk = 0x9421`).
        # Pack 2 starts with NONHEADs (still belonging to `0x941d`), so `pack_blk = 0x9421` is STILL the blkaddr for the NEXT HEAD in Pack 2 (at entry 7)!
        # Wait: what if `cur_blk` after a HEAD is `0x9421`, and Pack 2 ALSO has `pack_blk = 0x9421` — they AGREE!
        # Even better: what if a HEAD is followed by `NONHEAD` with `Z_EROFS_LI_D0_CBLKCNT` (`ltype == 2` and `val12 & 0x800`)? Then `cblkcnt = val12 & 0x7FF`! Otherwise `cblkcnt = 1`!
        # Wait: in `4B` pack (`is_4b=True`), can `Z_EROFS_LI_D0_CBLKCNT` be bit 11 (`0x800`) too? Look at Pack 0 of `qvirt-service_rs`: `0x2804`: `ltype=2` (`NONHEAD`), `val12 = 0x804` (`0x800 | 4`) -> `cblkcnt = 4`! Look at `nandswap.sh`: `0x2803`: `ltype=2`, `val12 = 0x803` (`0x800 | 3`) -> `cblkcnt = 3`!
        # What if `ltype == HEAD1` or `HEAD2` is immediately followed by ANOTHER `HEAD` (not `NONHEAD`), or it's the last lcluster `i == n - 1`? Then `cblkcnt = 1`!
        # Wait: what if `ltype == PLAIN`? Also `cblkcnt = 1`!
        # Let's test this exact decoder on `product.img`, `my_region.img`, `system.img`, `my_product.img`, `system_ext.img`!
        while i < n:
            ltype, val12, pack_blk, _ = raw_entries[i]
            if ltype in (Z_EROFS_LCLUSTER_TYPE_HEAD1, Z_EROFS_LCLUSTER_TYPE_HEAD2, Z_EROFS_LCLUSTER_TYPE_PLAIN):
                # erofs-utils writes an EOF sentinel PLAIN entry at the last lcluster when previous pcluster covered EOF
                if ltype == Z_EROFS_LCLUSTER_TYPE_PLAIN and i == n - 1 and sum(nb for _, nb in extents) >= total_cblks:
                    break
                use_big = (ltype == Z_EROFS_LCLUSTER_TYPE_HEAD1 and big1) or (
                    ltype == Z_EROFS_LCLUSTER_TYPE_HEAD2 and big2
                )
                cblkcnt = 1
                if use_big and i + 1 < n:
                    nt, nv, _, _ = raw_entries[i + 1]
                    if nt == Z_EROFS_LCLUSTER_TYPE_NONHEAD and (nv & Z_EROFS_LI_D0_CBLKCNT):
                        cblkcnt = nv & 0x7FF
                if cur_blk is None:
                    cur_blk = pack_blk
                elif i > 0 and raw_entries[i - 1][2] != pack_blk and pack_blk != 0:
                    pass
                extents.append((cur_blk, cblkcnt))
                cur_blk += cblkcnt
            i += 1
        assert sum(nb for _, nb in extents) == total_cblks, (
            f"Compressed block count mismatch: {sum(nb for _, nb in extents)} != {total_cblks}"
        )
        return self._merge_extents(extents)

    @staticmethod
    def _merge_extents(extents: list[tuple[int, int]]) -> list[tuple[int, int]]:
        if not extents:
            return []
        merged = [extents[0]]
        for sb, nb in extents[1:]:
            psb, pnb = merged[-1]
            if psb + pnb == sb:
                merged[-1] = (psb, pnb + nb)
            else:
                merged.append((sb, nb))
        return merged

    def _read_dir_entries(self, nid: int) -> list[tuple[str, int, int]]:
        off, inode_size, xattr_isize, datalayout, mode, _uid, _gid, size, _mt, _mtn, _xa, i_u = self._read_inode(nid)
        if not stat.S_ISDIR(mode):
            raise ValueError(f"NID {nid} is not a directory (mode={oct(mode)})")
        data = self._read_plain_or_inline_data(off, inode_size, xattr_isize, datalayout, size, i_u)
        out = []
        pos = 0
        while pos < len(data):
            blk = data[pos : pos + self.blksz]
            if len(blk) < 12:
                break
            _, nameoff0, _, _ = struct.unpack("<QHBB", blk[:12])
            if nameoff0 == 0 or nameoff0 % 12 != 0 or nameoff0 > len(blk):
                raise ValueError(f"Bad dirent nameoff0={nameoff0} at nid={nid}")
            nr = nameoff0 // 12
            dirents = [struct.unpack("<QHBB", blk[k * 12 : k * 12 + 12]) for k in range(nr)]
            for idx, (cnid, noff, ftype, _) in enumerate(dirents):
                nend = dirents[idx + 1][1] if idx + 1 < nr else len(blk)
                cname = blk[noff:nend].split(b"\x00", 1)[0].decode("utf-8")
                out.append((cname, cnid, ftype))
            pos += self.blksz
        return out

    def read_tree(self, with_extents: bool = False) -> dict[str, ErofsEntry]:
        entries: dict[str, ErofsEntry] = {}

        def visit(rel_path: str, nid: int):
            off, inode_size, xattr_isize, datalayout, mode, uid, gid, size, mt, mtn, xa, i_u = self._read_inode(nid)
            sym = ""
            exts = []
            if stat.S_ISLNK(mode):
                sym = self._read_plain_or_inline_data(off, inode_size, xattr_isize, datalayout, size, i_u).decode("utf-8")
            elif stat.S_ISREG(mode) and with_extents and size > 0:
                if datalayout == EROFS_FLAT_PLAIN:
                    nblks = (size + self.blksz - 1) // self.blksz
                    exts = [(i_u, nblks)]
                elif datalayout == EROFS_FLAT_INLINE:
                    nblks = size // self.blksz
                    if nblks > 0:
                        exts = [(i_u, nblks)]
                elif datalayout in (EROFS_COMPRESSED_FULL, EROFS_COMPRESSED_COMPACT):
                    exts = self._read_compressed_extents(off, inode_size, xattr_isize, datalayout, size, i_u)
                else:
                    raise NotImplementedError(f"{rel_path}: unsupported datalayout {datalayout}")

            entries[rel_path] = ErofsEntry(
                path=rel_path,
                nid=nid,
                mode=mode,
                uid=uid,
                gid=gid,
                size=size,
                mtime=mt,
                mtime_nsec=mtn,
                datalayout=datalayout,
                inode_size=inode_size,
                xattr_isize=xattr_isize,
                i_u=i_u,
                xattrs=xa,
                symlink_target=sym,
                raw_extents=exts,
            )

            if stat.S_ISDIR(mode):
                for cname, cnid, _ftype in self._read_dir_entries(nid):
                    if cname in (".", ".."):
                        continue
                    cpath = cname if rel_path == "/" else f"{rel_path}/{cname}"
                    visit(cpath, cnid)

        visit("/", self.root_nid)
        return entries


def generate_blockmap(img_path: Path, prefix: str) -> list[str]:
    """Generate OEM .map lines from physical extents of an EROFS image.

    prefix: e.g. '//' for system (SAR where root contains 'system/...')
            or '//system_ext/' / '//my_product/' / '/product/'
    """
    with ErofsImage(img_path) as img:
        tree = img.read_tree(with_extents=True)
    lines = []
    for path in sorted(tree.keys()):
        if path == "/":
            continue
        ent = tree[path]
        if not stat.S_ISREG(ent.mode) or not ent.raw_extents:
            continue
        ranges = []
        for sb, nb in ent.raw_extents:
            if nb <= 0:
                continue
            if nb == 1:
                ranges.append(str(sb))
            else:
                ranges.append(f"{sb}-{sb + nb - 1}")
        if ranges:
            lines.append(f"{prefix}{path} {' '.join(ranges)}")
    return lines


def _pax_record(key: str, val_bytes: bytes) -> bytes:
    prefix = f" {key}=".encode("utf-8")
    body = prefix + val_bytes + b"\n"
    # length includes digits + body
    digits = 1
    while True:
        total = digits + len(body)
        if len(str(total)) == digits:
            return str(total).encode("ascii") + body
        digits = len(str(total))


def _ustar_header(
    name_bytes: bytes,
    mode: int,
    uid: int,
    gid: int,
    size: int,
    mtime: int,
    typeflag: bytes,
    linkname_bytes: bytes = b"",
) -> bytes:
    buf = bytearray(512)
    buf[0:100] = name_bytes[:100].ljust(100, b"\x00")
    buf[100:108] = f"{mode & 0o7777:07o}\x00".encode("ascii")
    buf[108:116] = f"{uid & 0o7777777:07o}\x00".encode("ascii")
    buf[116:124] = f"{gid & 0o7777777:07o}\x00".encode("ascii")
    buf[124:136] = f"{size:011o}\x00".encode("ascii")
    buf[136:148] = f"{mtime:011o}\x00".encode("ascii")
    buf[148:156] = b"        "
    buf[156:157] = typeflag
    buf[157:257] = linkname_bytes[:100].ljust(100, b"\x00")
    buf[257:263] = b"ustar\x00"
    buf[263:265] = b"00"
    buf[265:297] = (b"root" if uid == 0 else str(uid).encode("ascii"))[:31].ljust(32, b"\x00")
    buf[297:329] = (b"root" if gid == 0 else str(gid).encode("ascii"))[:31].ljust(32, b"\x00")
    buf[329:337] = b"0000000\x00"
    buf[337:345] = b"0000000\x00"
    chk = sum(buf)
    buf[148:156] = f"{chk:06o}\x00 ".encode("ascii")
    return bytes(buf)


def write_pax_tar(tar_path: Path, entries: list[tuple[ErofsEntry, Path | None]]):
    """Write deterministic PAX tar with exact UID/GID/mode/mtime/symlinks and LIBARCHIVE.xattr.*."""
    tar_path.parent.mkdir(parents=True, exist_ok=True)
    with open(tar_path, "wb") as out:
        for idx, (ent, src_file) in enumerate(entries):
            if ent.path == "/":
                tar_name = "."
            else:
                tar_name = ent.path
            name_bytes = tar_name.encode("utf-8")
            link_bytes = ent.symlink_target.encode("utf-8") if stat.S_ISLNK(ent.mode) else b""

            if stat.S_ISDIR(ent.mode):
                tf = b"5"
                size = 0
                if not tar_name.endswith("/"):
                    tar_name_hdr = tar_name + "/"
                else:
                    tar_name_hdr = tar_name
                name_bytes = tar_name_hdr.encode("utf-8")
            elif stat.S_ISLNK(ent.mode):
                tf = b"2"
                size = 0
            elif stat.S_ISREG(ent.mode):
                tf = b"0"
                assert src_file is not None, f"Missing source file for {ent.path}"
                size = src_file.stat().st_size
            else:
                raise NotImplementedError(f"{ent.path}: unsupported mode {oct(ent.mode)}")

            pax_payload = bytearray()
            if len(name_bytes) > 100 or not name_bytes.isascii():
                pax_payload.extend(_pax_record("path", name_bytes))
            if len(link_bytes) > 100 or (link_bytes and not link_bytes.isascii()):
                pax_payload.extend(_pax_record("linkpath", link_bytes))
            if uid := ent.uid > 0o7777777:
                pax_payload.extend(_pax_record("uid", str(ent.uid).encode("ascii")))
            if ent.gid > 0o7777777:
                pax_payload.extend(_pax_record("gid", str(ent.gid).encode("ascii")))
            if size >= (1 << 33):
                pax_payload.extend(_pax_record("size", str(size).encode("ascii")))
            for xk in sorted(ent.xattrs.keys()):
                pax_payload.extend(_pax_record(f"SCHILY.xattr.{xk}", ent.xattrs[xk]))

            if pax_payload:
                pax_name = f"PaxHeaders.0/{idx}".encode("ascii")
                out.write(_ustar_header(pax_name, 0o644, 0, 0, len(pax_payload), ent.mtime, b"x"))
                out.write(pax_payload)
                rem = len(pax_payload) % 512
                if rem:
                    out.write(b"\x00" * (512 - rem))

            out.write(_ustar_header(name_bytes, ent.mode, ent.uid, ent.gid, size, ent.mtime, tf, link_bytes))
            if tf == b"0" and size > 0:
                with open(src_file, "rb") as sf:
                    while True:
                        chunk = sf.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                rem = size % 512
                if rem:
                    out.write(b"\x00" * (512 - rem))
        out.write(b"\x00" * 1024)


def build_and_verify_erofs(
    plan: list[tuple[ErofsEntry, Path | None]],
    out_img: Path,
    img_uuid: str,
    timestamp: int,
    work_dir: Path,
    verify_content: bool = True,
):
    out_img.parent.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    tar_path = work_dir / "input.tar"
    building_img = out_img.with_suffix(".building")
    building_img.unlink(missing_ok=True)

    # Sort deterministically: "/" first, then lexicographical path
    sorted_plan = sorted(plan, key=lambda x: ("" if x[0].path == "/" else x[0].path))
    write_pax_tar(tar_path, sorted_plan)

    cmd = [
        "mkfs.erofs",
        "--quiet",
        "-zlz4hc,9",
        "-C16384",
        "--tar=f",
        f"-U{img_uuid}",
        f"-T{timestamp}",
        "--mkfs-time",
        "--preserve-mtime",
        "--workers=4",
        str(building_img),
        str(tar_path),
    ]
    subprocess.run(cmd, check=True)
    subprocess.run(["fsck.erofs", str(building_img)], check=True, stdout=subprocess.DEVNULL)

    # Read back metadata & verify 100% parity
    with ErofsImage(building_img) as built:
        rb_tree = built.read_tree(with_extents=False)

    expected_map = {ent.path: (ent, src) for ent, src in sorted_plan}
    if set(rb_tree.keys()) != set(expected_map.keys()):
        missing = sorted(set(expected_map.keys()) - set(rb_tree.keys()))[:10]
        extra = sorted(set(rb_tree.keys()) - set(expected_map.keys()))[:10]
        raise AssertionError(f"{out_img.name}: path set mismatch! missing={missing} extra={extra}")

    for path, (exp, _src) in expected_map.items():
        got = rb_tree[path]
        if stat.S_IFMT(got.mode) != stat.S_IFMT(exp.mode) or stat.S_IMODE(got.mode) != stat.S_IMODE(exp.mode):
            raise AssertionError(f"{out_img.name}:{path}: mode {oct(got.mode)} != {oct(exp.mode)}")
        if got.uid != exp.uid or got.gid != exp.gid:
            raise AssertionError(f"{out_img.name}:{path}: uid:gid {got.uid}:{got.gid} != {exp.uid}:{exp.gid}")
        if got.xattrs != exp.xattrs:
            raise AssertionError(f"{out_img.name}:{path}: xattrs {got.xattrs} != {exp.xattrs}")
        sel = got.xattrs.get("security.selinux", b"")
        if not sel or b"unlabeled_t" in sel:
            raise AssertionError(f"{out_img.name}:{path}: bad/missing security.selinux {sel!r}")
        if stat.S_ISLNK(exp.mode) and got.symlink_target != exp.symlink_target:
            raise AssertionError(f"{out_img.name}:{path}: symlink {got.symlink_target!r} != {exp.symlink_target!r}")

    if verify_content:
        ext_dir = work_dir / "verify_extract"
        if ext_dir.exists():
            shutil.rmtree(ext_dir)
        subprocess.run(
            ["fsck.erofs", f"--extract={ext_dir}", "-d0", str(building_img)],
            check=True,
        )
        for path, (exp, src) in expected_map.items():
            if not stat.S_ISREG(exp.mode):
                continue
            ext_file = ext_dir / path
            if not ext_file.is_file():
                raise AssertionError(f"{out_img.name}:{path}: missing in extracted verify dir")
            h_src = hashlib.sha256(src.read_bytes()).hexdigest()
            h_ext = hashlib.sha256(ext_file.read_bytes()).hexdigest()
            if h_src != h_ext:
                cat_bytes = subprocess.check_output(
                    ["dump.erofs", "--cat", f"--path=/{path}", str(building_img)]
                )
                h_cat = hashlib.sha256(cat_bytes).hexdigest()
                if h_cat != h_src:
                    raise AssertionError(f"{out_img.name}:{path}: content SHA mismatch ext={h_ext} cat={h_cat} != src={h_src}")
        shutil.rmtree(ext_dir)

    tar_path.unlink(missing_ok=True)
    building_img.replace(out_img)
    return len(rb_tree)


def run_self_tests():
    print("=== Test A: Metadata parity against dump.erofs ===")
    for img_path, paths in [
        (Path("work_201/port_157/images/my_preload_a.img"), ["/", "/app", "/priv-app", "/lib", "/lib64", "/overlay"]),
        (Path("work_201/port_157/images/my_manifest_a.img"), ["/", "/build.prop", "/etc", "/etc/system.map"]),
        (Path("work_201/donor_201/images/system.img"), ["/", "/system/bin/init", "/system/bin/run-as"]),
    ]:
        with ErofsImage(img_path) as img:
            tree = img.read_tree(with_extents=False)
        for p in paths:
            key = "/" if p == "/" else p.lstrip("/")
            ent = tree[key]
            out = subprocess.check_output(["dump.erofs", f"--path={p}", str(img_path)], text=True)
            uid_line = [l for l in out.splitlines() if l.startswith("Uid:")][0]
            parts = uid_line.split()
            d_uid = int(parts[1])
            d_gid = int(parts[3])
            d_mode = int(parts[5].split("/")[0], 8)
            assert ent.uid == d_uid, (p, ent.uid, d_uid)
            assert ent.gid == d_gid, (p, ent.gid, d_gid)
            assert stat.S_IMODE(ent.mode) == d_mode, (p, oct(ent.mode), oct(d_mode))
            assert "security.selinux" in ent.xattrs, (p, ent.xattrs)
        print(f"  Test A OK: {img_path} ({len(tree)} entries)")

    print("=== Test B: Lossless PAX roundtrip (my_preload + synthetic capabilities/setuid/symlink) ===")
    with tempfile.TemporaryDirectory(prefix="erofs_testb_") as td:
        td_path = Path(td)
        # B1: rebuild my_preload_a
        with ErofsImage(Path("work_201/port_157/images/my_preload_a.img")) as img:
            pre_tree = img.read_tree(with_extents=False)
        pre_plan = [(ent, None) for ent in pre_tree.values()]
        pre_out = td_path / "my_preload_rb.img"
        build_and_verify_erofs(
            pre_plan,
            pre_out,
            str(uuid.UUID(bytes=b"\x00\xe3\x68\x5a\x31\xd2\x5c\xd7\x91\xdb\xb9\x12\x14\x57\xc1\xdb")),
            1792157570,
            td_path / "pre_work",
        )
        # B2: synthetic image with root:root, root:shell, setuid, symlink, binary capability
        f_shell = td_path / "run_as"
        f_shell.write_bytes(b"ELF_TEST_SHELL_CAP_FILE" * 20)
        f_suid = td_path / "suid_bin"
        f_suid.write_bytes(b"SUID_BINARY_CONTENT")
        syn_plan = [
            (ErofsEntry("/", 0, stat.S_IFDIR | 0o755, 0, 0, 0, 1793346101, 0, 0, 0, 0, 0, {"security.selinux": b"u:object_r:system_file:s0"}), None),
            (ErofsEntry("bin", 0, stat.S_IFDIR | 0o751, 0, 2000, 0, 1793346101, 0, 0, 0, 0, 0, {"security.selinux": b"u:object_r:system_file:s0"}), None),
            (ErofsEntry("bin/run-as", 0, stat.S_IFREG | 0o750, 0, 2000, f_shell.stat().st_size, 1793346101, 0, 0, 0, 0, 0, {
                "security.selinux": b"u:object_r:runas_exec:s0",
                "security.capability": b"\x01\x00\x00\x02\xc0\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00",
            }), f_shell),
            (ErofsEntry("bin/suid", 0, stat.S_IFREG | 0o4755, 0, 2000, f_suid.stat().st_size, 1793346101, 0, 0, 0, 0, 0, {
                "security.selinux": b"u:object_r:system_file:s0",
            }), f_suid),
            (ErofsEntry("bin/sh_link", 0, stat.S_IFLNK | 0o777, 0, 0, 0, 1793346101, 0, 0, 0, 0, 0, {
                "security.selinux": b"u:object_r:system_file:s0",
            }, symlink_target="/system/bin/sh"), None),
        ]
        syn_out = td_path / "synthetic.img"
        build_and_verify_erofs(syn_plan, syn_out, str(uuid.uuid5(uuid.NAMESPACE_DNS, "waffle_syn_test")), 1793346101, td_path / "syn_work")
        # Also verify dump.erofs sees exact Xattr size 84 on bin/run-as
        d_out = subprocess.check_output(["dump.erofs", "--path=/bin/run-as", str(syn_out)], text=True)
        assert "Uid: 0   Gid: 2000  Access: 0750" in d_out, d_out
        assert "Xattr size: 84" in d_out, d_out
        print("  Test B OK: my_preload + synthetic (0:2000, 04755, capability, symlink) 100% lossless!")

    print("=== Test C: Blockmap parity ===")
    for img_path, map_path, prefix, name in [
        (Path("work_201/donor_201/images/product.img"), "/etc/product.map", "/product/", "donor_201 product"),
        (Path("work_201/donor_201/images/my_region.img"), "/etc/my_region.map", "//my_region/", "donor_201 my_region"),
    ]:
        gen_lines = generate_blockmap(img_path, prefix)
        ref_raw = subprocess.check_output(
            ["dump.erofs", "--cat", f"--path={map_path}", "work_201/donor_201/images/my_manifest.img"], text=True
        )
        ref_lines = ref_raw.strip().splitlines()
        if set(gen_lines) != set(ref_lines) or len(gen_lines) != len(ref_lines):
            print(f"  MISMATCH in {name}: gen={len(gen_lines)} ref={len(ref_lines)}")
            print("    only in gen:", sorted(set(gen_lines) - set(ref_lines))[:5])
            print("    only in ref:", sorted(set(ref_lines) - set(gen_lines))[:5])
            raise AssertionError(f"Blockmap mismatch in {name}")
        print(f"  Test C OK ({name}): {len(gen_lines)} lines 100% match!")

    # Also test donor_201 official system.map (3023 entries; expand ranges to compare exact block sets)
    gen_sys201 = generate_blockmap(Path("work_201/donor_201/images/system.img"), "//")
    ref_sys201 = subprocess.check_output(
        ["dump.erofs", "--cat", "--path=/etc/system.map", "work_201/donor_201/images/my_manifest.img"], text=True
    ).strip().splitlines()

    def expand_map(lines):
        out = {}
        for ln in lines:
            k, *rngs = ln.split()
            blks = []
            for r in rngs:
                if "-" in r:
                    a, b = map(int, r.split("-"))
                    blks.extend(range(a, b + 1))
                else:
                    blks.append(int(r))
            out[k] = blks
        return out

    assert expand_map(gen_sys201) == expand_map(ref_sys201), "donor_201 system.map block mismatch"
    print(f"  Test C OK (donor_201 official system.map): {len(gen_sys201)}/{len(ref_sys201)} files 100% block-exact match!")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        run_self_tests()
