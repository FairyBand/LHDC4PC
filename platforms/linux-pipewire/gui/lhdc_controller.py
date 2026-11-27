#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""System controller for LHDC4PC Linux PipeWire manager."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import threading
from typing import Callable, Optional


QUALITY_LABELS = {
    9: "auto",
    8: "1000",
    7: "900",
    6: "500",
    5: "400",
}

QUALITY_STRING_TO_INX = {
    "auto": 9,
    "1000": 8,
    "hq": 8,
    "900": 7,
    "500": 6,
    "sq": 6,
    "400": 5,
    "mq": 5,
}


@dataclass
class BluetoothProfile:
    name: str
    description: str
    index: int
    available: bool
    active: bool
    codec_group: str  # "lhdc_v5" | "lhdc_v3" | "other"


@dataclass
class BluetoothDeviceState:
    card_name: str
    device_name: str
    address: str
    active_profile: str
    profiles: list[BluetoothProfile] = field(default_factory=list)
    node_id: Optional[int] = None
    node_state: str = "unknown"
    codec: str = ""
    sample_rate: int = 0
    audio_format: str = ""
    quality_inx: int = 9


@dataclass
class TelemetryState:
    active: bool = False
    backend: str = ""
    capabilities: int = 0
    codec: str = ""
    profile: str = ""
    sample_rate: int = 0
    bits_per_sample: int = 0
    bitrate_kbps: int = 0
    target_bitrate_inx: int = 9
    abr_enabled: bool = True
    mtu: int = 0
    features: dict[str, bool] = field(default_factory=dict)
    frames_encoded: int = 0
    avg_encode_us: float = 0.0
    timestamp_ms: int = 0


@dataclass
class SystemState:
    pipewire_version: str
    spa_installed: bool
    native_so_installed: bool
    extracted_libs_present: bool
    extracted_libs_dir: str
    forced_backend: str
    active_tier: str  # "ipc-daemon" | "native-aot" | "opensource-c99" | "not-installed"
    services: dict[str, str]
    persistent_quality: str
    device: Optional[BluetoothDeviceState] = None
    telemetry: TelemetryState = field(default_factory=TelemetryState)


def _classify_profile(name: str) -> str:
    if "lhdc_v5" in name:
        return "lhdc_v5"
    if "lhdc_v3" in name:
        return "lhdc_v3"
    return "other"


def parse_pw_dump(objs: list[dict]) -> Optional[BluetoothDeviceState]:
    """Extract the primary connected BlueZ5 card + active output node from pw-dump JSON."""
    card_obj = None
    for o in objs:
        if o.get("type") != "PipeWire:Interface:Device":
            continue
        props = (o.get("info") or {}).get("props") or {}
        if props.get("device.api") == "bluez5":
            card_obj = o
            break

    if card_obj is None:
        return None

    c_info = card_obj.get("info") or {}
    c_props = c_info.get("props") or {}
    c_params = c_info.get("params") or {}

    active_prof = ""
    for p in c_params.get("Profile") or []:
        if p.get("name"):
            active_prof = str(p["name"])
            break

    profiles: list[BluetoothProfile] = []
    for ep in c_params.get("EnumProfile") or []:
        pname = str(ep.get("name") or "")
        if not pname or pname == "off":
            continue
        if ep.get("available") == "no":
            continue
        profiles.append(
            BluetoothProfile(
                name=pname,
                description=str(ep.get("description") or pname),
                index=int(ep.get("index", 0)),
                available=(ep.get("available", "yes") == "yes"),
                active=(pname == active_prof),
                codec_group=_classify_profile(pname),
            )
        )

    dev = BluetoothDeviceState(
        card_name=str(c_props.get("device.name") or ""),
        device_name=str(
            c_props.get("device.description")
            or c_props.get("device.alias")
            or "Bluetooth Audio"
        ),
        address=str(c_props.get("api.bluez5.address") or ""),
        active_profile=active_prof,
        profiles=profiles,
    )

    # Match output node
    for o in objs:
        if o.get("type") != "PipeWire:Interface:Node":
            continue
        n_info = o.get("info") or {}
        n_props = n_info.get("props") or {}
        if n_props.get("device.api") != "bluez5":
            continue
        n_name = str(n_props.get("node.name") or "")
        if "output" not in n_name:
            continue
        dev.node_id = o.get("id")
        dev.node_state = str(n_info.get("state") or "unknown")
        dev.codec = str(n_props.get("api.bluez5.codec") or "")
        n_params = n_info.get("params") or {}
        fmts = n_params.get("Format") or n_params.get("EnumFormat") or []
        if fmts:
            dev.sample_rate = int(fmts[0].get("rate") or 0)
            dev.audio_format = str(fmts[0].get("format") or "")
        props_list = n_params.get("Props") or []
        if props_list and "quality" in props_list[0]:
            try:
                dev.quality_inx = int(props_list[0]["quality"])
            except (TypeError, ValueError):
                pass
        break

    return dev


class LhdcController:
    """Backend controller for inspecting and managing LHDC4PC on Linux."""

    def __init__(
        self,
        repo_root: Optional[Path] = None,
        home_dir: Optional[Path] = None,
        runtime_dir: Optional[Path] = None,
    ) -> None:
        if repo_root is None:
            repo_root = Path(__file__).resolve().parents[3]
        self.repo_root = Path(repo_root)
        self.home_dir = Path(home_dir) if home_dir else Path.home()
        if runtime_dir is not None:
            self.runtime_dir = Path(runtime_dir)
        else:
            self.runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")

    @property
    def spa_lhdc_path(self) -> Path:
        return self.home_dir / ".local/lib/lhdc4pc/spa-0.2/bluez5/libspa-codec-bluez5-lhdc.so"

    @property
    def native_so_path(self) -> Path:
        return self.home_dir / ".local/lib/lhdc4pc/liblhdc_native.so"

    @property
    def wp_conf_path(self) -> Path:
        return self.home_dir / ".config/wireplumber/wireplumber.conf.d/51-bluez-lhdc.conf"

    @property
    def pw_dropin_path(self) -> Path:
        return self.home_dir / ".config/systemd/user/pipewire.service.d/lhdc-spa.conf"

    @property
    def wp_dropin_path(self) -> Path:
        return self.home_dir / ".config/systemd/user/wireplumber.service.d/lhdc-spa.conf"

    @property
    def daemon_unit_path(self) -> Path:
        return self.home_dir / ".config/systemd/user/lhdc-codec-daemon.service"

    @property
    def telemetry_path(self) -> Path:
        return self.runtime_dir / "lhdc4pc-telemetry.json"

    def find_extracted_libs_dir(self) -> Optional[Path]:
        for cand in (
            self.repo_root / "extracted/libs",
            self.repo_root / "extracted/sysroot/system/lib64",
        ):
            if (cand / "liblhdcv5.so").is_file() and (cand / "liblhdcv5BT_enc.so").is_file():
                return cand
        return None

    def read_forced_backend(self) -> str:
        if not self.pw_dropin_path.is_file():
            return ""
        txt = self.pw_dropin_path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"LHDC_FORCE_BACKEND=([A-Za-z0-9_-]+)", txt)
        return m.group(1) if m else ""

    def read_persistent_quality(self) -> str:
        if not self.wp_conf_path.is_file():
            return "auto"
        txt = self.wp_conf_path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'bluez5\.a2dp\.lhdc\.quality\s*=\s*"([^"]+)"', txt)
        return m.group(1) if m else "auto"

    def read_telemetry(self) -> TelemetryState:
        if not self.telemetry_path.is_file():
            return TelemetryState()
        try:
            d = json.loads(self.telemetry_path.read_text(encoding="utf-8"))
        except Exception:
            return TelemetryState()
        return TelemetryState(
            active=bool(d.get("active", False)),
            backend=str(d.get("backend") or ""),
            capabilities=int(d.get("capabilities") or 0),
            codec=str(d.get("codec") or ""),
            profile=str(d.get("profile") or ""),
            sample_rate=int(d.get("sample_rate") or 0),
            bits_per_sample=int(d.get("bits_per_sample") or 0),
            bitrate_kbps=int(d.get("bitrate_kbps") or 0),
            target_bitrate_inx=int(d.get("target_bitrate_inx") or 9),
            abr_enabled=bool(d.get("abr_enabled", True)),
            mtu=int(d.get("mtu") or 0),
            features=dict(d.get("features") or {}),
            frames_encoded=int(d.get("frames_encoded") or 0),
            avg_encode_us=float(d.get("avg_encode_us") or 0.0),
            timestamp_ms=int(d.get("timestamp_ms") or 0),
        )

    def _detect_pipewire_version(self) -> str:
        try:
            r = subprocess.run(
                ["pkg-config", "--modversion", "libpipewire-0.3"],
                capture_output=True, text=True, timeout=2,
            )
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except Exception:
            pass
        try:
            r = subprocess.run(
                ["pipewire", "--version"],
                capture_output=True, text=True, timeout=2,
            )
            m = re.search(r"libpipewire\s+([0-9.]+)", r.stdout)
            if m:
                return m.group(1)
        except Exception:
            pass
        return "unknown"

    def _check_service(self, name: str) -> str:
        try:
            r = subprocess.run(
                ["systemctl", "--user", "is-active", name],
                capture_output=True, text=True, timeout=2,
            )
            out = r.stdout.strip()
            return out if out else "inactive"
        except Exception:
            return "unknown"

    def _query_pw_dump(self) -> Optional[BluetoothDeviceState]:
        try:
            r = subprocess.run(
                ["pw-dump"], capture_output=True, text=True, timeout=3,
            )
            if r.returncode != 0 or not r.stdout.strip():
                return None
            objs = json.loads(r.stdout)
            if isinstance(objs, list):
                return parse_pw_dump(objs)
        except Exception:
            pass
        return None

    def get_system_state(self, query_pw: bool = True) -> SystemState:
        spa_ok = self.spa_lhdc_path.is_file()
        native_ok = self.native_so_path.is_file()
        ext_dir = self.find_extracted_libs_dir()
        forced = self.read_forced_backend()

        if self.daemon_unit_path.is_file():
            tier = "ipc-daemon"
        elif not spa_ok:
            tier = "not-installed"
        elif forced == "opensource" or not native_ok:
            tier = "opensource-c99"
        else:
            tier = "native-aot"

        services = {
            "pipewire": self._check_service("pipewire.service"),
            "wireplumber": self._check_service("wireplumber.service"),
            "lhdc-codec-daemon": self._check_service("lhdc-codec-daemon.service"),
        }

        return SystemState(
            pipewire_version=self._detect_pipewire_version(),
            spa_installed=spa_ok,
            native_so_installed=native_ok,
            extracted_libs_present=(ext_dir is not None),
            extracted_libs_dir=str(ext_dir) if ext_dir else "",
            forced_backend=forced,
            active_tier=tier,
            services=services,
            persistent_quality=self.read_persistent_quality(),
            device=self._query_pw_dump() if query_pw else None,
            telemetry=self.read_telemetry(),
        )

    def set_card_profile(self, card_name: str, profile_name: str) -> tuple[bool, str]:
        if not card_name or not profile_name:
            return False, "Missing card or profile name"
        r = subprocess.run(
            ["pactl", "set-card-profile", card_name, profile_name],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0:
            return True, f"Switched profile to {profile_name}"
        return False, (r.stderr or r.stdout or "pactl failed").strip()

    def set_runtime_quality(self, node_id: int, quality_inx: int) -> tuple[bool, str]:
        if node_id is None or node_id < 0:
            return False, "No active Bluetooth audio node"
        r = subprocess.run(
            ["pw-cli", "s", str(node_id), "Props", f"{{ quality: {int(quality_inx)} }}"],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode == 0:
            return True, f"Set runtime quality index={quality_inx}"
        return False, (r.stderr or r.stdout or "pw-cli failed").strip()

    def set_persistent_quality(self, quality_str: str) -> None:
        self.wp_conf_path.parent.mkdir(parents=True, exist_ok=True)
        default_codecs = (
            "  bluez5.codecs = [ sbc sbc_xq aac ldac aptx aptx_hd "
            "lhdc_v5 lhdc_v5_96k lhdc_v5_192k lhdc_v5_44k lhdc_v3 lhdc_v3_96k lc3 ]\n"
        )
        if self.wp_conf_path.is_file():
            txt = self.wp_conf_path.read_text(encoding="utf-8", errors="replace")
            if re.search(r'bluez5\.a2dp\.lhdc\.quality\s*=', txt):
                txt = re.sub(
                    r'bluez5\.a2dp\.lhdc\.quality\s*=\s*"[^"]*"',
                    f'bluez5.a2dp.lhdc.quality = "{quality_str}"',
                    txt,
                )
            elif "}" in txt:
                idx = txt.rfind("}")
                txt = txt[:idx] + f'  bluez5.a2dp.lhdc.quality = "{quality_str}"\n' + txt[idx:]
            else:
                txt += f'\nmonitor.bluez.properties = {{\n{default_codecs}  bluez5.a2dp.lhdc.quality = "{quality_str}"\n}}\n'
        else:
            txt = (
                "monitor.bluez.properties = {\n"
                f"{default_codecs}"
                f'  bluez5.a2dp.lhdc.quality = "{quality_str}"\n'
                "}\n"
            )
        self.wp_conf_path.write_text(txt, encoding="utf-8")

    def write_force_backend(self, force_value: Optional[str]) -> None:
        self.pw_dropin_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "[Service]",
            "Environment=SPA_PLUGIN_DIR=%h/.local/lib/lhdc4pc/spa-0.2",
        ]
        if force_value:
            lines.append(f"Environment=LHDC_FORCE_BACKEND={force_value}")
        self.pw_dropin_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def set_backend_mode(self, mode: str, restart_services: bool = True) -> tuple[bool, str]:
        if mode == "auto":
            self.write_force_backend(None)
        elif mode == "opensource":
            self.write_force_backend("opensource")
        else:
            return False, f"Unsupported runtime mode switch: {mode} (use Build/Install for IPC)"

        if not restart_services:
            return True, f"Updated drop-in for mode={mode}"

        r = subprocess.run(
            ["systemctl", "--user", "daemon-reload"],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode != 0:
            return False, (r.stderr or "daemon-reload failed").strip()
        r2 = subprocess.run(
            ["systemctl", "--user", "restart", "pipewire.service", "wireplumber.service"],
            capture_output=True, text=True, timeout=10,
        )
        if r2.returncode != 0:
            return False, (r2.stderr or "restart failed").strip()
        return True, f"Switched to {mode} and restarted audio services"

    def run_shell_streaming(
        self,
        shell_cmd: str,
        on_line: Callable[[str], None],
        on_done: Callable[[int], None],
    ) -> threading.Thread:
        def _worker() -> None:
            rc = 1
            try:
                proc = subprocess.Popen(
                    ["bash", "-lc", shell_cmd],
                    cwd=str(self.repo_root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    on_line(line.rstrip("\r\n"))
                rc = proc.wait()
            except Exception as exc:
                on_line(f"ERROR: {exc}")
                rc = 1
            on_done(rc)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        return t

    def extract_and_compile_firmware(
        self,
        source_path: str,
        on_line: Callable[[str], None],
        on_done: Callable[[int], None],
    ) -> threading.Thread:
        q_src = shlex.quote(source_path)
        q_dst = shlex.quote(str(self.native_so_path))
        q_spa = shlex.quote(str(self.spa_lhdc_path))
        cmd = (
            f"python3 tools/extract_rom_lhdc.py {q_src} --out extracted && "
            f"make -C backends/native-aot all && "
            f"if [ -f {q_spa} ]; then "
            f"install -Dm755 backends/native-aot/build/liblhdc_native.so {q_dst} && "
            f"systemctl --user daemon-reload && "
            f"systemctl --user restart pipewire.service wireplumber.service; "
            f"fi"
        )
        # Clear any forced opensource override before restarting
        if self.read_forced_backend() == "opensource":
            self.write_force_backend(None)
        return self.run_shell_streaming(cmd, on_line, on_done)

    def build_and_install_spa(
        self,
        backend_mode: str,
        pw_ver: str,
        on_line: Callable[[str], None],
        on_done: Callable[[int], None],
    ) -> threading.Thread:
        q_mode = shlex.quote(backend_mode)
        pw_flag = f"--pw-ver {shlex.quote(pw_ver.strip())}" if pw_ver.strip() else ""
        cmd = (
            f"./platforms/linux-pipewire/scripts/build-pipewire-spa.sh --backend {q_mode} {pw_flag} && "
            f"./platforms/linux-pipewire/scripts/install-user.sh && "
            f"systemctl --user daemon-reload && "
            f"systemctl --user restart pipewire.service wireplumber.service"
        )
        return self.run_shell_streaming(cmd, on_line, on_done)

    def uninstall_overlay(
        self,
        on_line: Callable[[str], None],
        on_done: Callable[[int], None],
    ) -> threading.Thread:
        return self.run_shell_streaming(
            "./platforms/linux-pipewire/scripts/uninstall-user.sh",
            on_line,
            on_done,
        )

    def restart_audio_services(
        self,
        on_line: Callable[[str], None],
        on_done: Callable[[int], None],
    ) -> threading.Thread:
        return self.run_shell_streaming(
            "systemctl --user daemon-reload && systemctl --user restart pipewire.service wireplumber.service",
            on_line,
            on_done,
        )

    def install_desktop_entry(self, data_home: Optional[Path] = None) -> Path:
        xdg_data = Path(data_home) if data_home else Path(
            os.environ.get("XDG_DATA_HOME") or (self.home_dir / ".local/share")
        )
        apps_dir = xdg_data / "applications"
        icons_dir = xdg_data / "icons/hicolor/scalable/apps"
        apps_dir.mkdir(parents=True, exist_ok=True)
        icons_dir.mkdir(parents=True, exist_ok=True)

        src_icon = self.repo_root / "platforms/linux-pipewire/gui/lhdc4pc.svg"
        if src_icon.is_file():
            shutil.copy2(src_icon, icons_dir / "lhdc4pc.svg")

        launcher = self.repo_root / "platforms/linux-pipewire/scripts/lhdc-manager"
        desktop_in = self.repo_root / "platforms/linux-pipewire/gui/lhdc4pc-manager.desktop.in"
        tpl = desktop_in.read_text(encoding="utf-8")
        rendered = tpl.replace("@EXEC_PATH@", str(launcher)).replace("@ICON_NAME@", "lhdc4pc")
        out_desktop = apps_dir / "lhdc4pc-manager.desktop"
        out_desktop.write_text(rendered, encoding="utf-8")
        return out_desktop
