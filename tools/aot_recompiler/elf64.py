#!/usr/bin/env python3
"""Pure-Python ELF64 little-endian parser for AArch64 shared libraries."""

import struct
from dataclasses import dataclass, field
from pathlib import Path

PT_LOAD = 1
EM_AARCH64 = 183

R_AARCH64_ABS64 = 257
R_AARCH64_GLOB_DAT = 1025
R_AARCH64_JUMP_SLOT = 1026
R_AARCH64_RELATIVE = 1027

STT_FUNC = 2


@dataclass
class ElfReloc:
    offset: int
    rtype: int
    sym_name: str
    sym_value: int
    addend: int


@dataclass
class ElfFunction:
    start: int
    end: int
    name: str = ""


@dataclass
class ElfImage:
    path: Path
    mem: bytearray
    mem_size: int
    text_start: int
    text_end: int
    plt_start: int
    plt_end: int
    exports: dict[str, int] = field(default_factory=dict)
    defined_syms: dict[str, int] = field(default_factory=dict)
    imports: set[str] = field(default_factory=set)
    relocs: list[ElfReloc] = field(default_factory=list)
    plt_map: dict[int, str] = field(default_factory=dict)
    functions: list[ElfFunction] = field(default_factory=list)


def _read_cstr(buf: bytes, off: int) -> str:
    if off < 0 or off >= len(buf):
        return ""
    end = buf.find(b"\x00", off)
    if end < 0:
        end = len(buf)
    return buf[off:end].decode("utf-8", errors="replace")


def _read_uleb128(buf: bytes, pos: int) -> tuple[int, int]:
    res = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        res |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return res, pos
        shift += 7


def _read_sleb128(buf: bytes, pos: int) -> tuple[int, int]:
    res = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        res |= (b & 0x7F) << shift
        shift += 7
        if (b & 0x80) == 0:
            if b & 0x40:
                res -= 1 << shift
            return res, pos


def _read_eh_ptr(buf: bytes, pos: int, enc: int, section_vaddr: int) -> tuple[int, int]:
    if enc == 0xFF:
        return 0, pos
    fmt = enc & 0x0F
    app = enc & 0x70
    base = 0
    if app == 0x10:  # DW_EH_PE_pcrel
        base = section_vaddr + pos
    elif app != 0x00:
        raise ValueError(f"Unsupported DW_EH_PE application 0x{enc:02x}")

    if fmt == 0x00 or fmt == 0x04 or fmt == 0x0C:  # absptr / udata8 / sdata8
        val = struct.unpack_from("<q" if fmt == 0x0C else "<Q", buf, pos)[0]
        pos += 8
    elif fmt == 0x03 or fmt == 0x0B:  # udata4 / sdata4
        val = struct.unpack_from("<i" if fmt == 0x0B else "<I", buf, pos)[0]
        pos += 4
    elif fmt == 0x02 or fmt == 0x0A:  # udata2 / sdata2
        val = struct.unpack_from("<h" if fmt == 0x0A else "<H", buf, pos)[0]
        pos += 2
    elif fmt == 0x01:  # uleb128
        val, pos = _read_uleb128(buf, pos)
    elif fmt == 0x09:  # sleb128
        val, pos = _read_sleb128(buf, pos)
    else:
        raise ValueError(f"Unsupported DW_EH_PE format 0x{enc:02x}")

    return base + val, pos


def _parse_eh_frame(buf: bytes, vaddr: int) -> list[tuple[int, int]]:
    """Return sorted list of (pc_start, pc_end) from .eh_frame FDEs."""
    pos = 0
    n = len(buf)
    cies: dict[int, dict] = {}
    fdes: list[tuple[int, int]] = []

    while pos + 4 <= n:
        entry_start = pos
        length = struct.unpack_from("<I", buf, pos)[0]
        pos += 4
        if length == 0:
            break
        if length == 0xFFFFFFFF:
            length = struct.unpack_from("<Q", buf, pos)[0]
            pos += 8
        entry_end = pos + length
        if entry_end > n:
            break

        cie_id = struct.unpack_from("<I", buf, pos)[0]
        if cie_id == 0:
            # CIE
            version = buf[pos + 4]
            p = pos + 5
            aug_end = buf.find(b"\x00", p, entry_end)
            aug = buf[p:aug_end].decode("ascii", errors="replace")
            p = aug_end + 1
            _code_align, p = _read_uleb128(buf, p)
            _data_align, p = _read_sleb128(buf, p)
            if version == 1:
                p += 1
            else:
                _, p = _read_uleb128(buf, p)

            fde_enc = 0x00
            lsda_enc = 0xFF
            if aug.startswith("z"):
                _aug_len, p = _read_uleb128(buf, p)
                for ch in aug[1:]:
                    if ch == "R":
                        fde_enc = buf[p]
                        p += 1
                    elif ch == "L":
                        lsda_enc = buf[p]
                        p += 1
                    elif ch == "P":
                        p_enc = buf[p]
                        p += 1
                        _, p = _read_eh_ptr(buf, p, p_enc, vaddr)
                    elif ch in ("S", "B"):
                        pass
            cies[entry_start] = {"fde_enc": fde_enc, "lsda_enc": lsda_enc, "has_z": aug.startswith("z")}
        else:
            # FDE: cie_id is offset backward from current position
            cie_off = pos - cie_id
            cie = cies.get(cie_off, {"fde_enc": 0x1B, "lsda_enc": 0xFF, "has_z": False})
            p = pos + 4
            pc_begin, p = _read_eh_ptr(buf, p, cie["fde_enc"], vaddr)
            # pc_range uses same size format without pcrel base
            range_enc = cie["fde_enc"] & 0x0F
            pc_range, p = _read_eh_ptr(buf, p, range_enc, vaddr)
            if pc_range > 0:
                fdes.append((pc_begin, pc_begin + pc_range))

        pos = entry_end

    fdes.sort()
    return fdes


def load_elf64(path: str | Path) -> ElfImage:
    p = Path(path)
    raw = p.read_bytes()

    if raw[:4] != b"\x7fELF" or raw[4] != 2 or raw[5] != 1:
        raise ValueError(f"{p}: not a little-endian ELF64 file")
    e_machine = struct.unpack_from("<H", raw, 18)[0]
    if e_machine != EM_AARCH64:
        raise ValueError(f"{p}: expected EM_AARCH64 ({EM_AARCH64}), got {e_machine}")

    e_phoff = struct.unpack_from("<Q", raw, 32)[0]
    e_shoff = struct.unpack_from("<Q", raw, 40)[0]
    e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<5H", raw, 54)

    # Load PT_LOAD segments
    loads = []
    max_vaddr = 0
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, _flags, p_offset, p_vaddr, _paddr, p_filesz, p_memsz, _align = struct.unpack_from("<2I6Q", raw, off)
        if p_type == PT_LOAD:
            loads.append((p_offset, p_vaddr, p_filesz, p_memsz))
            if p_vaddr + p_memsz > max_vaddr:
                max_vaddr = p_vaddr + p_memsz

    mem = bytearray(max_vaddr)
    for p_offset, p_vaddr, p_filesz, _p_memsz in loads:
        mem[p_vaddr : p_vaddr + p_filesz] = raw[p_offset : p_offset + p_filesz]

    # Parse sections
    shstr_off = struct.unpack_from("<Q", raw, e_shoff + e_shstrndx * e_shentsize + 24)[0]
    shstr_sz = struct.unpack_from("<Q", raw, e_shoff + e_shstrndx * e_shentsize + 32)[0]
    shstr = raw[shstr_off : shstr_off + shstr_sz]

    sections: dict[str, tuple[int, int, int, int, int]] = {}
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_name, sh_type, _flags, sh_addr, sh_offset, sh_size, sh_link, _info, _align, sh_entsize = struct.unpack_from(
            "<2I4Q2I2Q", raw, off
        )
        name = _read_cstr(shstr, sh_name)
        sections[name] = (sh_type, sh_addr, sh_offset, sh_size, sh_entsize)

    # Parse .dynsym + .dynstr
    dynstr = b""
    if ".dynstr" in sections:
        _, _, off, sz, _ = sections[".dynstr"]
        dynstr = raw[off : off + sz]

    dynsyms: list[tuple[str, int, int, int]] = []  # (name, info, shndx, value)
    exports: dict[str, int] = {}
    defined_syms: dict[str, int] = {}
    imports: set[str] = set()
    if ".dynsym" in sections:
        _, _, off, sz, esz = sections[".dynsym"]
        esz = esz or 24
        for pos in range(off, off + sz, esz):
            st_name, st_info, _other, st_shndx, st_value, _st_size = struct.unpack_from("<I2BH2Q", raw, pos)
            sname = _read_cstr(dynstr, st_name)
            dynsyms.append((sname, st_info, st_shndx, st_value))
            if sname:
                if st_shndx == 0:
                    imports.add(sname)
                elif st_value != 0:
                    defined_syms[sname] = st_value
                    if (st_info & 0x0F) == STT_FUNC:
                        exports[sname] = st_value

    # Parse relocations (.rela.dyn and .rela.plt)
    relocs: list[ElfReloc] = []
    got_slot_to_sym: dict[int, str] = {}
    for sec_name in (".rela.dyn", ".rela.plt"):
        if sec_name not in sections:
            continue
        _, _, off, sz, esz = sections[sec_name]
        if sec_name == ".rela.dyn" and sz >= 4 and raw[off : off + 4] == b"APS2":
            continue
        esz = esz or 24
        for pos in range(off, off + sz, esz):
            r_offset, r_info, r_addend = struct.unpack_from("<2Qq", raw, pos)
            sym_idx = r_info >> 32
            rtype = r_info & 0xFFFFFFFF
            sname = dynsyms[sym_idx][0] if sym_idx < len(dynsyms) else ""
            sval = dynsyms[sym_idx][3] if sym_idx < len(dynsyms) else 0
            relocs.append(ElfReloc(r_offset, rtype, sname, sval, r_addend))
            if rtype == R_AARCH64_JUMP_SLOT and sname:
                got_slot_to_sym[r_offset] = sname

    _, text_start, _, text_sz, _ = sections[".text"]
    text_end = text_start + text_sz

    plt_start = plt_end = 0
    plt_map: dict[int, str] = {}
    if ".plt" in sections:
        _, plt_start, _, plt_sz, _ = sections[".plt"]
        plt_end = plt_start + plt_sz
        # Scan 4-byte instructions in .plt for adrp+ldr+add+br stubs
        for addr in range(plt_start, plt_end - 12, 4):
            w0, w1, w2, w3 = struct.unpack_from("<4I", mem, addr)
            # adrp x16/x17, ... (op=1, bits 28..24=10000)
            if (w0 & 0x9F000000) == 0x90000000 and (w3 & 0xFFFFFC1F) == 0xD61F0000:
                rd0 = w0 & 0x1F
                immlo = (w0 >> 29) & 0x3
                immhi = (w0 >> 5) & 0x7FFFF
                imm = (immhi << 2) | immlo
                if imm & (1 << 20):
                    imm -= 1 << 21
                page = (addr & ~0xFFF) + (imm << 12)
                # ldr x17, [x16, #imm12*8] -> 0xF9400000
                if (w1 & 0xFFC00000) == 0xF9400000 and ((w1 >> 5) & 0x1F) == rd0:
                    uimm12 = (w1 >> 10) & 0xFFF
                    got_addr = page + (uimm12 << 3)
                    if got_addr in got_slot_to_sym:
                        plt_map[addr] = got_slot_to_sym[got_addr]

    # Build function list from .eh_frame
    eh_vaddr = sections[".eh_frame"][1]
    eh_off = sections[".eh_frame"][2]
    eh_sz = sections[".eh_frame"][3]
    fdes = _parse_eh_frame(raw[eh_off : eh_off + eh_sz], eh_vaddr)

    addr_to_name = {v: k for k, v in exports.items()}
    functions: list[ElfFunction] = []
    for s, e in fdes:
        if s >= text_start and e <= text_end:
            functions.append(ElfFunction(start=s, end=e, name=addr_to_name.get(s, "")))

    return ElfImage(
        path=p,
        mem=mem,
        mem_size=max_vaddr,
        text_start=text_start,
        text_end=text_end,
        plt_start=plt_start,
        plt_end=plt_end,
        exports=exports,
        defined_syms=defined_syms,
        imports=imports,
        relocs=relocs,
        plt_map=plt_map,
        functions=functions,
    )


if __name__ == "__main__":
    import sys
    for arg in sys.argv[1:]:
        img = load_elf64(arg)
        covered = sum(f.end - f.start for f in img.functions)
        text_sz = img.text_end - img.text_start
        print(f"{img.path.name}: mem={img.mem_size} text=0x{img.text_start:x}..0x{img.text_end:x} ({covered}/{text_sz} B covered by {len(img.functions)} FDEs), plt={len(img.plt_map)} stubs, relocs={len(img.relocs)}")
