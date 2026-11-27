#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Automated tests for LHDC4PC COUI 17 GUI controller & GTK4 CSS."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

GUI_DIR = Path(__file__).resolve().parent
if str(GUI_DIR) not in sys.path:
    sys.path.insert(0, str(GUI_DIR))

from lhdc_controller import LhdcController, parse_pw_dump
from coui_theme import build_coui_css

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


class TestLhdcGui(unittest.TestCase):
    def test_parse_pw_dump(self) -> None:
        sample = [
            {
                "id": 42,
                "type": "PipeWire:Interface:Device",
                "info": {
                    "props": {
                        "device.api": "bluez5",
                        "device.name": "bluez_card.11_22_33_44_55_66",
                        "device.description": "EDIFIER W830NB",
                        "api.bluez5.address": "11:22:33:44:55:66",
                    },
                    "params": {
                        "Profile": [{"name": "a2dp-sink-lhdc_v5_96k"}],
                        "EnumProfile": [
                            {"index": 0, "name": "off", "description": "Off", "available": "yes"},
                            {"index": 1, "name": "a2dp-sink-sbc", "description": "SBC", "available": "yes"},
                            {"index": 2, "name": "a2dp-sink-lhdc_v5", "description": "LHDC V5 (48 kHz)", "available": "yes"},
                            {"index": 3, "name": "a2dp-sink-lhdc_v5_96k", "description": "LHDC V5 (96 kHz)", "available": "yes"},
                        ],
                    },
                },
            },
            {
                "id": 99,
                "type": "PipeWire:Interface:Node",
                "info": {
                    "state": "running",
                    "props": {
                        "device.api": "bluez5",
                        "node.name": "bluez_output.11_22_33_44_55_66.1",
                        "api.bluez5.codec": "lhdc_v5_96k",
                    },
                    "params": {
                        "Format": [{"rate": 96000, "format": "S24LE", "channels": 2}],
                        "Props": [{"quality": 8}],
                    },
                },
            },
        ]
        dev = parse_pw_dump(sample)
        self.assertIsNotNone(dev)
        assert dev is not None
        self.assertEqual(dev.device_name, "EDIFIER W830NB")
        self.assertEqual(dev.active_profile, "a2dp-sink-lhdc_v5_96k")
        self.assertEqual(dev.node_id, 99)
        self.assertEqual(dev.sample_rate, 96000)
        self.assertEqual(dev.quality_inx, 8)
        self.assertEqual(len(dev.profiles), 3)
        self.assertTrue(any(p.active and p.name == "a2dp-sink-lhdc_v5_96k" for p in dev.profiles))

    def test_controller_temp_home_and_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            rt = Path(tmp) / "run"
            home.mkdir()
            rt.mkdir()
            ctrl = LhdcController(home_dir=home, runtime_dir=rt)

            # Empty telemetry
            t0 = ctrl.read_telemetry()
            self.assertFalse(t0.active)

            # Active telemetry
            (rt / "lhdc4pc-telemetry.json").write_text(
                json.dumps(
                    {
                        "active": True,
                        "backend": "opensource-c99",
                        "capabilities": 129,
                        "codec": "LHDC V5",
                        "profile": "lhdc_v5_96k",
                        "sample_rate": 96000,
                        "bits_per_sample": 24,
                        "bitrate_kbps": 1000,
                        "abr_enabled": False,
                        "features": {"ar": False, "jas": False, "meta": False, "lossless": False},
                        "avg_encode_us": 25.4,
                    }
                ),
                encoding="utf-8",
            )
            t1 = ctrl.read_telemetry()
            self.assertTrue(t1.active)
            self.assertEqual(t1.backend, "opensource-c99")
            self.assertEqual(t1.bitrate_kbps, 1000)

            # Persistent WirePlumber quality preserves codecs
            ctrl.set_persistent_quality("1000")
            self.assertEqual(ctrl.read_persistent_quality(), "1000")
            txt = ctrl.wp_conf_path.read_text(encoding="utf-8")
            self.assertIn("bluez5.codecs", txt)
            ctrl.set_persistent_quality("auto")
            self.assertEqual(ctrl.read_persistent_quality(), "auto")

            # Backend mode drop-in
            ok, _ = ctrl.set_backend_mode("opensource", restart_services=False)
            self.assertTrue(ok)
            self.assertEqual(ctrl.read_forced_backend(), "opensource")
            ok, _ = ctrl.set_backend_mode("auto", restart_services=False)
            self.assertTrue(ok)
            self.assertEqual(ctrl.read_forced_backend(), "")

            # Desktop entry install
            data_home = Path(tmp) / "share"
            desktop = ctrl.install_desktop_entry(data_home=data_home)
            self.assertTrue(desktop.is_file())
            self.assertTrue((data_home / "icons/hicolor/scalable/apps/lhdc4pc.svg").is_file())

    def test_coui_gtk4_css_valid(self) -> None:
        for dark in (False, True):
            provider = Gtk.CssProvider()
            errors: list[str] = []
            provider.connect("parsing-error", lambda _p, _sec, err: errors.append(err.message))
            provider.load_from_data(build_coui_css(dark).encode("utf-8"))
            self.assertEqual(errors, [], f"CSS errors for dark={dark}: {errors}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
