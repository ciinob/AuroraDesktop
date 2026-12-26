# -*- coding: utf-8 -*-
"""Unit & headless Qt tests for Sony INZONE H9 II HID engine, APO YAML math, and UI."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

import sony_inzone as si
from sony_inzone import (
    ADDR_PC_TO_DONGLE,
    ADDR_PC_TO_HEADSET,
    ANC_AMBIENT,
    ANC_NOISE_CANCEL,
    ANC_OFF,
    EVT_ANC_AMBIENT,
    EVT_BATTERY,
    EVT_GAME_CHAT_BALANCE,
    EVT_HP_VOLUME,
    EVT_LINK_STATUS,
    EVT_MICROPHONE,
    EVT_MODEL_INFO,
    EVT_SIDETONE,
    EVT_TYPE_GET,
    EVT_TYPE_NTFY,
    EVT_TYPE_RET,
    EVT_TYPE_SET,
    InzoneApoStore,
    InzoneHeadsetState,
    SonyInzoneManager,
    build_hci_command,
    compute_peaking_biquad,
    parse_anc_param,
    parse_battery_param,
    parse_hci_event_report,
    parse_model_info_param,
    update_sony_apo_yaml_text,
    update_sony_mic_agc_yaml_text,
    wrap_hid_report,
)
from headset_control_widget import (
    HeadsetBatteryTaskbarWidget,
    HeadsetControlFlyout,
    InzoneEqGraphWidget,
    SonyInzoneControlPanel,
    format_balance_label,
    normalize_inzone_cfg,
)

SAMPLE_GAME_YAML = """interamplifier: {2BE3D3DE-07BC-4A20-9218-9BC407645CCD}
virtualizer:
  - enable: true
  - rootpath: C:\\ProgramData\\Sony\\INZONE Hub\\VirtualizeStandard
  - cef_name_hki: downmix.hki
  - coef_name_ba: 
  - alc_cfg_name: alc.cfg

mode_equalizer:
  enable: false

  coeffs:
    - enables: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]

equalizer:
  enable: true

  coeffs:
    - enables: [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0]
    - a1: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    - a2: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    - b0: [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0]
    - b1: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    - b2: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]

  params:
    - enables: [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0]
    - type: [2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 0, 0]
    - fc: [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000, 0, 0]
    - q: [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0, 0]
    - gain: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]

amp1:
    - enable: true
    - gain: -18
alc:
    - enable: true
drc:
    - enable: false
    - uthreshold: 0.4
    - uratio: 13
    - lthreshold: 0.6
    - lratio: 19
"""


class _MockInzoneChannel:
    def __init__(self):
        self.pid = 0x0FA8
        self.is_open = True
        self.closed = False
        self.hp_vol = 14
        self.balance = 60
        self.sidetone = 2
        self.anc = [ANC_NOISE_CANCEL, 20, 0xFF, 0]

    def close(self):
        self.closed = True
        self.is_open = False

    def transact(self, dest_src, event_id, event_type, param=b"", timeout_ms=650):
        if event_id == EVT_LINK_STATUS:
            return EVT_TYPE_RET, bytes([1])
        if event_id == EVT_MODEL_INFO:
            return EVT_TYPE_RET, bytes([5, 4])
        if event_id == EVT_BATTERY:
            return EVT_TYPE_RET, bytes([0, 60])
        if event_id == EVT_HP_VOLUME:
            if event_type == EVT_TYPE_SET:
                self.hp_vol = param[1]
                return EVT_TYPE_NTFY, bytes([0, self.hp_vol, 0xFF])
            return EVT_TYPE_RET, bytes([0, self.hp_vol, 0xFF])
        if event_id == EVT_GAME_CHAT_BALANCE:
            if event_type == EVT_TYPE_SET:
                self.balance = param[0]
                return EVT_TYPE_NTFY, bytes([self.balance])
            return EVT_TYPE_RET, bytes([self.balance])
        if event_id == EVT_SIDETONE:
            if event_type == EVT_TYPE_SET:
                self.sidetone = param[0]
                return EVT_TYPE_NTFY, bytes([self.sidetone, 0xFF])
            return EVT_TYPE_RET, bytes([self.sidetone, 0xFF])
        if event_id == EVT_MICROPHONE:
            return EVT_TYPE_RET, bytes([1, 0xFF, 0xFF])
        if event_id == EVT_ANC_AMBIENT:
            if event_type == EVT_TYPE_SET:
                self.anc = list(param[:4])
                return EVT_TYPE_NTFY, bytes(self.anc)
            return EVT_TYPE_RET, bytes(self.anc)
        return None


class TestSonyInzoneProtocolAndApo(unittest.TestCase):
    def test_hci_command_and_event_framing_matches_spec(self):
        # Worked example from openinzone PROTOCOL.md: GET balance (txn=1) -> checksum 0xBE
        cmd = build_hci_command(ADDR_PC_TO_HEADSET, EVT_GAME_CHAT_BALANCE, EVT_TYPE_GET, 1)
        self.assertEqual(cmd.hex(), "0100fc0896c34122010100be")
        # SET balance=30 (0x1E), txn=0x65 -> checksum 0x41
        cmd_set = build_hci_command(ADDR_PC_TO_HEADSET, EVT_GAME_CHAT_BALANCE, EVT_TYPE_SET, 0x65, bytes([0x1E]))
        self.assertEqual(cmd_set.hex(), "0100fc0996c341220265001e41")
        rep = wrap_hid_report(cmd_set)
        self.assertEqual(len(rep), 64)
        self.assertEqual(rep[0], 0x02)
        self.assertEqual(rep[1], len(cmd_set))

        # Parse worked RX event: 04 FF 0A 00 96 C3 14 22 10 01 00 32 D2
        rx_pkt = bytes.fromhex("04ff0a0096c3142210010032d2")
        rx_rep = bytearray(64)
        rx_rep[0] = 0x02
        rx_rep[1] = len(rx_pkt)
        rx_rep[2:2 + len(rx_pkt)] = rx_pkt
        parsed = parse_hci_event_report(bytes(rx_rep))
        self.assertIsNotNone(parsed)
        addr, eid, etype, txn, param = parsed
        self.assertEqual((addr, eid, etype, txn, param), (0x14, 0x22, 0x10, 1, bytes([0x32])))

    def test_param_parsers(self):
        self.assertEqual(parse_battery_param(bytes([0x00, 0x3C])), 60)
        self.assertEqual(parse_battery_param(bytes([0x00, 76, 0x00, 0xFF, 0xFF, 34])), 76)
        self.assertEqual(parse_model_info_param(bytes([5, 4])), (5, "INZONE H9 II"))
        self.assertEqual(parse_anc_param(bytes([0x01, 0x14, 0xFF, 0x00])), (ANC_NOISE_CANCEL, 20, False))
        self.assertEqual(parse_anc_param(bytes([0x02, 0x0E, 0xFF, 0x01])), (ANC_AMBIENT, 14, True))
        self.assertEqual(format_balance_label(50), "居中 (0)")
        self.assertEqual(format_balance_label(60), "偏向聊天 (+1)")
        self.assertEqual(format_balance_label(30), "偏向游戏 (-2)")

    def test_biquad_matches_sony_apo_exact(self):
        # Reference from real Sony APO YAML: fc=1000Hz, q=2.19, gain=+5dB
        a1, a2, b0, b1, b2 = compute_peaking_biquad(1000.0, 2.19, 5.0, fs=48000.0)
        self.assertAlmostEqual(a1, -1.93954625, places=7)
        self.assertAlmostEqual(a2, 0.95628252, places=7)
        self.assertAlmostEqual(b0, 1.01701221, places=7)
        self.assertAlmostEqual(b1, a1, places=7)
        self.assertAlmostEqual(b2, 0.93927031, places=7)

    def test_apo_yaml_update_and_store_roundtrip(self):
        updated = update_sony_apo_yaml_text(
            SAMPLE_GAME_YAML,
            eq_gains=[0, 0, -2, -3, 4, 5, 3, 2, 0, 0],
            eq_axis="IMMERSIVE",
            surround=True,
            drc_level="HIGH",
            ba_filename="WH-G910N_standard.ba",
            user_virt_dir=r"C:\Test\VirtualizeUser",
        )
        self.assertIn("gain: [0, 0, -2, -3, 4, 5, 3, 2, 0, 0, 0, 0]", updated)
        self.assertIn("cef_name_hki: standard_hrtf.hki", updated)
        self.assertIn("coef_name_ba: WH-G910N_standard.ba", updated)
        self.assertIn("mode_equalizer:\n  enable: true", updated)
        self.assertIn("drc:\n    - enable: true", updated)

        mic_upd = update_sony_mic_agc_yaml_text(SAMPLE_GAME_YAML, False)
        self.assertIn("drc:\n    - enable: false", mic_upd)

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "APO").mkdir()
            (base / "APO" / "{test-game}.yaml").write_text(updated, encoding="utf-8")
            store = InzoneApoStore(sony_appdata_dir=base)
            profs = [{
                "id": "p1",
                "name": "日常",
                "eq_preset": "CUSTOM",
                "eq_axis": "STANDARD",
                "eq_gains": [0, 0, -2, -3, 4, 5, 3, 2, 0, 0],
                "surround": False,
                "drc": "OFF",
            }]
            self.assertTrue(store.save_sound_profiles(profs))
            loaded = store.load_sound_profiles()
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["name"], "日常")
            self.assertEqual(loaded[0]["eq_gains"], [0, 0, -2, -3, 4, 5, 3, 2, 0, 0])

    def test_manager_mocked_hid_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = SonyInzoneManager(apo_store=InzoneApoStore(Path(td)))
            ch = _MockInzoneChannel()
            mgr._channel = ch
            st = mgr.read_state()
            self.assertTrue(st.connected)
            self.assertEqual(st.name, "INZONE H9 II")
            self.assertEqual(st.battery_percent, 60)
            self.assertEqual(st.hp_volume, 14)
            self.assertEqual(st.game_chat_balance, 60)
            self.assertEqual(st.sidetone, 2)
            self.assertEqual(st.anc_mode, ANC_NOISE_CANCEL)

            self.assertEqual(mgr.set_hp_volume(20), (True, 20, ""))
            self.assertEqual(mgr.set_game_chat_balance(40), (True, 40, ""))
            self.assertEqual(mgr.set_sidetone(5), (True, 5, ""))
            self.assertEqual(mgr.set_anc_ambient(mode=ANC_AMBIENT, ambient_level=15, voice_focus=True), (True, (ANC_AMBIENT, 15, True), ""))
            mgr.close()
            self.assertTrue(ch.closed)


class TestSonyInzoneQtWidgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_panel_flyout_and_taskbar_badge_render(self):
        with tempfile.TemporaryDirectory() as td:
            store = InzoneApoStore(Path(td))
            mgr = SonyInzoneManager(apo_store=store)
            mgr._channel = _MockInzoneChannel()
            cfg = normalize_inzone_cfg({
                "active_profile": "日常",
                "profiles": [
                    {"id": "1", "name": "日常", "eq_preset": "CUSTOM", "eq_axis": "STANDARD", "eq_gains": [0, 0, -2, -3, 4, 5, 3, 2, 0, 0], "surround": False, "drc": "OFF"},
                    {"id": "2", "name": "FPS", "eq_preset": "CUSTOM", "eq_axis": "STANDARD", "eq_gains": [0, -1, -2, -3, 4, 5, 2, 1, 0, -1], "surround": False, "drc": "OFF"},
                ],
            }, store)

            panel = SonyInzoneControlPanel(inzone_cfg=cfg, manager=mgr)
            try:
                panel.resize(760, 620)
                panel._on_state_refreshed(mgr.read_state())
                pm = panel.grab()
                self.assertFalse(pm.isNull())
                self.assertEqual(panel.eq_graph.gains(), [0, 0, -2, -3, 4, 5, 3, 2, 0, 0])
                self.assertEqual(panel.combo_profile.currentText(), "日常")
            finally:
                panel.shutdown()
                panel.close()

            flyout = HeadsetControlFlyout(
                inzone_cfg_provider=lambda: cfg,
                theme_provider=lambda: (QColor("#2dd4bf"), QColor("#38bdf8"), QColor("#818cf8")),
                manager=mgr,
            )
            try:
                flyout._on_state_refreshed(mgr.read_state())
                pm_f = flyout.grab()
                self.assertFalse(pm_f.isNull())
            finally:
                flyout.shutdown()

            badge = HeadsetBatteryTaskbarWidget()
            try:
                badge.update_live_state(mgr.read_state(), light_mode=False)
                pm_b = badge.grab()
                self.assertFalse(pm_b.isNull())
                self.assertEqual(pm_b.width(), HeadsetBatteryTaskbarWidget.BADGE_W)
                self.assertEqual(pm_b.height(), HeadsetBatteryTaskbarWidget.BADGE_H)
            finally:
                badge.shutdown()
                mgr.close()


if __name__ == "__main__":
    unittest.main()
