#!/usr/bin/env python3
"""Pure-Python AArch64 32-bit instruction decoder for LHDC AOT recompilation."""

from dataclasses import dataclass
import struct
from typing import Any


def sign_ext(val: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (val ^ sign) - sign


def decode_bitmasks(n: int, imms: int, immr: int, reg_size: int) -> int:
    """ARMv8 DecodeBitMasks(M=reg_size, N, imms, immr) -> immediate integer."""
    len_val = (n << 6) | (~imms & 0x3F)
    msb = len_val.bit_length() - 1
    assert msb >= 1
    esize = 1 << msb
    levels = esize - 1
    s = imms & levels
    r = immr & levels
    welem = (1 << (s + 1)) - 1
    if r != 0:
        welem = ((welem >> r) | (welem << (esize - r))) & ((1 << esize) - 1)
    mask = 0
    for i in range(0, reg_size, esize):
        mask |= welem << i
    return mask & ((1 << reg_size) - 1)


def decode_fp_imm8(imm8: int, is_double: bool) -> int:
    """Decode ARMv8 modified immediate floating-point constant to IEEE754 bits."""
    sign = (imm8 >> 7) & 1
    exp_top = (imm8 >> 6) & 1
    exp_rest = (imm8 >> 4) & 0x3
    frac = imm8 & 0xF
    if is_double:
        exp = ((1 - exp_top) << 10) | ((0xFF if exp_top else 0) << 2) | exp_rest
        return (sign << 63) | (exp << 52) | (frac << 48)
    else:
        exp = ((1 - exp_top) << 7) | ((0x1F if exp_top else 0) << 2) | exp_rest
        return (sign << 31) | (exp << 23) | (frac << 19)


COND_NAMES = [
    "eq", "ne", "cs", "cc", "mi", "pl", "vs", "vc",
    "hi", "ls", "ge", "lt", "gt", "le", "al", "nv",
]


@dataclass
class Insn:
    addr: int
    raw: int
    op: str
    args: dict[str, Any]


def _make(addr: int, raw: int, op: str, **args: Any) -> Insn:
    return Insn(addr=addr, raw=raw, op=op, args=args)


def decode_insn(addr: int, w: int) -> Insn | None:
    op0 = (w >> 25) & 0xF

    # 1. Unallocated / SME / SVE
    # 2. Data Processing -- Immediate: op0 in {8, 9} (100x)
    if (op0 & 0xE) == 0x8:
        op0_hi = (w >> 23) & 0x7
        sf = (w >> 31) & 1
        bits = 64 if sf else 32
        rd = w & 0x1F
        rn = (w >> 5) & 0x1F

        if op0_hi in (0, 1):  # PC-rel addressing: adr / adrp
            is_adrp = (w >> 31) & 1
            immlo = (w >> 29) & 0x3
            immhi = (w >> 5) & 0x7FFFF
            imm = sign_ext((immhi << 2) | immlo, 21)
            if is_adrp:
                target = (addr & ~0xFFF) + (imm << 12)
                return _make(addr, w, "adrp", rd=rd, target=target)
            return _make(addr, w, "adr", rd=rd, target=addr + imm)

        if op0_hi in (2, 3):  # Add/sub immediate
            op = (w >> 30) & 1
            s = (w >> 29) & 1
            sh = (w >> 22) & 1
            imm12 = (w >> 10) & 0xFFF
            if sh:
                imm12 <<= 12
            name = ("sub" if op else "add") + ("s" if s else "")
            return _make(addr, w, name, bits=bits, rd=rd, rn=rn, imm=imm12, setflags=bool(s))

        if op0_hi == 4:  # Logical immediate
            opc = (w >> 29) & 0x3
            n = (w >> 22) & 1
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            if not sf and n:
                return None
            imm = decode_bitmasks(n, imms, immr, bits)
            names = ("and", "orr", "eor", "ands")
            return _make(addr, w, names[opc], bits=bits, rd=rd, rn=rn, imm=imm, setflags=(opc == 3))

        if op0_hi == 5:  # Move wide immediate
            opc = (w >> 29) & 0x3
            hw = (w >> 21) & 0x3
            imm16 = (w >> 5) & 0xFFFF
            if not sf and hw >= 2:
                return None
            names = {0: "movn", 2: "movz", 3: "movk"}
            if opc not in names:
                return None
            return _make(addr, w, names[opc], bits=bits, rd=rd, imm=imm16, shift=hw * 16)

        if op0_hi == 6:  # Bitfield
            opc = (w >> 29) & 0x3
            n = (w >> 22) & 1
            immr = (w >> 16) & 0x3F
            imms = (w >> 10) & 0x3F
            if n != sf or opc == 3:
                return None
            names = ("sbfm", "bfm", "ubfm")
            return _make(addr, w, names[opc], bits=bits, rd=rd, rn=rn, immr=immr, imms=imms)

        if op0_hi == 7:  # Extract
            op21 = (w >> 29) & 0x3
            n = (w >> 22) & 1
            o0 = (w >> 21) & 1
            rm = (w >> 16) & 0x1F
            imms = (w >> 10) & 0x3F
            if op21 == 0 and o0 == 0 and n == sf:
                return _make(addr, w, "extr", bits=bits, rd=rd, rn=rn, rm=rm, lsb=imms)
            return None

    # 3. Branches, Exception Generating & System: op0 in {10, 11} (101x)
    if (op0 & 0xE) == 0xA:
        op_top = (w >> 29) & 0x7
        op_mid = (w >> 22) & 0xF
        if op_top in (0, 4):  # Unconditional branch immediate: b / bl
            imm26 = sign_ext(w & 0x3FFFFFF, 26)
            return _make(addr, w, "bl" if op_top == 4 else "b", target=addr + (imm26 << 2))
        if op_top in (1, 5):  # Compare & branch / Test & branch
            sf = (w >> 31) & 1
            if (w >> 25) & 1:  # tbz / tbnz
                op_bit = (w >> 24) & 1
                b5 = (w >> 31) & 1
                b40 = (w >> 19) & 0x1F
                bit_pos = (b5 << 5) | b40
                imm14 = sign_ext((w >> 5) & 0x3FFF, 14)
                rt = w & 0x1F
                return _make(addr, w, "tbnz" if op_bit else "tbz", rt=rt, bit=bit_pos, target=addr + (imm14 << 2))
            else:  # cbz / cbnz
                op_bit = (w >> 24) & 1
                imm19 = sign_ext((w >> 5) & 0x7FFFF, 19)
                rt = w & 0x1F
                return _make(addr, w, "cbnz" if op_bit else "cbz", bits=64 if sf else 32, rt=rt, target=addr + (imm19 << 2))
        if op_top == 2 and (w >> 24) & 1 == 0:  # Conditional branch: b.cond
            imm19 = sign_ext((w >> 5) & 0x7FFFF, 19)
            cond = COND_NAMES[w & 0xF]
            return _make(addr, w, "b.cond", cond=cond, target=addr + (imm19 << 2))
        if op_top == 6:
            if (w >> 25) & 1:  # Unconditional branch (register)
                opc = (w >> 21) & 0xF
                op2 = (w >> 16) & 0x1F
                op3 = (w >> 10) & 0x3F
                rn = (w >> 5) & 0x1F
                op4 = w & 0x1F
                if opc == 0 and op2 == 0x1F and op3 == 0 and op4 == 0:
                    return _make(addr, w, "br", rn=rn)
                if opc == 1 and op2 == 0x1F and op3 == 0 and op4 == 0:
                    return _make(addr, w, "blr", rn=rn)
                if opc == 2 and op2 == 0x1F and op3 == 0 and op4 == 0:
                    return _make(addr, w, "ret", rn=rn)
            else:  # System instructions
                l_bit = (w >> 21) & 1
                sysreg = (w >> 5) & 0xFFFF
                rt = w & 0x1F
                if w == 0xD503201F or (w & 0xFFFFFF1F) == 0xD503241F:  # nop / bti
                    return _make(addr, w, "nop")
                if w in (0xD503233F, 0xD50323BF):  # paciasp / autiasp
                    return _make(addr, w, "nop")
                if (w >> 20) & 0xFFF == 0xD53 or (w >> 20) & 0xFFF == 0xD51:
                    # mrs / msr
                    op0_s = 2 + ((w >> 19) & 1)
                    op1_s = (w >> 16) & 0x7
                    crn = (w >> 12) & 0xF
                    crm = (w >> 8) & 0xF
                    op2_s = (w >> 5) & 0x7
                    reg_id = (op0_s, op1_s, crn, crm, op2_s)
                    reg_map = {
                        (3, 3, 13, 0, 2): "tpidr_el0",
                        (3, 3, 4, 4, 0): "fpcr",
                        (3, 3, 4, 4, 1): "fpsr",
                    }
                    rname = reg_map.get(reg_id, f"sys_{op0_s}_{op1_s}_{crn}_{crm}_{op2_s}")
                    return _make(addr, w, "mrs" if l_bit else "msr", rt=rt, sysreg=rname)
                if (w & 0xFFFFF01F) == 0xD503201F:  # hint (nop, yield, bti, pac, etc.)
                    return _make(addr, w, "nop")

    # 4. Loads and Stores: op0 in {4, 6, 12, 14} -> (op0 & 0x5) == 0x4
    if (op0 & 0x5) == 0x4:
        op0_ls = (w >> 28) & 0xF
        op1_ls = (w >> 26) & 1
        op2_ls = (w >> 23) & 0x3
        op3_ls = (w >> 16) & 0x3F
        op4_ls = (w >> 10) & 0x3
        rt = w & 0x1F
        rn = (w >> 5) & 0x1F

        # AdvSIMD load/store multiple/single structures: (op0_ls & 0x3) == 0 and op1_ls == 1
        if (op0_ls & 0x3) == 0 and op1_ls == 1 and ((w >> 25) & 1) == 0:
            q = (w >> 30) & 1
            l_bit = (w >> 22) & 1
            r_bit = (w >> 21) & 1
            rm = (w >> 16) & 0x1F
            opcode = (w >> 12) & 0xF
            size = (w >> 10) & 0x3
            is_post = (w >> 23) & 1
            if (w >> 24) & 1 == 0:
                # Multiple structures: ld1/st1/ld2/st2/ld3/st3/ld4/st4
                is_interleaved = opcode in (0x8, 0x4, 0x0)
                nregs_map = {0x7: 1, 0xA: 2, 0x6: 3, 0x2: 4, 0x8: 2, 0x4: 3, 0x0: 4}
                if opcode in nregs_map:
                    return _make(
                        addr, w,
                        ("ld" if l_bit else "st") + ("n" if is_interleaved else "1_multi"),
                        rt=rt, rn=rn, rm=rm if is_post else None,
                        is_post=bool(is_post), q=q, size=size,
                        nregs=nregs_map[opcode], interleaved=is_interleaved,
                    )
            else:
                # Single structure: ld1r or ld1/st1 (single lane)
                s_bit = (w >> 12) & 1
                op_s = (w >> 13) & 0x7
                if l_bit == 1 and r_bit == 0 and op_s == 6 and s_bit == 0:
                    return _make(
                        addr, w, "ld1r",
                        rt=rt, rn=rn, rm=rm if is_post else None,
                        is_post=bool(is_post), q=q, size=size,
                    )
                if r_bit == 0 and op_s in (0, 2, 4):  # ld1/st1 single lane (8/16/32/64)
                    # Determine lane index and element size from op_s, s_bit, size, q
                    if op_s == 0:  # 8-bit
                        esize = 0
                        lane = (q << 3) | (s_bit << 2) | size
                    elif op_s == 2:  # 16-bit
                        esize = 1
                        lane = (q << 2) | (s_bit << 1) | (size >> 1)
                    else:  # op_s == 4: 32-bit (size[0]==0) or 64-bit (size[0]==1)
                        if (size & 1) == 0:
                            esize = 2
                            lane = (q << 1) | s_bit
                        else:
                            esize = 3
                            lane = q
                    return _make(
                        addr, w, "ld1_lane" if l_bit else "st1_lane",
                        rt=rt, rn=rn, rm=rm if is_post else None,
                        is_post=bool(is_post), esize=esize, lane=lane,
                    )

        # Load/Store register pair: (op0_ls & 0x3) == 2
        if (op0_ls & 0x3) == 2:
            opc = (w >> 30) & 0x3
            v = (w >> 26) & 1
            l_bit = (w >> 22) & 1
            imm7 = sign_ext((w >> 15) & 0x7F, 7)
            rt2 = (w >> 10) & 0x1F
            # Mode: op2_ls == 1 (post), 2 (offset), 3 (pre)
            if op2_ls in (1, 2, 3):
                mode = {1: "post", 2: "offset", 3: "pre"}[op2_ls]
                if v == 0:
                    if opc == 1 and l_bit == 1:
                        return _make(addr, w, "ldpsw", rt=rt, rt2=rt2, rn=rn, imm=imm7 * 4, mode=mode)
                    bits = 64 if (opc & 2) else 32
                    scale = 8 if bits == 64 else 4
                    return _make(addr, w, "ldp" if l_bit else "stp", v=0, bits=bits, rt=rt, rt2=rt2, rn=rn, imm=imm7 * scale, mode=mode)
                else:
                    bits = {0: 32, 1: 64, 2: 128}[opc]
                    scale = bits // 8
                    return _make(addr, w, "ldp" if l_bit else "stp", v=1, bits=bits, rt=rt, rt2=rt2, rn=rn, imm=imm7 * scale, mode=mode)

        # Load register (literal): (op0_ls & 0x3) == 0 and op2_ls in (0, 1)
        if (op0_ls & 0x3) == 0 and op1_ls == 0 and (w & 0x3B000000) == 0x18000000:
            opc = (w >> 30) & 0x3
            v = (w >> 26) & 1
            imm19 = sign_ext((w >> 5) & 0x7FFFF, 19)
            target = addr + (imm19 << 2)
            if v == 0:
                if opc == 2:
                    return _make(addr, w, "ldrsw_lit", rt=rt, target=target)
                return _make(addr, w, "ldr_lit", v=0, bits=64 if opc == 1 else 32, rt=rt, target=target)
            else:
                bits = {0: 32, 1: 64, 2: 128}[opc]
                return _make(addr, w, "ldr_lit", v=1, bits=bits, rt=rt, target=target)

        # Load/Store register (unscaled, pre, post, reg-offset, unsigned imm)
        if (op0_ls & 0x3) == 3:
            size = (w >> 30) & 0x3
            v = (w >> 26) & 1
            opc = (w >> 22) & 0x3
            esize_bits = 8 << size
            if v == 1 and opc >= 2:
                esize_bits = 128
            # Unsigned immediate
            if (w >> 24) & 1:
                imm12 = (w >> 10) & 0xFFF
                scale = esize_bits // 8
                return _make(addr, w, "ls_imm", v=v, size=size, opc=opc, rt=rt, rn=rn, imm=imm12 * scale, mode="offset")
            # Register offset
            if (w >> 21) & 1 and op4_ls == 2:
                rm = (w >> 16) & 0x1F
                option = (w >> 13) & 0x7
                s_bit = (w >> 12) & 1
                return _make(addr, w, "ls_reg", v=v, size=size, opc=opc, rt=rt, rn=rn, rm=rm, option=option, s=s_bit)
            # Unscaled / pre / post
            if not ((w >> 21) & 1):
                imm9 = sign_ext((w >> 12) & 0x1FF, 9)
                if op4_ls == 0:
                    return _make(addr, w, "ls_imm", v=v, size=size, opc=opc, rt=rt, rn=rn, imm=imm9, mode="offset")
                if op4_ls == 1:
                    return _make(addr, w, "ls_imm", v=v, size=size, opc=opc, rt=rt, rn=rn, imm=imm9, mode="post")
                if op4_ls == 3:
                    return _make(addr, w, "ls_imm", v=v, size=size, opc=opc, rt=rt, rn=rn, imm=imm9, mode="pre")

    # 5. Data Processing -- Register: (op0 & 0x7) == 0x5
    if (op0 & 0x7) == 0x5:
        sf = (w >> 31) & 1
        bits = 64 if sf else 32
        op_hi = (w >> 30) & 1
        op1 = (w >> 28) & 1
        op2 = (w >> 21) & 0xF
        op3 = (w >> 10) & 0x3F
        rd = w & 0x1F
        rn = (w >> 5) & 0x1F
        rm = (w >> 16) & 0x1F

        # Data-processing (2 source): op1 == 0, op2 == 6
        if op1 == 1 and op2 == 6:
            opcode = (w >> 10) & 0x3F
            if op_hi == 0 and opcode in (2, 3, 8, 9, 10, 11):
                names = {2: "udiv", 3: "sdiv", 8: "lslv", 9: "lsrv", 10: "asrv", 11: "rorv"}
                return _make(addr, w, names[opcode], bits=bits, rd=rd, rn=rn, rm=rm)
        # Data-processing (1 source): op1 == 1, op2 == 6, rm == 0, op_hi == 1
        if op1 == 1 and op2 == 6 and op_hi == 1:
            opcode = (w >> 10) & 0x3F
            if opcode in (0, 1, 2, 3, 4):
                names = {0: "rbit", 1: "rev16", 2: "rev32" if bits == 64 else "rev", 3: "rev", 4: "clz"}
                return _make(addr, w, names[opcode], bits=bits, rd=rd, rn=rn)

        # Logical (shifted register): op1 == 0, (op2 & 0x8) == 0
        if op1 == 0 and (op2 & 0x8) == 0:
            opc = (w >> 29) & 0x3
            shift_type = (w >> 22) & 0x3
            n = (w >> 21) & 1
            imm6 = (w >> 10) & 0x3F
            names = {
                (0, 0): "and", (0, 1): "bic",
                (1, 0): "orr", (1, 1): "orn",
                (2, 0): "eor", (2, 1): "eon",
                (3, 0): "ands", (3, 1): "bics",
            }
            return _make(addr, w, names[(opc, n)], bits=bits, rd=rd, rn=rn, rm=rm, shift=shift_type, amt=imm6, setflags=(opc == 3))

        # Add/subtract (shifted register): op1 == 0, (op2 & 0x9) == 0x8
        if op1 == 0 and (op2 & 0x9) == 0x8:
            op = (w >> 30) & 1
            s = (w >> 29) & 1
            shift_type = (w >> 22) & 0x3
            imm6 = (w >> 10) & 0x3F
            name = ("sub" if op else "add") + ("s" if s else "")
            return _make(addr, w, name, bits=bits, rd=rd, rn=rn, rm=rm, shift=shift_type, amt=imm6, setflags=bool(s))

        # Add/subtract (extended register): op1 == 0, (op2 & 0x9) == 0x9
        if op1 == 0 and (op2 & 0x9) == 0x9:
            op = (w >> 30) & 1
            s = (w >> 29) & 1
            option = (w >> 13) & 0x7
            imm3 = (w >> 10) & 0x7
            name = ("sub" if op else "add") + ("s" if s else "") + "_ext"
            return _make(addr, w, name, bits=bits, rd=rd, rn=rn, rm=rm, option=option, amt=imm3, setflags=bool(s))

        # Add/subtract (with carry): op1 == 1, op2 == 0
        if op1 == 1 and op2 == 0 and op3 == 0:
            op = (w >> 30) & 1
            s = (w >> 29) & 1
            name = ("sbc" if op else "adc") + ("s" if s else "")
            return _make(addr, w, name, bits=bits, rd=rd, rn=rn, rm=rm, setflags=bool(s))

        # Conditional compare (register / immediate): op1 == 1, op2 == 2
        if op1 == 1 and op2 == 2:
            op = (w >> 30) & 1
            is_imm = (w >> 11) & 1
            cond = COND_NAMES[(w >> 12) & 0xF]
            nzcv = w & 0xF
            return _make(addr, w, "ccmn" if op == 0 else "ccmp", bits=bits, rn=rn, rm_or_imm=rm, is_imm=bool(is_imm), cond=cond, nzcv=nzcv)

        # Conditional select: op1 == 1, op2 == 4
        if op1 == 1 and op2 == 4:
            op = (w >> 30) & 1
            op2_c = (w >> 10) & 0x3
            cond = COND_NAMES[(w >> 12) & 0xF]
            names = {(0, 0): "csel", (0, 1): "csinc", (1, 0): "csinv", (1, 1): "csneg"}
            return _make(addr, w, names[(op, op2_c)], bits=bits, rd=rd, rn=rn, rm=rm, cond=cond)

        # Data-processing (3 source): op1 == 1, (op2 & 0x8) == 0x8
        if op1 == 1 and (op2 & 0x8) == 0x8:
            op31 = (w >> 21) & 0x7
            o0 = (w >> 15) & 1
            ra = (w >> 10) & 0x1F
            if op31 == 0:
                return _make(addr, w, "msub" if o0 else "madd", bits=bits, rd=rd, rn=rn, rm=rm, ra=ra)
            if sf == 1 and op31 == 1:
                return _make(addr, w, "smsubl" if o0 else "smaddl", rd=rd, rn=rn, rm=rm, ra=ra)
            if sf == 1 and op31 == 2 and o0 == 0:
                return _make(addr, w, "smulh", rd=rd, rn=rn, rm=rm)
            if sf == 1 and op31 == 5:
                return _make(addr, w, "umsubl" if o0 else "umaddl", rd=rd, rn=rn, rm=rm, ra=ra)
            if sf == 1 and op31 == 6 and o0 == 0:
                return _make(addr, w, "umulh", rd=rd, rn=rn, rm=rm)

    # 6. Data Processing -- Scalar FP & AdvSIMD: (op0 & 0x7) == 0x7
    if (op0 & 0x7) == 0x7:
        op0_fp = (w >> 28) & 0xF
        op1_fp = (w >> 24) & 1
        rd = w & 0x1F
        rn = (w >> 5) & 0x1F
        rm = (w >> 16) & 0x1F

        # Scalar FP (bit 30 == 0, bit 28 == 1, bit 27..25 == 111 -> (w & 0x5E000000) == 0x1E000000)
        if (w & 0x5E000000) == 0x1E000000:
            sf = (w >> 31) & 1
            ftype = (w >> 22) & 0x3
            fbits = {0: 32, 1: 64, 3: 16}.get(ftype, 0)

            # FP data-processing (3 source): bit 24 == 1
            if op1_fp == 1:
                o1 = (w >> 21) & 1
                o0 = (w >> 15) & 1
                ra = (w >> 10) & 0x1F
                names = {(0, 0): "fmadd", (0, 1): "fmsub", (1, 0): "fnmadd", (1, 1): "fnmsub"}
                return _make(addr, w, names[(o1, o0)], fbits=fbits, rd=rd, rn=rn, rm=rm, ra=ra)

            # Conversion between FP and fixed-point: bit 21 == 0 and (w >> 16) & 0x1F
            if ((w >> 21) & 1) == 0 and fbits in (32, 64):
                rmode = (w >> 19) & 0x3
                opcode = (w >> 16) & 0x7
                scale = 64 - ((w >> 10) & 0x3F)
                gbits = 64 if sf else 32
                if rmode == 3 and opcode in (0, 1):
                    return _make(addr, w, "fcvtzu_fix" if opcode else "fcvtzs_fix",
                                 gbits=gbits, fbits=fbits, scale=scale, rd=rd, rn=rn)
                if rmode == 0 and opcode in (2, 3):
                    return _make(addr, w, "ucvtf_fix" if opcode == 3 else "scvtf_fix",
                                 gbits=gbits, fbits=fbits, scale=scale, rd=rd, rn=rn)

            # Conversion between FP and integer: bit 21 == 1 and (w >> 10) & 0x3F == 0
            if ((w >> 21) & 1) == 1 and ((w >> 10) & 0x3F) == 0:
                rmode = (w >> 19) & 0x3
                opcode = (w >> 16) & 0x7
                gbits = 64 if sf else 32
                if rmode == 0 and opcode == 2:
                    return _make(addr, w, "scvtf", gbits=gbits, fbits=fbits, rd=rd, rn=rn)
                if rmode == 0 and opcode == 3:
                    return _make(addr, w, "ucvtf", gbits=gbits, fbits=fbits, rd=rd, rn=rn)
                if rmode == 0 and opcode == 6:
                    return _make(addr, w, "fmov_f2g", bits=gbits, fbits=fbits, rd=rd, rn=rn)
                if rmode == 0 and opcode == 7:
                    return _make(addr, w, "fmov_g2f", bits=gbits, fbits=fbits, rd=rd, rn=rn)
                names = {
                    (0, 0): "fcvtns",
                    (0, 1): "fcvtnu",
                    (0, 4): "fcvtas",
                    (0, 5): "fcvtau",
                    (1, 0): "fcvtps",
                    (1, 1): "fcvtpu",
                    (2, 0): "fcvtms",
                    (2, 1): "fcvtmu",
                    (3, 0): "fcvtzs",
                    (3, 1): "fcvtzu",
                }
                if (rmode, opcode) in names:
                    return _make(addr, w, names[(rmode, opcode)], gbits=gbits, fbits=fbits, rd=rd, rn=rn)

            if ((w >> 21) & 1) == 1:
                if (w & 0xFFE0FC07) in (0x1E202000, 0x1E602000, 0x1E202008, 0x1E602008):
                    opc_cmp = (w >> 3) & 0x3
                    return _make(addr, w, "fcmp", fbits=fbits, rn=rn, rm=rm, zero=(opc_cmp & 1) != 0)
                if ((w >> 10) & 0x3) == 1 and ((w >> 4) & 0x1) == 0:
                    cond = COND_NAMES[(w >> 12) & 0xF]
                    nzcv = w & 0xF
                    return _make(addr, w, "fccmp", fbits=fbits, rn=rn, rm=rm, cond=cond, nzcv=nzcv)
                if ((w >> 10) & 0x3) == 3:
                    cond = COND_NAMES[(w >> 12) & 0xF]
                    return _make(addr, w, "fcsel", fbits=fbits, rd=rd, rn=rn, rm=rm, cond=cond)
                if ((w >> 10) & 0x7) == 4 and ((w >> 5) & 0x1F) == 0:
                    imm8 = (w >> 13) & 0xFF
                    return _make(addr, w, "fmov_imm", fbits=fbits, rd=rd, raw_bits=decode_fp_imm8(imm8, fbits == 64))
                if ((w >> 10) & 0x1F) == 0x10:
                    opc1 = (w >> 15) & 0x3F
                    if opc1 == 0:
                        return _make(addr, w, "fmov_reg", fbits=fbits, rd=rd, rn=rn)
                    if opc1 == 1:
                        return _make(addr, w, "fabs", fbits=fbits, rd=rd, rn=rn)
                    if opc1 == 2:
                        return _make(addr, w, "fneg", fbits=fbits, rd=rd, rn=rn)
                    if opc1 == 3:
                        return _make(addr, w, "fsqrt", fbits=fbits, rd=rd, rn=rn)
                    if opc1 in (4, 5, 7):
                        dst_bits = {4: 32, 5: 64, 7: 16}[opc1]
                        return _make(addr, w, "fcvt", src_bits=fbits, dst_bits=dst_bits, rd=rd, rn=rn)
                    if opc1 in (8, 9, 10, 11, 12):
                        rnames = {8: "frintn", 9: "frintp", 10: "frintm", 11: "frintz", 12: "frinta"}
                        return _make(addr, w, rnames[opc1], fbits=fbits, rd=rd, rn=rn)
                if ((w >> 10) & 0x3) == 2:
                    opc2 = (w >> 12) & 0xF
                    names2 = {0: "fmul", 1: "fdiv", 2: "fadd", 3: "fsub", 4: "fmax", 5: "fmin", 6: "fmaxnm", 7: "fminnm", 8: "fnmul"}
                    if opc2 in names2:
                        return _make(addr, w, names2[opc2], fbits=fbits, rd=rd, rn=rn, rm=rm)

        # AdvSIMD (NEON)
        q = (w >> 30) & 1
        u = (w >> 29) & 1
        size = (w >> 22) & 0x3

        # AdvSIMD modified immediate: immh == 0 and (w & 0x9F800400) == 0x0F000400
        if (w & 0x9F800400) == 0x0F000400 and ((w >> 19) & 0xF) == 0:
            op_m = (w >> 29) & 1
            cmode = (w >> 12) & 0xF
            abc = (w >> 16) & 0x7
            defgh = (w >> 5) & 0x1F
            imm8 = (abc << 5) | defgh
            return _make(addr, w, "simd_mod_imm", q=q, op_m=op_m, cmode=cmode, imm8=imm8, rd=rd)

        # AdvSIMD copy (vector & scalar): (w & 0x9FE08400) == 0x0E000400 or (w & 0xDFE08400) == 0x5E000400
        if (w & 0x9FE08400) == 0x0E000400 or (w & 0xDFE08400) == 0x5E000400:
            imm5 = (w >> 16) & 0x1F
            imm4 = (w >> 11) & 0xF
            is_scalar_dup = ((w >> 28) & 1) == 1
            if is_scalar_dup and imm4 == 0:
                return _make(addr, w, "dup_scalar", imm5=imm5, rd=rd, rn=rn)
            if u == 0 and imm4 == 0:
                return _make(addr, w, "dup_elem", q=q, imm5=imm5, rd=rd, rn=rn)
            if u == 0 and imm4 == 1:
                return _make(addr, w, "dup_gen", q=q, imm5=imm5, rd=rd, rn=rn)
            if u == 0 and imm4 == 3:
                return _make(addr, w, "ins_gen", q=q, imm5=imm5, rd=rd, rn=rn)
            if u == 0 and imm4 == 7:
                return _make(addr, w, "umov", q=q, imm5=imm5, rd=rd, rn=rn)
            if u == 1:
                return _make(addr, w, "ins_elem", imm5=imm5, imm4=imm4, rd=rd, rn=rn)

        # AdvSIMD EXT: (w & 0xBF208400) == 0x2E000000
        if (w & 0xBF208400) == 0x2E000000 and ((w >> 22) & 0x3) == 0:
            imm4 = (w >> 11) & 0xF
            return _make(addr, w, "ext", q=q, imm4=imm4, rd=rd, rn=rn, rm=rm)

        # AdvSIMD permute: (w & 0xBF208C00) == 0x0E000800
        if (w & 0xBF208C00) == 0x0E000800:
            opcode = (w >> 12) & 0x7
            pnames = {1: "uzp1", 2: "trn1", 3: "zip1", 5: "uzp2", 6: "trn2", 7: "zip2"}
            if opcode in pnames:
                return _make(addr, w, pnames[opcode], q=q, size=size, rd=rd, rn=rn, rm=rm)

        # AdvSIMD scalar/vector shift by immediate: immh != 0
        if ((w & 0x9F800400) == 0x0F000400 or (w & 0xDF800400) == 0x5F000400) and ((w >> 19) & 0xF) != 0:
            is_scalar = (w >> 28) & 1
            immh = (w >> 19) & 0xF
            immb = (w >> 16) & 0x7
            opcode = (w >> 11) & 0x1F
            return _make(addr, w, "simd_shift_imm", scalar=is_scalar, q=q, u=u, immh=immh, immb=immb, opcode=opcode, rd=rd, rn=rn)

        # AdvSIMD scalar/vector 2-register miscellaneous:
        # vector: bit30=Q, bit29=U, bit28=0 -> (w & 0x9F3E0C00) == 0x0E200800
        # scalar: bit30=1, bit29=U, bit28=1 -> (w & 0xDF3E0C00) == 0x5E200800
        if (w & 0x9F3E0C00) == 0x0E200800 or (w & 0xDF3E0C00) == 0x5E200800:
            is_scalar = (w >> 28) & 1
            opcode = (w >> 12) & 0x1F
            return _make(addr, w, "simd_2reg_misc", scalar=is_scalar, q=q, u=u, size=size, opcode=opcode, rd=rd, rn=rn)

        # AdvSIMD across lanes: (w & 0x9F3E0C00) == 0x0E300800
        if (w & 0x9F3E0C00) == 0x0E300800:
            opcode = (w >> 12) & 0x1F
            return _make(addr, w, "simd_across", q=q, u=u, size=size, opcode=opcode, rd=rd, rn=rn)

        # AdvSIMD scalar pairwise: (w & 0xDF3E0C00) == 0x5E300800
        if (w & 0xDF3E0C00) == 0x5E300800:
            opcode = (w >> 12) & 0x1F
            return _make(addr, w, "simd_scalar_pair", u=u, size=size, opcode=opcode, rd=rd, rn=rn)

        # AdvSIMD 3 same: (w & 0x1F200400) == 0x0E200400
        if (w & 0x1F200400) == 0x0E200400:
            is_scalar = (w >> 28) & 1
            opcode = (w >> 11) & 0x1F
            return _make(addr, w, "simd_3same", scalar=is_scalar, q=q, u=u, size=size, opcode=opcode, rd=rd, rn=rn, rm=rm)

        # AdvSIMD 3 different: (w & 0x9F200C00) == 0x0E200000
        if (w & 0x9F200C00) == 0x0E200000:
            opcode = (w >> 12) & 0xF
            return _make(addr, w, "simd_3diff", q=q, u=u, size=size, opcode=opcode, rd=rd, rn=rn, rm=rm)

        # AdvSIMD vector/scalar x indexed element:
        # vector: (w & 0x9F000400) == 0x0F000000, scalar: (w & 0xDF000400) == 0x5F000000
        if (w & 0x9F000400) == 0x0F000000 or (w & 0xDF000400) == 0x5F000000:
            is_scalar = (w >> 28) & 1
            l_bit = (w >> 21) & 1
            m_bit = (w >> 20) & 1
            h_bit = (w >> 11) & 1
            opcode = (w >> 12) & 0xF
            return _make(addr, w, "simd_indexed", scalar=is_scalar, q=q, u=u, size=size, l=l_bit, m=m_bit, h=h_bit, opcode=opcode, rd=rd, rn=rn, rm=rm)

    return None


def verify_elfs(paths: list[str]) -> int:
    from elf64 import load_elf64
    total_insns = 0
    failures = []
    for p in paths:
        img = load_elf64(p)
        file_insns = 0
        file_fail = 0
        for fn in img.functions:
            for addr in range(fn.start, fn.end, 4):
                w = struct.unpack_from("<I", img.mem, addr)[0]
                insn = decode_insn(addr, w)
                file_insns += 1
                total_insns += 1
                if insn is None:
                    file_fail += 1
                    if len(failures) < 30:
                        failures.append((img.path.name, addr, w))
        print(f"  {img.path.name:20s}: {file_insns:6d} insns decoded, {file_fail} unknown")
    if failures:
        import subprocess
        print("\nFirst unknown instructions:")
        for fname, addr, w in failures:
            print(f"  {fname} @ 0x{addr:x}: 0x{w:08x}")
        return 1
    print(f"VERIFIED: All {total_insns} instructions decoded with 0 failures!")
    return 0


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 3 and sys.argv[1] == "--verify":
        sys.exit(verify_elfs(sys.argv[2:]))
    else:
        print("Usage: aarch64_decode.py --verify <elf1.so> ...")
