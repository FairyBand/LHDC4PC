#!/usr/bin/env python3
"""Static AArch64-to-C11 recompiler for Android LHDC shared libraries."""

import argparse
import struct
from pathlib import Path

from aarch64_decode import COND_NAMES, Insn, decode_fp_imm8, decode_insn, sign_ext
from elf64 import (
    ElfImage,
    R_AARCH64_ABS64,
    R_AARCH64_GLOB_DAT,
    R_AARCH64_JUMP_SLOT,
    R_AARCH64_RELATIVE,
    load_elf64,
)

COND_TO_CC = {name: i for i, name in enumerate(COND_NAMES)}

SHIM_SYMBOLS = {
    "malloc", "calloc", "free", "memcpy", "memmove", "__memmove_chk",
    "memset", "__memset_chk", "sin", "cos", "sinf", "cosf", "sincos", "sincosf",
    "exp2", "exp2f", "frexp", "log2f", "log10", "log10f", "logf", "pow", "powf",
    "puts", "printf", "__vsprintf_chk", "__android_log_print",
    "__cxa_atexit", "__cxa_finalize", "__stack_chk_fail", "exit",
    "fopen", "fclose", "fscanf", "fwrite",
}

DATA_SHIM_SYMBOLS = {
    "__stack_chk_guard": "&lhdc_aot_stack_guard",
    "__sF": "lhdc_aot_dummy_sF",
}


def _c_u64(v: int) -> str:
    return f"0x{v & 0xFFFFFFFFFFFFFFFF:x}ULL"


def _c_u32(v: int) -> str:
    return f"0x{v & 0xFFFFFFFF:x}U"


def _reg_expr(r: int, bits: int, is_sp: bool = False) -> str:
    if r == 31 and is_sp:
        return "AOT_SP" if bits == 64 else "(uint32_t)AOT_SP"
    return f"AOT_X({r})" if bits == 64 else f"AOT_W({r})"


def _set_reg(r: int, bits: int, expr: str, is_sp: bool = False) -> str:
    if r == 31 and is_sp:
        return f"AOT_SET_SP({expr});"
    return f"AOT_SET_X({r}, {expr});" if bits == 64 else f"AOT_SET_W({r}, {expr});"


def _shift_expr(val_expr: str, shift_type: int, amt: int, bits: int) -> str:
    if amt == 0:
        return val_expr
    mask = "0xFFFFFFFFFFFFFFFFULL" if bits == 64 else "0xFFFFFFFFU"
    utype = "uint64_t" if bits == 64 else "uint32_t"
    stype = "int64_t" if bits == 64 else "int32_t"
    if shift_type == 0:    # LSL
        return f"(({utype})({val_expr}) << {amt})"
    if shift_type == 1:    # LSR
        return f"(({utype})({val_expr}) >> {amt})"
    if shift_type == 2:    # ASR
        return f"((({utype})(({stype})({val_expr}) >> {amt})) & {mask})"
    if shift_type == 3:    # ROR
        return f"lhdc_ror{bits}({val_expr}, {amt})"
    return val_expr


def _extend_expr(r: int, option: int, amt: int, bits: int) -> str:
    """ARMv8 extend-register helper (uxtb/uxth/uxtw/uxtx/sxtb/sxth/sxtw/sxtx)."""
    w = f"AOT_W({r})"
    x = f"AOT_X({r})"
    ext_map = {
        0: f"(uint64_t)(uint8_t)({w})",           # UXTB
        1: f"(uint64_t)(uint16_t)({w})",          # UXTH
        2: f"(uint64_t)(uint32_t)({w})",          # UXTW
        3: f"(uint64_t)({x})",                    # UXTX
        4: f"(uint64_t)(int64_t)(int8_t)({w})",   # SXTB
        5: f"(uint64_t)(int64_t)(int16_t)({w})",  # SXTH
        6: f"(uint64_t)(int64_t)(int32_t)({w})",  # SXTW
        7: f"(uint64_t)(int64_t)({x})",           # SXTX
    }
    e = ext_map[option]
    if amt:
        e = f"({e} << {amt})"
    return e if bits == 64 else f"(uint32_t)({e})"


def _emit_movi_const(cmode: int, imm8: int, q: int) -> tuple[int, int]:
    """Return (lo64, hi64) 128-bit pattern for ARMv8 AdvSIMD movi/mvni."""
    op_bit = 0
    if cmode in (0, 2, 4, 6):  # 32-bit shifted imm
        shift = (cmode >> 1) * 8
        val32 = (imm8 << shift) & 0xFFFFFFFF
        lo = val32 | (val32 << 32)
        return lo, lo if q else 0
    if cmode in (8, 10):  # 16-bit shifted imm
        shift = 8 if cmode == 10 else 0
        val16 = (imm8 << shift) & 0xFFFF
        lo = val16 | (val16 << 16) | (val16 << 32) | (val16 << 48)
        return lo, lo if q else 0
    if cmode in (12, 13):  # 32-bit shifting ones
        shift = 8 if cmode == 12 else 16
        val32 = ((imm8 << shift) | ((1 << shift) - 1)) & 0xFFFFFFFF
        lo = val32 | (val32 << 32)
        return lo, lo if q else 0
    if cmode == 14:  # 8-bit or 64-bit bytemask
        lo = 0
        for i in range(8):
            lo |= imm8 << (i * 8)
        return lo, lo if q else 0
    if cmode == 15:  # FMOV vector imm
        # 32-bit float imm8
        sign = (imm8 >> 7) & 1
        exp_top = (imm8 >> 6) & 1
        exp_rest = (imm8 >> 4) & 0x3
        frac = imm8 & 0xF
        exp = ((1 - exp_top) << 7) | ((0x1F if exp_top else 0) << 2) | exp_rest
        f32 = (sign << 31) | (exp << 23) | (frac << 19)
        lo = f32 | (f32 << 32)
        return lo, lo if q else 0
    return 0, 0


def _decode_immh_immb(immh: int, immb: int) -> tuple[int, int]:
    """Return (esize_bytes, shift_right_or_left_raw) from immh:immb."""
    if immh >= 8:
        return 8, (immh << 3) | immb
    if immh >= 4:
        return 4, (immh << 3) | immb
    if immh >= 2:
        return 2, (immh << 3) | immb
    return 1, (immh << 3) | immb


def _emit_insn(
    insn: Insn,
    mod_idx: int,
    prefix: str,
    img: ElfImage,
    fn_start: int,
    fn_end: int,
    export_global_map: dict[str, tuple[int, int]],
    all_fn_starts: set[int],
    local_targets: set[int],
) -> list[str]:
    op = insn.op
    a = insn.args
    out: list[str] = []
    base = f"{prefix}_m{mod_idx}_mem"

    def jump_to(target: int, is_call: bool = False) -> str:
        if not is_call and fn_start <= target < fn_end and target in local_targets:
            return f"goto L_{target:x};"
        if target in img.plt_map:
            sym = img.plt_map[target]
            if sym in export_global_map:
                m_t, a_t = export_global_map[sym]
                call = f"{prefix}_m{m_t}_fn_{a_t:x}(cpu);"
            elif sym in SHIM_SYMBOLS:
                call = f"lhdc_shim_{sym}(cpu);"
            else:
                call = f"abort(); /* unresolved PLT {sym} */"
            return call if is_call else f"{{ {call} return; }}"
        if target in all_fn_starts:
            call = f"{prefix}_m{mod_idx}_fn_{target:x}(cpu);"
            return call if is_call else f"{{ {call} return; }}"
        call = f"{prefix}_dispatch(cpu, (uint64_t)(uintptr_t)({base} + 0x{target:x}U));"
        return call if is_call else f"{{ {call} return; }}"

    # ---- Branches & System ----
    if op == "nop":
        return []
    if op == "b":
        return [jump_to(a["target"], is_call=False)]
    if op == "bl":
        return [jump_to(a["target"], is_call=True)]
    if op == "b.cond":
        cc = COND_TO_CC[a["cond"]]
        return [f"if (lhdc_cond(cpu, {cc})) {{ {jump_to(a['target'], is_call=False)} }}"]
    if op == "cbz":
        r = _reg_expr(a["rt"], a["bits"])
        return [f"if ({r} == 0) {{ {jump_to(a['target'], is_call=False)} }}"]
    if op == "cbnz":
        r = _reg_expr(a["rt"], a["bits"])
        return [f"if ({r} != 0) {{ {jump_to(a['target'], is_call=False)} }}"]
    if op == "tbz":
        r = _reg_expr(a["rt"], 64)
        return [f"if ((({r} >> {a['bit']}) & 1ULL) == 0) {{ {jump_to(a['target'], is_call=False)} }}"]
    if op == "tbnz":
        r = _reg_expr(a["rt"], 64)
        return [f"if ((({r} >> {a['bit']}) & 1ULL) != 0) {{ {jump_to(a['target'], is_call=False)} }}"]
    if op == "ret":
        return ["return;"]
    if op == "blr":
        return [f"{prefix}_dispatch(cpu, {_reg_expr(a['rn'], 64)});"]
    if op == "br":
        rn_expr = _reg_expr(a["rn"], 64)
        # Intra-function jump table check
        if local_targets:
            cases = " ".join(f"case 0x{t:x}U: goto L_{t:x};" for t in sorted(local_targets))
            return [
                f"{{ uint64_t _tgt = {rn_expr}; uintptr_t _off = (uintptr_t)_tgt - (uintptr_t){base}; "
                f"if (_off >= 0x{fn_start:x}U && _off < 0x{fn_end:x}U) {{ "
                f"switch ((uint32_t)_off) {{ {cases} default: break; }} }} "
                f"{prefix}_dispatch(cpu, _tgt); return; }}"
            ]
        return [f"{{ {prefix}_dispatch(cpu, {rn_expr}); return; }}"]
    if op == "mrs":
        sr = a["sysreg"]
        if sr == "tpidr_el0":
            return [_set_reg(a["rt"], 64, "(uint64_t)(uintptr_t)cpu->tls")]
        if sr == "fpcr":
            return [_set_reg(a["rt"], 64, "(uint64_t)cpu->fpcr")]
        if sr == "fpsr":
            return [_set_reg(a["rt"], 64, "(uint64_t)cpu->fpsr")]
        return [_set_reg(a["rt"], 64, "0ULL")]
    if op == "msr":
        sr = a["sysreg"]
        if sr == "fpcr":
            return [f"cpu->fpcr = {_reg_expr(a['rt'], 32)};"]
        if sr == "fpsr":
            return [f"cpu->fpsr = {_reg_expr(a['rt'], 32)};"]
        return []

    # ---- Data Processing Immediate ----
    if op in ("adr", "adrp"):
        return [_set_reg(a["rd"], 64, f"(uint64_t)(uintptr_t)({base} + 0x{a['target']:x}U)")]
    if op in ("add", "adds", "sub", "subs") and "imm" in a:
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits, is_sp=True)
        imm = _c_u64(a["imm"]) if bits == 64 else _c_u32(a["imm"])
        if op == "add":
            return [_set_reg(a["rd"], bits, f"{rn} + {imm}", is_sp=True)]
        if op == "sub":
            return [_set_reg(a["rd"], bits, f"{rn} - {imm}", is_sp=True)]
        if op == "adds":
            return [_set_reg(a["rd"], bits, f"lhdc_adds{bits}(cpu, {rn}, {imm}, 0)", is_sp=False)]
        if op == "subs":
            return [_set_reg(a["rd"], bits, f"lhdc_subs{bits}(cpu, {rn}, {imm})", is_sp=False)]
    if op in ("and", "orr", "eor", "ands") and "imm" in a:
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits, is_sp=False)
        imm = _c_u64(a["imm"]) if bits == 64 else _c_u32(a["imm"])
        c_op = {"and": "&", "orr": "|", "eor": "^", "ands": "&"}[op]
        if op == "ands":
            return [f"{{ uint{bits}_t _r = {rn} & {imm}; lhdc_set_nz{bits}(cpu, _r); {_set_reg(a['rd'], bits, '_r', is_sp=False)} }}"]
        return [_set_reg(a["rd"], bits, f"{rn} {c_op} {imm}", is_sp=True)]
    if op == "movz":
        bits = a["bits"]
        val = (a["imm"] << a["shift"])
        return [_set_reg(a["rd"], bits, _c_u64(val) if bits == 64 else _c_u32(val))]
    if op == "movn":
        bits = a["bits"]
        mask = 0xFFFFFFFFFFFFFFFF if bits == 64 else 0xFFFFFFFF
        val = (~(a["imm"] << a["shift"])) & mask
        return [_set_reg(a["rd"], bits, _c_u64(val) if bits == 64 else _c_u32(val))]
    if op == "movk":
        bits = a["bits"]
        sh = a["shift"]
        mask = (~(0xFFFF << sh)) & (0xFFFFFFFFFFFFFFFF if bits == 64 else 0xFFFFFFFF)
        c_mask = _c_u64(mask) if bits == 64 else _c_u32(mask)
        c_ins = _c_u64(a["imm"] << sh) if bits == 64 else _c_u32(a["imm"] << sh)
        cur = _reg_expr(a["rd"], bits)
        return [_set_reg(a["rd"], bits, f"({cur} & {c_mask}) | {c_ins}")]
    if op in ("sbfm", "bfm", "ubfm"):
        bits = a["bits"]
        immr, imms = a["immr"], a["imms"]
        rn = _reg_expr(a["rn"], bits)
        utype = f"uint{bits}_t"
        stype = f"int{bits}_t"
        mask = 0xFFFFFFFFFFFFFFFF if bits == 64 else 0xFFFFFFFF
        if op == "ubfm":
            if imms >= immr:
                width = imms - immr + 1
                wmask = ((1 << width) - 1) & mask
                return [_set_reg(a["rd"], bits, f"(({rn} >> {immr}) & 0x{wmask:x}ULL)")]
            else:
                sh = bits - immr
                width = imms + 1
                wmask = ((1 << width) - 1) & mask
                return [_set_reg(a["rd"], bits, f"(({rn} & 0x{wmask:x}ULL) << {sh})")]
        if op == "sbfm":
            if imms >= immr:
                width = imms - immr + 1
                top_shift = bits - width
                return [_set_reg(a["rd"], bits, f"({utype})((({stype})(({utype})({rn}) << ({bits - 1 - imms}))) >> {top_shift})")]
            else:
                sh = bits - immr
                width = imms + 1
                top_shift = bits - width
                return [_set_reg(a["rd"], bits, f"({utype})((({stype})(({utype})({rn}) << {top_shift})) >> {top_shift - sh})")]
        if op == "bfm":
            rd_cur = _reg_expr(a["rd"], bits)
            if imms >= immr:
                width = imms - immr + 1
                wmask = ((1 << width) - 1) & mask
                return [_set_reg(a["rd"], bits, f"({rd_cur} & ~0x{wmask:x}ULL) | (({rn} >> {immr}) & 0x{wmask:x}ULL)")]
            else:
                sh = bits - immr
                width = imms + 1
                wmask = (((1 << width) - 1) << sh) & mask
                smask = ((1 << width) - 1)
                return [_set_reg(a["rd"], bits, f"({rd_cur} & ~0x{wmask:x}ULL) | ((({rn} & 0x{smask:x}ULL) << {sh}))")]
    if op == "extr":
        bits = a["bits"]
        lsb = a["lsb"]
        rn = _reg_expr(a["rn"], bits)
        rm = _reg_expr(a["rm"], bits)
        if lsb == 0:
            return [_set_reg(a["rd"], bits, rm)]
        return [_set_reg(a["rd"], bits, f"({rm} >> {lsb}) | ({rn} << ({bits - lsb}))")]

    # ---- Data Processing Register ----
    if op in ("and", "bic", "orr", "orn", "eor", "eon", "ands", "bics") and "amt" in a:
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits)
        rm = _shift_expr(_reg_expr(a["rm"], bits), a["shift"], a["amt"], bits)
        inv = op in ("bic", "orn", "eon", "bics")
        rhs = f"(~({rm}))" if inv else rm
        c_op = {"and": "&", "bic": "&", "orr": "|", "orn": "|", "eor": "^", "eon": "^", "ands": "&", "bics": "&"}[op]
        if a["setflags"]:
            return [f"{{ uint{bits}_t _r = {rn} {c_op} {rhs}; lhdc_set_nz{bits}(cpu, _r); {_set_reg(a['rd'], bits, '_r')} }}"]
        return [_set_reg(a["rd"], bits, f"{rn} {c_op} {rhs}")]

    if op in ("add", "adds", "sub", "subs") and "shift" in a:
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits)
        rm = _shift_expr(_reg_expr(a["rm"], bits), a["shift"], a["amt"], bits)
        if op == "add":
            return [_set_reg(a["rd"], bits, f"{rn} + {rm}")]
        if op == "sub":
            return [_set_reg(a["rd"], bits, f"{rn} - {rm}")]
        if op == "adds":
            return [_set_reg(a["rd"], bits, f"lhdc_adds{bits}(cpu, {rn}, {rm}, 0)")]
        return [_set_reg(a["rd"], bits, f"lhdc_subs{bits}(cpu, {rn}, {rm})")]

    if op in ("add_ext", "adds_ext", "sub_ext", "subs_ext"):
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits, is_sp=True)
        rm = _extend_expr(a["rm"], a["option"], a["amt"], bits)
        if op == "add_ext":
            return [_set_reg(a["rd"], bits, f"{rn} + {rm}", is_sp=True)]
        if op == "sub_ext":
            return [_set_reg(a["rd"], bits, f"{rn} - {rm}", is_sp=True)]
        if op == "adds_ext":
            return [_set_reg(a["rd"], bits, f"lhdc_adds{bits}(cpu, {rn}, {rm}, 0)", is_sp=False)]
        return [_set_reg(a["rd"], bits, f"lhdc_subs{bits}(cpu, {rn}, {rm})", is_sp=False)]

    if op in ("adc", "adcs", "sbc", "sbcs"):
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits)
        rm = _reg_expr(a["rm"], bits)
        if op == "adc":
            return [_set_reg(a["rd"], bits, f"{rn} + {rm} + cpu->c")]
        if op == "sbc":
            return [_set_reg(a["rd"], bits, f"{rn} + ~{rm} + cpu->c")]
        if op == "adcs":
            return [_set_reg(a["rd"], bits, f"lhdc_adds{bits}(cpu, {rn}, {rm}, cpu->c)")]
        return [_set_reg(a["rd"], bits, f"lhdc_sbcs{bits}(cpu, {rn}, {rm})")]

    if op in ("ccmp", "ccmn"):
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits)
        op2 = _c_u64(a["rm_or_imm"]) if (a["is_imm"] and bits == 64) else (
            _c_u32(a["rm_or_imm"]) if a["is_imm"] else _reg_expr(a["rm_or_imm"], bits)
        )
        cc = COND_TO_CC[a["cond"]]
        nzcv = a["nzcv"]
        fn_call = f"lhdc_subs{bits}(cpu, {rn}, {op2})" if op == "ccmp" else f"lhdc_adds{bits}(cpu, {rn}, {op2}, 0)"
        return [
            f"if (lhdc_cond(cpu, {cc})) {{ (void){fn_call}; }} "
            f"else {{ cpu->n = ({nzcv} >> 3) & 1; cpu->z = ({nzcv} >> 2) & 1; cpu->c = ({nzcv} >> 1) & 1; cpu->v_flag = {nzcv} & 1; }}"
        ]

    if op in ("csel", "csinc", "csinv", "csneg"):
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits)
        rm = _reg_expr(a["rm"], bits)
        cc = COND_TO_CC[a["cond"]]
        f_expr = {"csel": rm, "csinc": f"({rm} + 1)", "csinv": f"(~{rm})", "csneg": f"(0 - {rm})"}[op]
        return [_set_reg(a["rd"], bits, f"lhdc_cond(cpu, {cc}) ? {rn} : {f_expr}")]

    if op in ("udiv", "sdiv", "lslv", "lsrv", "asrv", "rorv"):
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits)
        rm = _reg_expr(a["rm"], bits)
        shmask = 63 if bits == 64 else 31
        if op == "udiv":
            return [_set_reg(a["rd"], bits, f"({rm} ? ({rn} / {rm}) : 0)")]
        if op == "sdiv":
            return [_set_reg(a["rd"], bits, f"({rm} ? (uint{bits}_t)((int{bits}_t){rn} / (int{bits}_t){rm}) : 0)")]
        if op == "lslv":
            return [_set_reg(a["rd"], bits, f"({rn} << ({rm} & {shmask}))")]
        if op == "lsrv":
            return [_set_reg(a["rd"], bits, f"({rn} >> ({rm} & {shmask}))")]
        if op == "asrv":
            return [_set_reg(a["rd"], bits, f"(uint{bits}_t)((int{bits}_t){rn} >> ({rm} & {shmask}))")]
        return [_set_reg(a["rd"], bits, f"lhdc_ror{bits}({rn}, {rm})")]

    if op in ("rbit", "rev", "rev32", "rev16", "clz"):
        bits = a["bits"]
        rn = _reg_expr(a["rn"], bits)
        if op == "rbit":
            return [_set_reg(a["rd"], bits, f"lhdc_rbit{bits}({rn})")]
        if op == "rev":
            return [_set_reg(a["rd"], bits, f"lhdc_bswap{bits}({rn})")]
        if op == "rev32":
            return [_set_reg(a["rd"], 64, f"((uint64_t)lhdc_bswap32((uint32_t)({rn} >> 32)) << 32) | lhdc_bswap32((uint32_t){rn})")]
        if op == "clz":
            return [_set_reg(a["rd"], bits, f"lhdc_clz{bits}({rn})")]
        return [_set_reg(a["rd"], bits, rn)]  # rev16 unused

    if op in ("madd", "msub"):
        bits = a["bits"]
        rn, rm, ra = _reg_expr(a["rn"], bits), _reg_expr(a["rm"], bits), _reg_expr(a["ra"], bits)
        expr = f"({ra} + ({rn} * {rm}))" if op == "madd" else f"({ra} - ({rn} * {rm}))"
        return [_set_reg(a["rd"], bits, expr)]
    if op in ("smaddl", "smsubl"):
        rn, rm, ra = _reg_expr(a["rn"], 32), _reg_expr(a["rm"], 32), _reg_expr(a["ra"], 64)
        prod = f"((int64_t)(int32_t){rn} * (int64_t)(int32_t){rm})"
        expr = f"((uint64_t)((int64_t){ra} + {prod}))" if op == "smaddl" else f"((uint64_t)((int64_t){ra} - {prod}))"
        return [_set_reg(a["rd"], 64, expr)]
    if op in ("umaddl", "umsubl"):
        rn, rm, ra = _reg_expr(a["rn"], 32), _reg_expr(a["rm"], 32), _reg_expr(a["ra"], 64)
        prod = f"((uint64_t){rn} * (uint64_t){rm})"
        expr = f"({ra} + {prod})" if op == "umaddl" else f"({ra} - {prod})"
        return [_set_reg(a["rd"], 64, expr)]
    if op == "smulh":
        return [_set_reg(a["rd"], 64, f"(uint64_t)lhdc_smulh((int64_t){_reg_expr(a['rn'], 64)}, (int64_t){_reg_expr(a['rm'], 64)})")]
    if op == "umulh":
        return [_set_reg(a["rd"], 64, f"lhdc_umulh({_reg_expr(a['rn'], 64)}, {_reg_expr(a['rm'], 64)})")]

    # ---- Loads & Stores ----
    if op == "ldr_lit":
        taddr = f"(uint64_t)(uintptr_t)({base} + 0x{a['target']:x}U)"
        if a["v"] == 0:
            return [_set_reg(a["rt"], a["bits"], f"lhdc_ld{a['bits']}({taddr})")]
        if a["bits"] == 32:
            return [f"lhdc_set_s32_vec(cpu, {a['rt']}, lhdc_ld32({taddr}));"]
        if a["bits"] == 64:
            return [f"lhdc_set_d64_vec(cpu, {a['rt']}, lhdc_ld64({taddr}));"]
        return [f"cpu->v[{a['rt']}] = lhdc_ld128({taddr});"]
    if op == "ldrsw_lit":
        taddr = f"(uint64_t)(uintptr_t)({base} + 0x{a['target']:x}U)"
        return [_set_reg(a["rt"], 64, f"(uint64_t)(int64_t)(int32_t)lhdc_ld32({taddr})")]

    if op in ("ldp", "stp", "ldpsw"):
        rn_addr = _reg_expr(a["rn"], 64, is_sp=True)
        imm = a["imm"]
        mode = a["mode"]
        addr_expr = f"({rn_addr} + (int64_t){imm})" if mode != "post" else rn_addr
        step_bytes = 4 if op == "ldpsw" else (a["bits"] // 8)
        lines = [f"{{ uint64_t _a = {addr_expr};"]
        if op == "ldpsw":
            lines.append(_set_reg(a["rt"], 64, "(uint64_t)(int64_t)(int32_t)lhdc_ld32(_a)"))
            lines.append(_set_reg(a["rt2"], 64, "(uint64_t)(int64_t)(int32_t)lhdc_ld32(_a + 4)"))
        elif op == "ldp":
            if a["v"] == 0:
                lines.append(_set_reg(a["rt"], a["bits"], f"lhdc_ld{a['bits']}(_a)"))
                lines.append(_set_reg(a["rt2"], a["bits"], f"lhdc_ld{a['bits']}(_a + {step_bytes})"))
            elif a["bits"] == 32:
                lines.append(f"lhdc_set_s32_vec(cpu, {a['rt']}, lhdc_ld32(_a));")
                lines.append(f"lhdc_set_s32_vec(cpu, {a['rt2']}, lhdc_ld32(_a + 4));")
            elif a["bits"] == 64:
                lines.append(f"lhdc_set_d64_vec(cpu, {a['rt']}, lhdc_ld64(_a));")
                lines.append(f"lhdc_set_d64_vec(cpu, {a['rt2']}, lhdc_ld64(_a + 8));")
            else:
                lines.append(f"cpu->v[{a['rt']}] = lhdc_ld128(_a);")
                lines.append(f"cpu->v[{a['rt2']}] = lhdc_ld128(_a + 16);")
        else:  # stp
            if a["v"] == 0:
                lines.append(f"lhdc_st{a['bits']}(_a, {_reg_expr(a['rt'], a['bits'])});")
                lines.append(f"lhdc_st{a['bits']}(_a + {step_bytes}, {_reg_expr(a['rt2'], a['bits'])});")
            elif a["bits"] == 32:
                lines.append(f"lhdc_st32(_a, cpu->v[{a['rt']}].u32[0]);")
                lines.append(f"lhdc_st32(_a + 4, cpu->v[{a['rt2']}].u32[0]);")
            elif a["bits"] == 64:
                lines.append(f"lhdc_st64(_a, cpu->v[{a['rt']}].u64[0]);")
                lines.append(f"lhdc_st64(_a + 8, cpu->v[{a['rt2']}].u64[0]);")
            else:
                lines.append(f"lhdc_st128(_a, cpu->v[{a['rt']}]);")
                lines.append(f"lhdc_st128(_a + 16, cpu->v[{a['rt2']}]);")
        if mode == "pre":
            lines.append(_set_reg(a["rn"], 64, "_a", is_sp=True))
        elif mode == "post":
            lines.append(_set_reg(a["rn"], 64, f"(_a + (int64_t){imm})", is_sp=True))
        lines.append("}")
        return [" ".join(lines)]

    if op in ("ls_imm", "ls_reg"):
        v, size, opc, rt, rn = a["v"], a["size"], a["opc"], a["rt"], a["rn"]
        rn_addr = _reg_expr(rn, 64, is_sp=True)
        if op == "ls_imm":
            mode = a["mode"]
            imm = a["imm"]
            addr_expr = f"({rn_addr} + (int64_t){imm})" if mode != "post" else rn_addr
        else:
            mode = "offset"
            imm = 0
            esize_bytes = 16 if (v == 1 and opc >= 2) else (1 << size)
            sh = (esize_bytes.bit_length() - 1) if a["s"] else 0
            off_expr = _extend_expr(a["rm"], a["option"], sh, 64)
            addr_expr = f"({rn_addr} + {off_expr})"

        lines = [f"{{ uint64_t _a = {addr_expr};"]
        if v == 0:
            ebits = 8 << size
            if opc == 0:  # store
                lines.append(f"lhdc_st{ebits}(_a, (uint{ebits}_t){_reg_expr(rt, 64 if ebits == 64 else 32)});")
            elif opc == 1:  # unsigned load
                lines.append(_set_reg(rt, 64 if ebits == 64 else 32, f"lhdc_ld{ebits}(_a)"))
            else:  # signed load (opc 2 -> 64-bit, opc 3 -> 32-bit)
                dst_bits = 64 if opc == 2 else 32
                lines.append(_set_reg(rt, dst_bits, f"(uint{dst_bits}_t)(int{dst_bits}_t)(int{ebits}_t)lhdc_ld{ebits}(_a)"))
        else:
            is_load = (opc & 1) == 1
            ebits = 128 if opc >= 2 else (8 << size)
            if is_load:
                if ebits == 8:
                    lines.append(f"cpu->v[{rt}].u64[0] = (uint64_t)lhdc_ld8(_a); cpu->v[{rt}].u64[1] = 0;")
                elif ebits == 16:
                    lines.append(f"cpu->v[{rt}].u64[0] = (uint64_t)lhdc_ld16(_a); cpu->v[{rt}].u64[1] = 0;")
                elif ebits == 32:
                    lines.append(f"lhdc_set_s32_vec(cpu, {rt}, lhdc_ld32(_a));")
                elif ebits == 64:
                    lines.append(f"lhdc_set_d64_vec(cpu, {rt}, lhdc_ld64(_a));")
                else:
                    lines.append(f"cpu->v[{rt}] = lhdc_ld128(_a);")
            else:
                if ebits == 8:
                    lines.append(f"lhdc_st8(_a, cpu->v[{rt}].u8[0]);")
                elif ebits == 16:
                    lines.append(f"lhdc_st16(_a, cpu->v[{rt}].u16[0]);")
                elif ebits == 32:
                    lines.append(f"lhdc_st32(_a, cpu->v[{rt}].u32[0]);")
                elif ebits == 64:
                    lines.append(f"lhdc_st64(_a, cpu->v[{rt}].u64[0]);")
                else:
                    lines.append(f"lhdc_st128(_a, cpu->v[{rt}]);")
        if mode == "pre":
            lines.append(_set_reg(rn, 64, "_a", is_sp=True))
        elif mode == "post":
            lines.append(_set_reg(rn, 64, f"(_a + (int64_t){imm})", is_sp=True))
        lines.append("}")
        return [" ".join(lines)]

    if op in ("ld1_multi", "st1_multi", "ldn", "stn"):
        is_load = op.startswith("ld")
        nregs = a["nregs"]
        q = a["q"]
        size = a["size"]
        reg_bytes = 16 if q else 8
        total_bytes = reg_bytes * nregs
        rt = a["rt"]
        rn = a["rn"]
        lines = [f"{{ uint64_t _a = {_reg_expr(rn, 64, is_sp=True)};"]
        if not a["interleaved"]:
            for i in range(nregs):
                r = (rt + i) & 31
                if is_load:
                    if q:
                        lines.append(f"cpu->v[{r}] = lhdc_ld128(_a + {i * 16});")
                    else:
                        lines.append(f"lhdc_set_d64_vec(cpu, {r}, lhdc_ld64(_a + {i * 8}));")
                else:
                    if q:
                        lines.append(f"lhdc_st128(_a + {i * 16}, cpu->v[{r}]);")
                    else:
                        lines.append(f"lhdc_st64(_a + {i * 8}, cpu->v[{r}].u64[0]);")
        else:
            ebytes = 1 << size
            lanes = reg_bytes // ebytes
            utype = f"u{ebytes * 8}"
            ld_fn = f"lhdc_ld{ebytes * 8}"
            st_fn = f"lhdc_st{ebytes * 8}"
            if is_load:
                for i in range(nregs):
                    lines.append(f"cpu->v[{(rt + i) & 31}].u64[0] = 0; cpu->v[{(rt + i) & 31}].u64[1] = 0;")
                for l in range(lanes):
                    for i in range(nregs):
                        off = (l * nregs + i) * ebytes
                        lines.append(f"cpu->v[{(rt + i) & 31}].{utype}[{l}] = {ld_fn}(_a + {off});")
            else:
                for l in range(lanes):
                    for i in range(nregs):
                        off = (l * nregs + i) * ebytes
                        lines.append(f"{st_fn}(_a + {off}, cpu->v[{(rt + i) & 31}].{utype}[{l}]);")
        if a["is_post"]:
            rm = a["rm"]
            inc = str(total_bytes) if rm == 31 else _reg_expr(rm, 64)
            lines.append(_set_reg(rn, 64, f"(_a + {inc})", is_sp=True))
        lines.append("}")
        return [" ".join(lines)]

    if op == "ld1r":
        ebits = 8 << a["size"]
        ebytes = ebits // 8
        lanes = (16 if a["q"] else 8) // ebytes
        utype = f"u{ebits}"
        rt = a["rt"]
        rn = a["rn"]
        lines = [f"{{ uint64_t _a = {_reg_expr(rn, 64, is_sp=True)}; uint{ebits}_t _v = lhdc_ld{ebits}(_a);"]
        lines.append(f"cpu->v[{rt}].u64[0] = 0; cpu->v[{rt}].u64[1] = 0;")
        for l in range(lanes):
            lines.append(f"cpu->v[{rt}].{utype}[{l}] = _v;")
        if a["is_post"]:
            rm = a["rm"]
            inc = str(ebytes) if rm == 31 else _reg_expr(rm, 64)
            lines.append(_set_reg(rn, 64, f"(_a + {inc})", is_sp=True))
        lines.append("}")
        return [" ".join(lines)]

    if op in ("ld1_lane", "st1_lane"):
        ebits = 8 << a["esize"]
        ebytes = ebits // 8
        utype = f"u{ebits}"
        rt, rn, lane = a["rt"], a["rn"], a["lane"]
        lines = [f"{{ uint64_t _a = {_reg_expr(rn, 64, is_sp=True)};"]
        if op == "ld1_lane":
            lines.append(f"cpu->v[{rt}].{utype}[{lane}] = lhdc_ld{ebits}(_a);")
        else:
            lines.append(f"lhdc_st{ebits}(_a, cpu->v[{rt}].{utype}[{lane}]);")
        if a["is_post"]:
            rm = a["rm"]
            inc = str(ebytes) if rm == 31 else _reg_expr(rm, 64)
            lines.append(_set_reg(rn, 64, f"(_a + {inc})", is_sp=True))
        lines.append("}")
        return [" ".join(lines)]

    # ---- Scalar FP ----
    if op == "fmov_imm":
        if a["fbits"] == 32:
            return [f"lhdc_set_f32(cpu, {a['rd']}, lhdc_u32_to_f32({_c_u32(a['raw_bits'])}));"]
        return [f"lhdc_set_f64(cpu, {a['rd']}, lhdc_u64_to_f64({_c_u64(a['raw_bits'])}));"]
    if op == "fmov_reg":
        if a["fbits"] == 32:
            return [f"lhdc_set_s32_vec(cpu, {a['rd']}, cpu->v[{a['rn']}].u32[0]);"]
        return [f"lhdc_set_d64_vec(cpu, {a['rd']}, cpu->v[{a['rn']}].u64[0]);"]
    if op == "fmov_g2f":
        if a["fbits"] == 32:
            return [f"lhdc_set_s32_vec(cpu, {a['rd']}, {_reg_expr(a['rn'], 32)});"]
        return [f"lhdc_set_d64_vec(cpu, {a['rd']}, {_reg_expr(a['rn'], 64)});"]
    if op == "fmov_f2g":
        if a["fbits"] == 32:
            return [_set_reg(a["rd"], 32, f"cpu->v[{a['rn']}].u32[0]")]
        return [_set_reg(a["rd"], 64, f"cpu->v[{a['rn']}].u64[0]")]
    if op == "fcvt":
        if a["src_bits"] == 32 and a["dst_bits"] == 64:
            return [f"lhdc_set_f64(cpu, {a['rd']}, (double)cpu->v[{a['rn']}].f32[0]);"]
        if a["src_bits"] == 64 and a["dst_bits"] == 32:
            return [f"lhdc_set_f32(cpu, {a['rd']}, (float)cpu->v[{a['rn']}].f64[0]);"]
    if op in ("fabs", "fneg", "fsqrt", "frintn", "frintp", "frintm", "frintz", "frinta"):
        fb = a["fbits"]
        facc = "f32[0]" if fb == 32 else "f64[0]"
        sfx = "f" if fb == 32 else ""
        fn_map = {
            "fabs": f"fabs{sfx}", "fneg": "-", "fsqrt": f"sqrt{sfx}",
            "frintn": f"nearbyint{sfx}", "frintp": f"ceil{sfx}",
            "frintm": f"floor{sfx}", "frintz": f"trunc{sfx}", "frinta": f"round{sfx}",
        }
        src = f"cpu->v[{a['rn']}].{facc}"
        expr = f"(-{src})" if op == "fneg" else f"{fn_map[op]}({src})"
        return [f"lhdc_set_f{fb}(cpu, {a['rd']}, {expr});"]
    if op in ("fmul", "fdiv", "fadd", "fsub", "fmax", "fmin", "fmaxnm", "fminnm", "fnmul"):
        fb = a["fbits"]
        facc = "f32[0]" if fb == 32 else "f64[0]"
        sfx = "f" if fb == 32 else ""
        s1, s2 = f"cpu->v[{a['rn']}].{facc}", f"cpu->v[{a['rm']}].{facc}"
        if op in ("fmul", "fdiv", "fadd", "fsub"):
            c_op = {"fmul": "*", "fdiv": "/", "fadd": "+", "fsub": "-"}[op]
            expr = f"({s1} {c_op} {s2})"
        elif op == "fnmul":
            expr = f"(-({s1} * {s2}))"
        elif op in ("fmaxnm", "fminnm"):
            expr = f"fmax{sfx}({s1}, {s2})" if op == "fmaxnm" else f"fmin{sfx}({s1}, {s2})"
        else:  # fmax / fmin (propagate NaN)
            cmp_op = ">" if op == "fmax" else "<"
            expr = f"((isnan({s1}) || isnan({s2})) ? ({s1} + {s2}) : (({s1} {cmp_op} {s2}) ? {s1} : {s2}))"
        return [f"lhdc_set_f{fb}(cpu, {a['rd']}, {expr});"]
    if op in ("fmadd", "fmsub", "fnmadd", "fnmsub"):
        fb = a["fbits"]
        facc = "f32[0]" if fb == 32 else "f64[0]"
        sfx = "f" if fb == 32 else ""
        s1, s2, s3 = f"cpu->v[{a['rn']}].{facc}", f"cpu->v[{a['rm']}].{facc}", f"cpu->v[{a['ra']}].{facc}"
        expr = {
            "fmadd":  f"fma{sfx}({s1}, {s2}, {s3})",
            "fmsub":  f"fma{sfx}(-{s1}, {s2}, {s3})",
            "fnmadd": f"fma{sfx}(-{s1}, {s2}, -{s3})",
            "fnmsub": f"fma{sfx}({s1}, {s2}, -{s3})",
        }[op]
        return [f"lhdc_set_f{fb}(cpu, {a['rd']}, {expr});"]
    if op == "fcmp":
        fb = a["fbits"]
        facc = "f32[0]" if fb == 32 else "f64[0]"
        s2 = ("0.0f" if fb == 32 else "0.0") if a["zero"] else f"cpu->v[{a['rm']}].{facc}"
        return [f"lhdc_fcmp{fb}(cpu, cpu->v[{a['rn']}].{facc}, {s2});"]
    if op == "fccmp":
        fb = a["fbits"]
        facc = "f32[0]" if fb == 32 else "f64[0]"
        cc = COND_TO_CC[a["cond"]]
        nzcv = a["nzcv"]
        return [
            f"if (lhdc_cond(cpu, {cc})) {{ lhdc_fcmp{fb}(cpu, cpu->v[{a['rn']}].{facc}, cpu->v[{a['rm']}].{facc}); }} "
            f"else {{ cpu->n = ({nzcv} >> 3) & 1; cpu->z = ({nzcv} >> 2) & 1; cpu->c = ({nzcv} >> 1) & 1; cpu->v_flag = {nzcv} & 1; }}"
        ]
    if op == "fcsel":
        fb = a["fbits"]
        facc = "f32[0]" if fb == 32 else "f64[0]"
        cc = COND_TO_CC[a["cond"]]
        return [f"lhdc_set_f{fb}(cpu, {a['rd']}, lhdc_cond(cpu, {cc}) ? cpu->v[{a['rn']}].{facc} : cpu->v[{a['rm']}].{facc});"]
    if op in ("scvtf", "ucvtf"):
        gb, fb = a["gbits"], a["fbits"]
        cast_t = f"int{gb}_t" if op == "scvtf" else f"uint{gb}_t"
        f_t = "float" if fb == 32 else "double"
        return [f"lhdc_set_f{fb}(cpu, {a['rd']}, ({f_t})({cast_t}){_reg_expr(a['rn'], gb)});"]
    if op in ("fcvtzs", "fcvtzu", "fcvtms", "fcvtps", "fcvtas", "fcvtns", "fcvtmu", "fcvtpu", "fcvtau", "fcvtnu"):
        gb, fb = a["gbits"], a["fbits"]
        facc = "f32[0]" if fb == 32 else "f64[0]"
        sfx = "f" if fb == 32 else ""
        src = f"cpu->v[{a['rn']}].{facc}"
        if op.endswith("ms"):
            src = f"floor{sfx}({src})"
        elif op.endswith("ps"):
            src = f"ceil{sfx}({src})"
        elif op.endswith("as"):
            src = f"round{sfx}({src})"
        elif op.endswith("ns"):
            src = f"nearbyint{sfx}({src})"
        is_signed = op.endswith("s")
        conv = f"lhdc_f{fb}_to_{'s' if is_signed else 'u'}{gb}({src})"
        return [_set_reg(a["rd"], gb, conv)]
    if op in ("fcvtzs_fix", "fcvtzu_fix"):
        gb, fb, scale = a["gbits"], a["fbits"], a["scale"]
        facc = "f32[0]" if fb == 32 else "f64[0]"
        ft = "float" if fb == 32 else "double"
        src = f"(cpu->v[{a['rn']}].{facc} * ({ft})(1ULL << {scale}))"
        conv = f"lhdc_f{fb}_to_{'s' if op == 'fcvtzs_fix' else 'u'}{gb}({src})"
        return [_set_reg(a["rd"], gb, conv)]
    if op in ("scvtf_fix", "ucvtf_fix"):
        gb, fb, scale = a["gbits"], a["fbits"], a["scale"]
        cast_t = f"int{gb}_t" if op == "scvtf_fix" else f"uint{gb}_t"
        ft = "float" if fb == 32 else "double"
        return [f"lhdc_set_f{fb}(cpu, {a['rd']}, (({ft})({cast_t}){_reg_expr(a['rn'], gb)}) / ({ft})(1ULL << {scale}));"]

    # ---- AdvSIMD (NEON) ----
    if op == "simd_mod_imm":
        op_m, cmode, imm8, q, rd = a["op_m"], a["cmode"], a["imm8"], a["q"], a["rd"]
        if op_m == 1 and cmode == 15:
            # FMOV 64-bit double vector imm (2x f64 when Q=1)
            d64 = decode_fp_imm8(imm8, True)
            return [f"cpu->v[{rd}].u64[0] = {_c_u64(d64)}; cpu->v[{rd}].u64[1] = {_c_u64(d64 if q else 0)};"]
        if op_m == 1 and cmode == 14:
            # MOVI 64-bit byte-expanded immediate (NOT inverted!)
            lo = 0
            for b in range(8):
                if (imm8 >> b) & 1:
                    lo |= 0xFF << (b * 8)
            return [f"cpu->v[{rd}].u64[0] = {_c_u64(lo)}; cpu->v[{rd}].u64[1] = {_c_u64(lo if q else 0)};"]
        if op_m == 0 and cmode == 15:
            # FMOV 32-bit float vector imm
            f32 = decode_fp_imm8(imm8, False)
            lo = f32 | (f32 << 32)
            return [f"cpu->v[{rd}].u64[0] = {_c_u64(lo)}; cpu->v[{rd}].u64[1] = {_c_u64(lo if q else 0)};"]
        is_orr_bic = (cmode in (1, 3, 5, 7, 9, 11))
        lo, hi = _emit_movi_const(cmode & ~1 if is_orr_bic else cmode, imm8, q)
        if op_m == 1:
            lo = (~lo) & 0xFFFFFFFFFFFFFFFF
            hi = ((~hi) & 0xFFFFFFFFFFFFFFFF) if q else 0
        if is_orr_bic:
            if op_m == 0:  # ORR imm
                return [
                    f"cpu->v[{rd}].u64[0] |= {_c_u64(lo)}; "
                    f"cpu->v[{rd}].u64[1] = {f'(cpu->v[{rd}].u64[1] | {_c_u64(hi)})' if q else '0ULL'};"
                ]
            else:  # BIC imm
                return [
                    f"cpu->v[{rd}].u64[0] &= {_c_u64(lo)}; "
                    f"cpu->v[{rd}].u64[1] = {f'(cpu->v[{rd}].u64[1] & {_c_u64(hi)})' if q else '0ULL'};"
                ]
        return [f"cpu->v[{rd}].u64[0] = {_c_u64(lo)}; cpu->v[{rd}].u64[1] = {_c_u64(hi)};"]

    if op in ("dup_elem", "dup_scalar", "dup_gen", "ins_gen", "umov", "ins_elem"):
        imm5 = a["imm5"]
        tz = (imm5 & -imm5).bit_length() - 1
        ebits = 8 << tz
        utype = f"u{ebits}"
        idx = imm5 >> (tz + 1)
        if op == "dup_scalar":
            return [f"cpu->v[{a['rd']}].u64[0] = (uint64_t)cpu->v[{a['rn']}].{utype}[{idx}]; cpu->v[{a['rd']}].u64[1] = 0;"]
        if op == "dup_elem":
            lanes = (128 if a["q"] else 64) // ebits
            lines = [f"{{ uint{ebits}_t _v = cpu->v[{a['rn']}].{utype}[{idx}]; cpu->v[{a['rd']}].u64[0] = 0; cpu->v[{a['rd']}].u64[1] = 0;"]
            for l in range(lanes):
                lines.append(f"cpu->v[{a['rd']}].{utype}[{l}] = _v;")
            lines.append("}")
            return [" ".join(lines)]
        if op == "dup_gen":
            lanes = (128 if a["q"] else 64) // ebits
            lines = [f"{{ uint{ebits}_t _v = (uint{ebits}_t){_reg_expr(a['rn'], 64 if ebits == 64 else 32)}; cpu->v[{a['rd']}].u64[0] = 0; cpu->v[{a['rd']}].u64[1] = 0;"]
            for l in range(lanes):
                lines.append(f"cpu->v[{a['rd']}].{utype}[{l}] = _v;")
            lines.append("}")
            return [" ".join(lines)]
        if op == "ins_gen":
            return [f"cpu->v[{a['rd']}].{utype}[{idx}] = (uint{ebits}_t){_reg_expr(a['rn'], 64 if ebits == 64 else 32)};"]
        if op == "umov":
            return [_set_reg(a["rd"], 64 if ebits == 64 else 32, f"cpu->v[{a['rn']}].{utype}[{idx}]")]
        if op == "ins_elem":
            src_idx = a["imm4"] >> tz
            return [f"cpu->v[{a['rd']}].{utype}[{idx}] = cpu->v[{a['rn']}].{utype}[{src_idx}];"]

    if op == "ext":
        total = 16 if a["q"] else 8
        imm4 = a["imm4"]
        lines = ["{ lhdc_vreg_t _t = {{0}};"]
        for i in range(total):
            si = i + imm4
            if si < total:
                lines.append(f"_t.u8[{i}] = cpu->v[{a['rn']}].u8[{si}];")
            else:
                lines.append(f"_t.u8[{i}] = cpu->v[{a['rm']}].u8[{si - total}];")
        lines.append(f"cpu->v[{a['rd']}] = _t; }}")
        return [" ".join(lines)]

    if op in ("zip1", "zip2", "uzp1", "uzp2", "trn1", "trn2"):
        ebits = 8 << a["size"]
        utype = f"u{ebits}"
        lanes = (128 if a["q"] else 64) // ebits
        lines = ["{ lhdc_vreg_t _t = {{0}};"]
        if op == "zip1":
            for i in range(lanes // 2):
                lines.append(f"_t.{utype}[{2*i}] = cpu->v[{a['rn']}].{utype}[{i}]; _t.{utype}[{2*i+1}] = cpu->v[{a['rm']}].{utype}[{i}];")
        elif op == "zip2":
            h = lanes // 2
            for i in range(h):
                lines.append(f"_t.{utype}[{2*i}] = cpu->v[{a['rn']}].{utype}[{h+i}]; _t.{utype}[{2*i+1}] = cpu->v[{a['rm']}].{utype}[{h+i}];")
        elif op in ("uzp1", "uzp2"):
            off = 1 if op == "uzp2" else 0
            h = lanes // 2
            for i in range(h):
                lines.append(f"_t.{utype}[{i}] = cpu->v[{a['rn']}].{utype}[{2*i+off}]; _t.{utype}[{h+i}] = cpu->v[{a['rm']}].{utype}[{2*i+off}];")
        elif op in ("trn1", "trn2"):
            off = 1 if op == "trn2" else 0
            for i in range(0, lanes, 2):
                lines.append(f"_t.{utype}[{i}] = cpu->v[{a['rn']}].{utype}[{i+off}]; _t.{utype}[{i+1}] = cpu->v[{a['rm']}].{utype}[{i+off}];")
        lines.append(f"cpu->v[{a['rd']}] = _t; }}")
        return [" ".join(lines)]

    if op == "simd_across":
        ebits = 8 << a["size"]
        lanes = (128 if a["q"] else 64) // ebits
        utype = f"u{ebits}"
        stype = f"s{ebits}"
        opc, u = a["opcode"], a["u"]
        rd, rn = a["rd"], a["rn"]
        if opc == 0x1B and u == 0:  # addv
            terms = " + ".join(f"(uint{ebits}_t)cpu->v[{rn}].{utype}[{i}]" for i in range(lanes))
            return [f"{{ uint{ebits}_t _s = (uint{ebits}_t)({terms}); cpu->v[{rd}].u64[0] = 0; cpu->v[{rd}].u64[1] = 0; cpu->v[{rd}].{utype}[0] = _s; }}"]
        if opc in (0x0A, 0x1A):  # smaxv / umaxv / sminv / uminv
            is_min = opc == 0x1A
            t = stype if u == 0 else utype
            ct = f"int{ebits}_t" if u == 0 else f"uint{ebits}_t"
            cmp_op = "<" if is_min else ">"
            lines = [f"{{ {ct} _m = cpu->v[{rn}].{t}[0];"]
            for i in range(1, lanes):
                lines.append(f"if (cpu->v[{rn}].{t}[{i}] {cmp_op} _m) _m = cpu->v[{rn}].{t}[{i}];")
            lines.append(f"cpu->v[{rd}].u64[0] = 0; cpu->v[{rd}].u64[1] = 0; cpu->v[{rd}].{t}[0] = _m; }}")
            return [" ".join(lines)]

    if op == "simd_scalar_pair":
        # addp d0, v0.2d (u=0, size=3, opcode=0x1B)
        if a["opcode"] == 0x1B and a["size"] == 3 and a["u"] == 0:
            return [f"lhdc_set_d64_vec(cpu, {a['rd']}, cpu->v[{a['rn']}].u64[0] + cpu->v[{a['rn']}].u64[1]);"]

    if op == "simd_shift_imm":
        esize_bytes, raw_sh = _decode_immh_immb(a["immh"], a["immb"])
        ebits = esize_bytes * 8
        lanes = 1 if a["scalar"] else ((128 if a["q"] else 64) // ebits)
        opc, u = a["opcode"], a["u"]
        rd, rn = a["rd"], a["rn"]
        utype, stype = f"u{ebits}", f"s{ebits}"
        # shl (u=0, opc=0x0A), sshr (u=0, opc=0x00), ushr (u=1, opc=0x00),
        # ssra (u=0, opc=0x02), usra (u=1, opc=0x02), shrn/shrn2 (u=0, opc=0x10)
        if opc == 0x0A and u == 0:  # shl
            sh = raw_sh - ebits
            lines = ["{ lhdc_vreg_t _t = {{0}};"]
            for l in range(lanes):
                lines.append(f"_t.{utype}[{l}] = (uint{ebits}_t)(cpu->v[{rn}].{utype}[{l}] << {sh});")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc in (0x00, 0x02):  # sshr / ushr / ssra / usra
            sh = (2 * ebits) - raw_sh
            t = utype if u else stype
            ct = f"uint{ebits}_t" if u else f"int{ebits}_t"
            is_acc = opc == 0x02
            lines = ["{ lhdc_vreg_t _t = {{0}};"]
            for l in range(lanes):
                shifted = f"({ct})(cpu->v[{rn}].{t}[{l}] >> {sh})" if sh < ebits else (f"0" if u else f"((cpu->v[{rn}].{t}[{l}] < 0) ? -1 : 0)")
                if is_acc:
                    lines.append(f"_t.{t}[{l}] = ({ct})(cpu->v[{rd}].{t}[{l}] + {shifted});")
                else:
                    lines.append(f"_t.{t}[{l}] = {shifted};")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x10 and u == 0:  # shrn / shrn2
            # source elements are 2*ebits, dest elements are ebits
            sh = (2 * ebits) - raw_sh
            src_lanes = 64 // ebits
            dst_utype = f"u{ebits}"
            src_utype = f"u{ebits * 2}"
            off = src_lanes if a["q"] else 0
            lines = [f"{{ lhdc_vreg_t _t = cpu->v[{rd}];"] if a["q"] else ["{ lhdc_vreg_t _t = {{0}};"]
            for l in range(src_lanes):
                lines.append(f"_t.{dst_utype}[{l + off}] = (uint{ebits}_t)(cpu->v[{rn}].{src_utype}[{l}] >> {sh});")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x14:  # sshll / sxtl / sxtl2 (u=0) and ushll / uxtl / uxtl2 (u=1)
            se = ebits
            de = ebits * 2
            w_lanes = 64 // se
            off = w_lanes if a["q"] else 0
            sh = raw_sh - se
            st = f"s{se}" if u == 0 else f"u{se}"
            dt = f"s{de}" if u == 0 else f"u{de}"
            ct = f"int{de}_t" if u == 0 else f"uint{de}_t"
            lines = ["{ lhdc_vreg_t _t = {{0}};"]
            for l in range(w_lanes):
                lines.append(f"_t.{dt}[{l}] = ({ct})((({ct})cpu->v[{rn}].{st}[{l + off}]) << {sh});")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x1F:  # fcvtzs (u=0) / fcvtzu (u=1) vector/scalar fixed-point
            scale = (2 * ebits) - raw_sh
            facc = f"f{ebits}"
            iacc = f"u{ebits}" if u else f"s{ebits}"
            ft = "double" if ebits == 64 else "float"
            conv_fn = f"lhdc_f{ebits}_to_{'u' if u else 's'}{ebits}"
            lines = ["{ lhdc_vreg_t _t = {{0}};"]
            for l in range(lanes):
                lines.append(f"_t.{iacc}[{l}] = {conv_fn}(cpu->v[{rn}].{facc}[{l}] * ({ft})(1ULL << {scale}));")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x1C:  # scvtf (u=0) / ucvtf (u=1) vector/scalar fixed-point
            scale = (2 * ebits) - raw_sh
            facc = f"f{ebits}"
            iacc = f"u{ebits}" if u else f"s{ebits}"
            ft = "double" if ebits == 64 else "float"
            lines = ["{ lhdc_vreg_t _t = {{0}};"]
            for l in range(lanes):
                lines.append(f"_t.{facc}[{l}] = (({ft})cpu->v[{rn}].{iacc}[{l}]) / ({ft})(1ULL << {scale});")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

    if op == "simd_2reg_misc":
        opc, u, size, q, scalar = a["opcode"], a["u"], a["size"], a["q"], a["scalar"]
        rd, rn = a["rd"], a["rn"]
        ebits = 8 << size
        lanes = 1 if scalar else ((128 if q else 64) // ebits)
        utype, stype = f"u{ebits}", f"s{ebits}"
        lines = ["{ lhdc_vreg_t _t = {{0}};"]

        # rev64 (u=0, opc=0) and rev32 (u=1, opc=0)
        if opc == 0x00:
            if u == 0:
                if ebits == 32:
                    for l in range(0, lanes, 2):
                        lines.append(f"_t.u32[{l}] = cpu->v[{rn}].u32[{l+1}]; _t.u32[{l+1}] = cpu->v[{rn}].u32[{l}];")
                elif ebits == 16:
                    for l in range(0, lanes, 4):
                        for k in range(4):
                            lines.append(f"_t.u16[{l+k}] = cpu->v[{rn}].u16[{l+3-k}];")
                else:
                    for l in range(0, lanes, 8):
                        for k in range(8):
                            lines.append(f"_t.u8[{l+k}] = cpu->v[{rn}].u8[{l+7-k}];")
            else:
                if ebits == 16:
                    for l in range(0, lanes, 2):
                        lines.append(f"_t.u16[{l}] = cpu->v[{rn}].u16[{l+1}]; _t.u16[{l+1}] = cpu->v[{rn}].u16[{l}];")
                else:
                    for l in range(0, lanes, 4):
                        for k in range(4):
                            lines.append(f"_t.u8[{l+k}] = cpu->v[{rn}].u8[{l+3-k}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # mvn / not (u=1, opc=5, size=0)
        if opc == 0x05 and u == 1 and size == 0:
            return [
                f"cpu->v[{rd}].u64[0] = ~cpu->v[{rn}].u64[0]; "
                f"cpu->v[{rd}].u64[1] = {f'~cpu->v[{rn}].u64[1]' if q else '0ULL'};"
            ]

        # fcmgt #0.0 (u=0, opc=0x0C, sz&2==2) / fcmge #0.0 (u=1, opc=0x0C, sz&2==2)
        if opc == 0x0C and (size & 2) == 2:
            fb = 64 if (size & 1) else 32
            flanes = 1 if scalar else ((128 if q else 64) // fb)
            facc, uacc = f"f{fb}", f"u{fb}"
            all1 = _c_u64((1 << fb) - 1)
            cmp_s = ">= 0" if u else "> 0"
            for l in range(flanes):
                lines.append(f"_t.{uacc}[{l}] = (cpu->v[{rn}].{facc}[{l}] {cmp_s}) ? (uint{fb}_t){all1} : 0;")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # frintm (u=0, opc=0x19, sz&2==0) / frintz (u=0, opc=0x19, sz&2==2)
        if opc == 0x19 and u == 0:
            fb = 64 if (size & 1) else 32
            flanes = 1 if scalar else ((128 if q else 64) // fb)
            facc = f"f{fb}"
            sfx = "f" if fb == 32 else ""
            rfn = ("trunc" if (size & 2) else "floor") + sfx
            for l in range(flanes):
                lines.append(f"_t.{facc}[{l}] = {rfn}(cpu->v[{rn}].{facc}[{l}]);")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # abs / neg (opc=0x0B)
        if opc == 0x0B:
            for l in range(lanes):
                if u == 0:  # abs
                    lines.append(f"_t.{stype}[{l}] = (cpu->v[{rn}].{stype}[{l}] < 0) ? (int{ebits}_t)(0 - (uint{ebits}_t)cpu->v[{rn}].{stype}[{l}]) : cpu->v[{rn}].{stype}[{l}];")
                else:  # neg
                    lines.append(f"_t.{utype}[{l}] = (uint{ebits}_t)(0 - cpu->v[{rn}].{utype}[{l}]);")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # zero compares: cmeq0 (u=0, opc=9), cmge0 (u=1, opc=8), cmgt0 (u=0, opc=8), cmlt0 (u=0, opc=0x0A)
        if opc in (0x08, 0x09, 0x0A):
            cmp_map = {(0, 0x09): "== 0", (1, 0x08): ">= 0", (0, 0x08): "> 0", (0, 0x0A): "< 0"}
            if (u, opc) in cmp_map:
                cond_s = cmp_map[(u, opc)]
                all1 = _c_u64((1 << ebits) - 1)
                for l in range(lanes):
                    lines.append(f"_t.{utype}[{l}] = (cpu->v[{rn}].{stype}[{l}] {cond_s}) ? (uint{ebits}_t){all1} : 0;")
                lines.append(f"cpu->v[{rd}] = _t; }}")
                return [" ".join(lines)]

        # fabs (u=0, opc=0x0F, sz&2==2), fneg (u=1, opc=0x0F, sz&2==2)
        if opc == 0x0F and (size & 2) == 2:
            fb = 64 if (size & 1) else 32
            flanes = 1 if scalar else ((128 if q else 64) // fb)
            facc = f"f{fb}"
            sfx = "f" if fb == 32 else ""
            for l in range(flanes):
                if u == 0:
                    lines.append(f"_t.{facc}[{l}] = fabs{sfx}(cpu->v[{rn}].{facc}[{l}]);")
                else:
                    lines.append(f"_t.{facc}[{l}] = -cpu->v[{rn}].{facc}[{l}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # fcmlt #0 (u=0, opc=0x0E, sz&2==2)
        if opc == 0x0E and u == 0 and (size & 2) == 2:
            fb = 64 if (size & 1) else 32
            flanes = 1 if scalar else ((128 if q else 64) // fb)
            facc, uacc = f"f{fb}", f"u{fb}"
            all1 = _c_u64((1 << fb) - 1)
            for l in range(flanes):
                lines.append(f"_t.{uacc}[{l}] = (cpu->v[{rn}].{facc}[{l}] < 0) ? (uint{fb}_t){all1} : 0;")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # fcvtl / fcvtl2 (u=0, opc=0x17, size=1 -> f32->f64)
        if opc == 0x17 and u == 0 and size == 1:
            off = 2 if q else 0
            for l in range(2):
                lines.append(f"_t.f64[{l}] = (double)cpu->v[{rn}].f32[{l + off}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # fcvtn / fcvtn2 (u=0, opc=0x16, size=1 -> f64->f32)
        if opc == 0x16 and u == 0 and size == 1:
            if q:
                lines = [f"{{ lhdc_vreg_t _t = cpu->v[{rd}];"]
            off = 2 if q else 0
            for l in range(2):
                lines.append(f"_t.f32[{l + off}] = (float)cpu->v[{rn}].f64[{l}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # xtn / xtn2 (u=0, opc=0x12)
        if opc == 0x12 and u == 0:
            src_ebits = ebits * 2
            dst_lanes = 64 // ebits
            off = dst_lanes if q else 0
            if q:
                lines = [f"{{ lhdc_vreg_t _t = cpu->v[{rd}];"]
            for l in range(dst_lanes):
                lines.append(f"_t.u{ebits}[{l + off}] = (uint{ebits}_t)cpu->v[{rn}].u{src_ebits}[{l}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # scvtf / ucvtf (opc=0x1D, sz&2==0)
        if opc == 0x1D and (size & 2) == 0:
            fb = 64 if (size & 1) else 32
            flanes = 1 if scalar else ((128 if q else 64) // fb)
            facc = f"f{fb}"
            iacc = f"u{fb}" if u else f"s{fb}"
            ft = "double" if fb == 64 else "float"
            for l in range(flanes):
                lines.append(f"_t.{facc}[{l}] = ({ft})cpu->v[{rn}].{iacc}[{l}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # fcvtzs / fcvtzu (opc=0x1B, sz&2==2)
        if opc == 0x1B and (size & 2) == 2:
            fb = 64 if (size & 1) else 32
            flanes = 1 if scalar else ((128 if q else 64) // fb)
            facc = f"f{fb}"
            iacc = f"u{fb}" if u else f"s{fb}"
            conv_fn = f"lhdc_f{fb}_to_{'u' if u else 's'}{fb}"
            for l in range(flanes):
                lines.append(f"_t.{iacc}[{l}] = {conv_fn}(cpu->v[{rn}].{facc}[{l}]);")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

    if op == "simd_3same":
        opc, u, size, q, scalar = a["opcode"], a["u"], a["size"], a["q"], a["scalar"]
        rd, rn, rm = a["rd"], a["rn"], a["rm"]
        ebits = 8 << size
        lanes = 1 if scalar else ((128 if q else 64) // ebits)
        utype, stype = f"u{ebits}", f"s{ebits}"
        lines = ["{ lhdc_vreg_t _t = {{0}};"]

        # Bitwise logical: size distinguishes and/bic/orr/orn (u=0, opc=3) and eor/bsl/bit/bif (u=1, opc=3)
        if opc == 0x03:
            if u == 0:
                if size == 0:  # and
                    return [f"cpu->v[{rd}].u64[0] = cpu->v[{rn}].u64[0] & cpu->v[{rm}].u64[0]; cpu->v[{rd}].u64[1] = {f'cpu->v[{rn}].u64[1] & cpu->v[{rm}].u64[1]' if q else '0ULL'};"]
                if size == 1:  # bic
                    return [f"cpu->v[{rd}].u64[0] = cpu->v[{rn}].u64[0] & ~cpu->v[{rm}].u64[0]; cpu->v[{rd}].u64[1] = {f'cpu->v[{rn}].u64[1] & ~cpu->v[{rm}].u64[1]' if q else '0ULL'};"]
                if size == 2:  # orr / mov
                    return [f"cpu->v[{rd}].u64[0] = cpu->v[{rn}].u64[0] | cpu->v[{rm}].u64[0]; cpu->v[{rd}].u64[1] = {f'cpu->v[{rn}].u64[1] | cpu->v[{rm}].u64[1]' if q else '0ULL'};"]
                if size == 3:  # orn
                    return [f"cpu->v[{rd}].u64[0] = cpu->v[{rn}].u64[0] | ~cpu->v[{rm}].u64[0]; cpu->v[{rd}].u64[1] = {f'cpu->v[{rn}].u64[1] | ~cpu->v[{rm}].u64[1]' if q else '0ULL'};"]
            else:
                if size == 0:  # eor
                    return [f"cpu->v[{rd}].u64[0] = cpu->v[{rn}].u64[0] ^ cpu->v[{rm}].u64[0]; cpu->v[{rd}].u64[1] = {f'cpu->v[{rn}].u64[1] ^ cpu->v[{rm}].u64[1]' if q else '0ULL'};"]
                if size == 1:  # bsl: rd = (rn & rd) | (rm & ~rd)
                    return [
                        f"{{ uint64_t _m0 = cpu->v[{rd}].u64[0], _m1 = cpu->v[{rd}].u64[1]; "
                        f"cpu->v[{rd}].u64[0] = (cpu->v[{rn}].u64[0] & _m0) | (cpu->v[{rm}].u64[0] & ~_m0); "
                        f"cpu->v[{rd}].u64[1] = {f'(cpu->v[{rn}].u64[1] & _m1) | (cpu->v[{rm}].u64[1] & ~_m1)' if q else '0ULL'}; }}"
                    ]
                if size == 2:  # bit: rd = (rn & rm) | (rd & ~rm)
                    return [
                        f"cpu->v[{rd}].u64[0] = (cpu->v[{rn}].u64[0] & cpu->v[{rm}].u64[0]) | (cpu->v[{rd}].u64[0] & ~cpu->v[{rm}].u64[0]); "
                        f"cpu->v[{rd}].u64[1] = {f'(cpu->v[{rn}].u64[1] & cpu->v[{rm}].u64[1]) | (cpu->v[{rd}].u64[1] & ~cpu->v[{rm}].u64[1])' if q else '0ULL'};"
                    ]
                if size == 3:  # bif: rd = (rn & ~rm) | (rd & rm)
                    return [
                        f"cpu->v[{rd}].u64[0] = (cpu->v[{rn}].u64[0] & ~cpu->v[{rm}].u64[0]) | (cpu->v[{rd}].u64[0] & cpu->v[{rm}].u64[0]); "
                        f"cpu->v[{rd}].u64[1] = {f'(cpu->v[{rn}].u64[1] & ~cpu->v[{rm}].u64[1]) | (cpu->v[{rd}].u64[1] & cpu->v[{rm}].u64[1])' if q else '0ULL'};"
                    ]

        # add (u=0, opc=0x10), sub (u=1, opc=0x10)
        if opc == 0x10:
            c_op = "-" if u else "+"
            for l in range(lanes):
                lines.append(f"_t.{utype}[{l}] = (uint{ebits}_t)(cpu->v[{rn}].{utype}[{l}] {c_op} cpu->v[{rm}].{utype}[{l}]);")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # mul (u=0, opc=0x13), mla (u=0, opc=0x12), mls (u=1, opc=0x12)
        if opc == 0x13 and u == 0:
            for l in range(lanes):
                lines.append(f"_t.{utype}[{l}] = (uint{ebits}_t)(cpu->v[{rn}].{utype}[{l}] * cpu->v[{rm}].{utype}[{l}]);")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x12:
            c_op = "-" if u else "+"
            for l in range(lanes):
                lines.append(f"_t.{utype}[{l}] = (uint{ebits}_t)(cpu->v[{rd}].{utype}[{l}] {c_op} (cpu->v[{rn}].{utype}[{l}] * cpu->v[{rm}].{utype}[{l}]));")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # sshl (u=0, opc=0x08), ushl (u=1, opc=0x08)
        if opc == 0x08:
            t = utype if u else stype
            ct = f"uint{ebits}_t" if u else f"int{ebits}_t"
            for l in range(lanes):
                lines.append(
                    f"{{ int8_t _s = (int8_t)cpu->v[{rm}].u8[{l * (ebits // 8)}]; "
                    f"_t.{t}[{l}] = (_s >= 0) ? ((_s >= {ebits}) ? 0 : ({ct})(cpu->v[{rn}].{t}[{l}] << _s)) "
                    f": (((-_s) >= {ebits}) ? {('0' if u else f'((cpu->v[{rn}].{t}[{l}] < 0) ? -1 : 0)')} : ({ct})(cpu->v[{rn}].{t}[{l}] >> (-_s))); }}"
                )
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # cmeq (u=1, opc=0x11), cmgt (u=0, opc=0x06), cmge (u=0, opc=0x07), cmhi (u=1, opc=0x06), cmhs (u=1, opc=0x07)
        if (u, opc) in ((1, 0x11), (0, 0x06), (0, 0x07), (1, 0x06), (1, 0x07)):
            all1 = _c_u64((1 << ebits) - 1)
            t = utype if u else stype
            c_op = {0x11: "==", 0x06: ">", 0x07: ">="}[opc]
            for l in range(lanes):
                lines.append(f"_t.{utype}[{l}] = (cpu->v[{rn}].{t}[{l}] {c_op} cpu->v[{rm}].{t}[{l}]) ? (uint{ebits}_t){all1} : 0;")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # smax/umax (opc=0x0C), smin/umin (opc=0x0D)
        if opc in (0x0C, 0x0D):
            t = utype if u else stype
            c_op = "<" if opc == 0x0D else ">"
            for l in range(lanes):
                lines.append(f"_t.{t}[{l}] = (cpu->v[{rn}].{t}[{l}] {c_op} cpu->v[{rm}].{t}[{l}]) ? cpu->v[{rn}].{t}[{l}] : cpu->v[{rm}].{t}[{l}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # addp (u=0, opc=0x17), umaxp (u=1, opc=0x14)
        if opc == 0x17 and u == 0:
            h = lanes // 2
            for l in range(h):
                lines.append(f"_t.{utype}[{l}] = (uint{ebits}_t)(cpu->v[{rn}].{utype}[{2*l}] + cpu->v[{rn}].{utype}[{2*l+1}]);")
                lines.append(f"_t.{utype}[{h+l}] = (uint{ebits}_t)(cpu->v[{rm}].{utype}[{2*l}] + cpu->v[{rm}].{utype}[{2*l+1}]);")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x14 and u == 1:
            h = lanes // 2
            for l in range(h):
                lines.append(f"_t.{utype}[{l}] = (cpu->v[{rn}].{utype}[{2*l}] > cpu->v[{rn}].{utype}[{2*l+1}]) ? cpu->v[{rn}].{utype}[{2*l}] : cpu->v[{rn}].{utype}[{2*l+1}];")
                lines.append(f"_t.{utype}[{h+l}] = (cpu->v[{rm}].{utype}[{2*l}] > cpu->v[{rm}].{utype}[{2*l+1}]) ? cpu->v[{rm}].{utype}[{2*l}] : cpu->v[{rm}].{utype}[{2*l+1}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

        # FP 3-same:
        # fadd (u=0, opc=0x1A, sz&2==0), fsub (u=0, opc=0x1A, sz&2==2)
        # fmul (u=1, opc=0x1B, sz&2==0), fdiv (u=1, opc=0x1F, sz&2==0)
        # fmla (u=0, opc=0x19, sz&2==0), fmls (u=0, opc=0x19, sz&2==2)
        # fcmge (u=1, opc=0x1C, sz&2==0), fcmgt (u=1, opc=0x1C, sz&2==2)
        fb = 64 if (size & 1) else 32
        flanes = 1 if scalar else ((128 if q else 64) // fb)
        facc, uacc = f"f{fb}", f"u{fb}"
        hi_sz = (size >> 1) & 1
        if opc == 0x1A and u == 0:
            c_op = "-" if hi_sz else "+"
            for l in range(flanes):
                lines.append(f"_t.{facc}[{l}] = cpu->v[{rn}].{facc}[{l}] {c_op} cpu->v[{rm}].{facc}[{l}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x1B and u == 1 and hi_sz == 0:
            for l in range(flanes):
                lines.append(f"_t.{facc}[{l}] = cpu->v[{rn}].{facc}[{l}] * cpu->v[{rm}].{facc}[{l}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x1F and u == 1 and hi_sz == 0:
            for l in range(flanes):
                lines.append(f"_t.{facc}[{l}] = cpu->v[{rn}].{facc}[{l}] / cpu->v[{rm}].{facc}[{l}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x19 and u == 0:
            sfx = "f" if fb == 32 else ""
            for l in range(flanes):
                s1 = f"cpu->v[{rn}].{facc}[{l}]"
                s2 = f"cpu->v[{rm}].{facc}[{l}]"
                s3 = f"cpu->v[{rd}].{facc}[{l}]"
                lines.append(f"_t.{facc}[{l}] = fma{sfx}({('-' + s1) if hi_sz else s1}, {s2}, {s3});")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x1C and u == 1:
            c_op = ">" if hi_sz else ">="
            all1 = _c_u64((1 << fb) - 1)
            for l in range(flanes):
                lines.append(f"_t.{uacc}[{l}] = (cpu->v[{rn}].{facc}[{l}] {c_op} cpu->v[{rm}].{facc}[{l}]) ? (uint{fb}_t){all1} : 0;")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

    if op == "simd_3diff":
        opc, u, size, q = a["opcode"], a["u"], a["size"], a["q"]
        rd, rn, rm = a["rd"], a["rn"], a["rm"]
        se = 8 << size
        de = se * 2
        lanes = 64 // se
        off = lanes if q else 0
        # smull/umull (opc=0x0C), sxtl/ushll (same as shll #0? No, ushll/sxtl is simd_shift_imm; wait sxtl/ushll is immh!=0 in simd_shift_imm!)
        # saddw/uaddw (opc=0x01)
        if opc == 0x0C:  # smull / umull
            st = f"s{se}" if u == 0 else f"u{se}"
            dt = f"s{de}" if u == 0 else f"u{de}"
            ct = f"int{de}_t" if u == 0 else f"uint{de}_t"
            lines = ["{ lhdc_vreg_t _t = {{0}};"]
            for l in range(lanes):
                lines.append(f"_t.{dt}[{l}] = ({ct})cpu->v[{rn}].{st}[{l + off}] * ({ct})cpu->v[{rm}].{st}[{l + off}];")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        if opc == 0x01:  # saddw / uaddw
            st = f"s{se}" if u == 0 else f"u{se}"
            dt = f"s{de}" if u == 0 else f"u{de}"
            ct = f"int{de}_t" if u == 0 else f"uint{de}_t"
            lines = ["{ lhdc_vreg_t _t = {{0}};"]
            for l in range(lanes):
                lines.append(f"_t.{dt}[{l}] = ({ct})(cpu->v[{rn}].{dt}[{l}] + ({ct})cpu->v[{rm}].{st}[{l + off}]);")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

    if op == "simd_indexed":
        opc, u, size, q, scalar = a["opcode"], a["u"], a["size"], a["q"], a["scalar"]
        l_b, m_b, h_b = a["l"], a["m"], a["h"]
        rd, rn, rm = a["rd"], a["rn"], a["rm"]
        lines = ["{ lhdc_vreg_t _t = {{0}};"]
        # FP indexed: fmla (u=0, opc=1), fmls (u=0, opc=5), fmul (u=0, opc=9)
        if u == 0 and opc in (0x01, 0x05, 0x09):
            sz_lo = size & 1
            fb = 64 if sz_lo else 32
            flanes = 1 if scalar else ((128 if q else 64) // fb)
            facc = f"f{fb}"
            sfx = "f" if fb == 32 else ""
            idx = h_b if fb == 64 else ((h_b << 1) | l_b)
            for l in range(flanes):
                s1 = f"cpu->v[{rn}].{facc}[{l}]"
                s2 = f"cpu->v[{rm}].{facc}[{idx}]"
                if opc == 0x09:
                    lines.append(f"_t.{facc}[{l}] = ({s1} * {s2});")
                elif opc == 0x01:
                    lines.append(f"_t.{facc}[{l}] = fma{sfx}({s1}, {s2}, cpu->v[{rd}].{facc}[{l}]);")
                else:
                    lines.append(f"_t.{facc}[{l}] = fma{sfx}(-{s1}, {s2}, cpu->v[{rd}].{facc}[{l}]);")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]
        # Integer indexed: mul (u=0, opc=8), mla (u=1, opc=0)
        if opc in (0x08, 0x00) and size in (1, 2):
            ebits = 8 << size
            lanes = (128 if q else 64) // ebits
            utype = f"u{ebits}"
            idx = (h_b << 2) | (l_b << 1) | m_b if ebits == 16 else ((h_b << 1) | l_b)
            rm_full = rm if ebits == 32 else (rm & 0xF)
            for l in range(lanes):
                prod = f"(cpu->v[{rn}].{utype}[{l}] * cpu->v[{rm_full}].{utype}[{idx}])"
                if opc == 0x08:
                    lines.append(f"_t.{utype}[{l}] = (uint{ebits}_t){prod};")
                else:
                    lines.append(f"_t.{utype}[{l}] = (uint{ebits}_t)(cpu->v[{rd}].{utype}[{l}] + {prod});")
            lines.append(f"cpu->v[{rd}] = _t; }}")
            return [" ".join(lines)]

    raise NotImplementedError(f"Unhandled op {op} @ 0x{insn.addr:x}: raw=0x{insn.raw:08x} args={a}")


def generate_aot_c(prefix: str, so_paths: list[str], out_c_path: str) -> None:
    imgs = [load_elf64(p) for p in so_paths]

    # Map exported function symbols and all defined symbols (functions + data) across modules in group
    export_global_map: dict[str, tuple[int, int]] = {}
    sym_global_map: dict[str, tuple[int, int]] = {}
    for midx, img in enumerate(imgs):
        for sname, saddr in img.exports.items():
            export_global_map[sname] = (midx, saddr)
        for sname, saddr in img.defined_syms.items():
            sym_global_map[sname] = (midx, saddr)

    out_lines: list[str] = [
        "/* Auto-generated by LHDC4PC arm64_to_c.py -- DO NOT EDIT */",
        '#include "lhdc_aot_rt.h"',
        "",
    ]

    # Emit module memory arrays (with initial PT_LOAD bytes)
    for midx, img in enumerate(imgs):
        arr_name = f"{prefix}_m{midx}_mem"
        out_lines.append(f"LHDC_ALIGNAS(4096) static uint8_t {arr_name}[{img.mem_size}] = {{")
        mem = img.mem
        for i in range(0, len(mem), 16):
            chunk = mem[i : i + 16]
            out_lines.append("  " + ",".join(f"0x{b:02x}" for b in chunk) + ",")
        out_lines.append("};")
        out_lines.append("")

    # Forward declarations for all functions
    all_fn_starts_list: list[set[int]] = []
    for midx, img in enumerate(imgs):
        starts = {fn.start for fn in img.functions}
        all_fn_starts_list.append(starts)
        for fn in img.functions:
            out_lines.append(f"static void {prefix}_m{midx}_fn_{fn.start:x}(lhdc_cpu_t *cpu);")
    out_lines.append(f"static void {prefix}_dispatch(lhdc_cpu_t *cpu, uint64_t target);")
    out_lines.append("")

    # Emit dispatcher
    out_lines.append(f"static void {prefix}_dispatch(lhdc_cpu_t *cpu, uint64_t target) {{")
    out_lines.append("    uintptr_t t = (uintptr_t)target;")
    for midx, img in enumerate(imgs):
        arr_name = f"{prefix}_m{midx}_mem"
        out_lines.append(f"    if (t >= (uintptr_t){arr_name} && t < (uintptr_t)({arr_name} + {img.mem_size})) {{")
        out_lines.append(f"        uint32_t off = (uint32_t)(t - (uintptr_t){arr_name});")
        out_lines.append("        switch (off) {")
        for fn in img.functions:
            out_lines.append(f"        case 0x{fn.start:x}U: {prefix}_m{midx}_fn_{fn.start:x}(cpu); return;")
        for paddr, sym in sorted(img.plt_map.items()):
            if sym in export_global_map:
                mt, at = export_global_map[sym]
                out_lines.append(f"        case 0x{paddr:x}U: {prefix}_m{mt}_fn_{at:x}(cpu); return;")
            elif sym in SHIM_SYMBOLS:
                out_lines.append(f"        case 0x{paddr:x}U: lhdc_shim_{sym}(cpu); return;")
        out_lines.append("        default: abort();")
        out_lines.append("        }")
        out_lines.append("    }")
    out_lines.append("    abort();")
    out_lines.append("}")
    out_lines.append("")

    # Emit function bodies
    for midx, img in enumerate(imgs):
        starts = all_fn_starts_list[midx]
        for fn in img.functions:
            insns: list[Insn] = []
            local_targets: set[int] = set()
            has_br = False
            for addr in range(fn.start, fn.end, 4):
                w = struct.unpack_from("<I", img.mem, addr)[0]
                insn = decode_insn(addr, w)
                if insn is None:
                    raise ValueError(f"Undecoded insn @ 0x{addr:x} in {img.path.name}")
                insns.append(insn)
                if insn.op in ("b", "b.cond", "cbz", "cbnz", "tbz", "tbnz"):
                    t = insn.args["target"]
                    if fn.start <= t < fn.end:
                        local_targets.add(t)
                elif insn.op == "br":
                    has_br = True

            # If function contains an intra-function `br` (jump table), allow jumping to any insn inside it
            if has_br:
                for insn in insns:
                    local_targets.add(insn.addr)

            out_lines.append(f"/* {img.path.name} {fn.name or f'sub_{fn.start:x}'} */")
            out_lines.append(f"static void {prefix}_m{midx}_fn_{fn.start:x}(lhdc_cpu_t *cpu) {{")
            for insn in insns:
                if insn.addr in local_targets:
                    out_lines.append(f"L_{insn.addr:x}:")
                stmts = _emit_insn(
                    insn, midx, prefix, img, fn.start, fn.end,
                    export_global_map, starts, local_targets,
                )
                for s in stmts:
                    out_lines.append(f"    {s}")
            out_lines.append("}")
            out_lines.append("")

    # Emit init function applying relocations
    out_lines.append(f"static int {prefix}_initialized = 0;")
    out_lines.append(f"void {prefix}_aot_init(void) {{")
    out_lines.append(f"    if ({prefix}_initialized) return;")
    for midx, img in enumerate(imgs):
        arr_name = f"{prefix}_m{midx}_mem"
        for rel in img.relocs:
            if rel.rtype == R_AARCH64_RELATIVE:
                out_lines.append(
                    f"    lhdc_st64((uint64_t)(uintptr_t)({arr_name} + 0x{rel.offset:x}U), "
                    f"(uint64_t)(uintptr_t)({arr_name} + (int64_t){rel.addend}));"
                )
            elif rel.rtype in (R_AARCH64_ABS64, R_AARCH64_GLOB_DAT, R_AARCH64_JUMP_SLOT):
                sym = rel.sym_name
                if sym in sym_global_map:
                    mt, at = sym_global_map[sym]
                    out_lines.append(
                        f"    lhdc_st64((uint64_t)(uintptr_t)({arr_name} + 0x{rel.offset:x}U), "
                        f"(uint64_t)(uintptr_t)({prefix}_m{mt}_mem + 0x{at:x}U + {rel.addend}));"
                    )
                elif sym in DATA_SHIM_SYMBOLS:
                    out_lines.append(
                        f"    lhdc_st64((uint64_t)(uintptr_t)({arr_name} + 0x{rel.offset:x}U), "
                        f"(uint64_t)(uintptr_t)({DATA_SHIM_SYMBOLS[sym]}));"
                    )
                elif rel.sym_value != 0:
                    out_lines.append(
                        f"    lhdc_st64((uint64_t)(uintptr_t)({arr_name} + 0x{rel.offset:x}U), "
                        f"(uint64_t)(uintptr_t)({arr_name} + 0x{rel.sym_value:x}U + {rel.addend}));"
                    )
    out_lines.append(f"    {prefix}_initialized = 1;")
    out_lines.append("}")
    out_lines.append("")

    # Export clean C call wrapper helper
    out_lines.append(f"void {prefix}_aot_call(lhdc_cpu_t *cpu, const char *symbol) {{")
    for sname, (mt, at) in sorted(export_global_map.items()):
        if sname.startswith("lhdcv5BT_") or sname.startswith("lhdcBT_"):
            out_lines.append(f'    if (strcmp(symbol, "{sname}") == 0) {{ {prefix}_m{mt}_fn_{at:x}(cpu); return; }}')
    out_lines.append("    abort();")
    out_lines.append("}")

    out_p = Path(out_c_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"[arm64_to_c] Generated {out_p} ({out_p.stat().st_size // 1024} KiB, {sum(len(i.functions) for i in imgs)} functions)")


def main():
    parser = argparse.ArgumentParser(description="Recompile ARM64 LHDC .so libraries to C11.")
    parser.add_argument("--prefix", required=True, help="Symbol prefix (e.g. lhdcv5 or lhdcv3)")
    parser.add_argument("--out", required=True, help="Output .c file path")
    parser.add_argument("so_files", nargs="+", help="Input ARM64 .so files")
    args = parser.parse_args()
    generate_aot_c(args.prefix, args.so_files, args.out)


if __name__ == "__main__":
    main()
