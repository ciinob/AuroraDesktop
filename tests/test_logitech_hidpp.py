# -*- coding: utf-8 -*-
"""Unit & headless Qt tests for Logitech HID++ 2.0 engine and G-HUB-style control UI."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

import battery_widget
import logitech_hidpp as lh
from logitech_hidpp import (
    DpiCapabilities,
    FEAT_ADJUSTABLE_DPI,
    FEAT_DEVICE_NAME,
    FEAT_ONBOARD_PROFILES,
    FEAT_REPORT_RATE,
    FEAT_UNIFIED_BATTERY,
    FEAT_WIRELESS_STATUS,
    LogitechHidppManager,
    LogitechMouseState,
    LogitechWakeRestoreGuard,
    _DiscoveredDevice,
    _HidEndpointGroup,
    classify_hidpp_notification,
    format_device_display_name,
    parse_battery_status_legacy,
    parse_battery_voltage,
    parse_dpi_list_payload,
    parse_extended_report_rate_mask,
    parse_report_rate_mask,
    parse_unified_battery_status,
    report_rate_hz_to_ms,
    voltage_mv_to_percent,
)
from mouse_control_widget import (
    DpiMultiSliderWidget,
    LogitechMouseControlPanel,
    MouseControlFlyout,
    build_dpi_scale_anchors,
    dpi_to_norm,
    norm_to_dpi,
    normalize_mouse_cfg,
    sync_presets_with_live_dpi,
)


class _MockChannel:
    """Deterministic fake HID++ 2.0 channel simulating a PRO X SUPERLIGHT."""

    def __init__(self):
        self.is_open = True
        self.dpi = 3550
        self.default_dpi = 800
        self.report_interval_ms = 1
        self.battery_soc = 88
        self.charging_status = 0
        self.closed = False

    def close(self):
        self.closed = True
        self.is_open = False

    def request(self, dev_idx, feat_idx, func_id, params=b"", timeout_ms=450):
        # IRoot ping
        if feat_idx == 0x00 and func_id == 0x01:
            return ("OK", bytes([0x04, 0x02, params[2] if len(params) >= 3 else 0x5A]) + b"\x00" * 13)
        # Unified Battery (idx 6)
        if feat_idx == 6 and func_id == 0x01:
            return ("OK", bytes([self.battery_soc, 0x08, self.charging_status, 0x00]) + b"\x00" * 12)
        # Onboard Profiles (idx 7)
        if feat_idx == 7 and func_id == 0x02:
            return ("OK", bytes([0x02]) + b"\x00" * 15)
        # Report Rate (idx 9)
        if feat_idx == 9 and func_id == 0x01:
            return ("OK", bytes([self.report_interval_ms]) + b"\x00" * 15)
        if feat_idx == 9 and func_id == 0x02:
            self.report_interval_ms = params[0]
            return ("OK", bytes([self.report_interval_ms]) + b"\x00" * 15)
        # Adjustable DPI (idx 10)
        if feat_idx == 10 and func_id == 0x02:
            return (
                "OK",
                bytes([
                    0x00,
                    (self.dpi >> 8) & 0xFF, self.dpi & 0xFF,
                    (self.default_dpi >> 8) & 0xFF, self.default_dpi & 0xFF,
                ]) + b"\x00" * 11,
            )
        if feat_idx == 10 and func_id == 0x03:
            self.dpi = (params[1] << 8) | params[2]
            return ("OK", bytes([0x00, params[1], params[2]]) + b"\x00" * 13)
        return None


class TestHidppProtocolParsing(unittest.TestCase):
    def test_parse_dpi_range_payload_superlight(self):
        # Real payload from PRO X SUPERLIGHT: sensor=0, min=100 (0x0064), step=50 (0xE032), max=25600 (0x6400)
        payload = bytes.fromhex("000064e0326400000000000000000000")
        caps = parse_dpi_list_payload(payload)
        self.assertEqual(caps.min_dpi, 100)
        self.assertEqual(caps.max_dpi, 25600)
        self.assertEqual(caps.step, 50)
        self.assertEqual(caps.discrete_values, ())
        self.assertEqual(caps.snap(3530), 3550)
        self.assertEqual(caps.snap(3520), 3500)
        self.assertEqual(caps.snap(50), 100)
        self.assertEqual(caps.snap(99999), 25600)

    def test_parse_dpi_discrete_list(self):
        payload = bytes([0x00, 0x01, 0x90, 0x03, 0x20, 0x06, 0x40, 0x00, 0x00])
        caps = parse_dpi_list_payload(payload)
        self.assertEqual(caps.discrete_values, (400, 800, 1600))
        self.assertEqual(caps.snap(750), 800)
        self.assertEqual(caps.snap(1500), 1600)

    def test_parse_report_rates_standard_and_extended(self):
        # 0x8B = bits 0 (1ms=1000Hz), 1 (2ms=500Hz), 3 (4ms=250Hz), 7 (8ms=125Hz)
        self.assertEqual(parse_report_rate_mask(0x8B), (1000, 500, 250, 125))
        self.assertEqual(report_rate_hz_to_ms(1000), 1)
        self.assertEqual(report_rate_hz_to_ms(500), 2)
        self.assertEqual(report_rate_hz_to_ms(250), 4)
        self.assertEqual(report_rate_hz_to_ms(125), 8)
        self.assertEqual(parse_extended_report_rate_mask(0b01111111), (8000, 4000, 2000, 1000, 500, 250, 125))

    def test_parse_battery_features(self):
        # 0x1004 Unified Battery: 88% discharging
        b1 = parse_unified_battery_status(bytes([0x58, 0x08, 0x00, 0x00]), caps_flags=0x07)
        self.assertEqual(b1.percent, 88)
        self.assertFalse(b1.charging)
        # 0x1004 recharging
        b2 = parse_unified_battery_status(bytes([0x40, 0x04, 0x01, 0x01]), caps_flags=0x07)
        self.assertEqual(b2.percent, 64)
        self.assertTrue(b2.charging)
        # 0x1001 Voltage: 4067 mV -> 90%, charging bit set
        b3 = parse_battery_voltage(bytes([(4067 >> 8) & 0xFF, 4067 & 0xFF, 0x80]))
        self.assertEqual(b3.percent, 90)
        self.assertTrue(b3.charging)
        self.assertEqual(voltage_mv_to_percent(4200), 100)
        self.assertEqual(voltage_mv_to_percent(3400), 0)
        # 0x1000 Legacy
        b4 = parse_battery_status_legacy(bytes([75, 50, 0]))
        self.assertEqual(b4.percent, 75)
        self.assertFalse(b4.charging)

    def test_friendly_name_mapping(self):
        self.assertEqual(format_device_display_name("PRO X Wireless", 0xC547), "PRO X SUPERLIGHT")
        self.assertEqual(format_device_display_name("G502 X LIGHTSPEED", 0xC547), "G502 X LIGHTSPEED")

    def test_manager_mocked_read_and_write_roundtrip(self):
        mgr = LogitechHidppManager()
        ch = _MockChannel()
        ep = _HidEndpointGroup(key="mock", vid=0x046D, pid=0xC547, usage_page=0xFF00, long_path="mock")
        mgr._channel = ch
        mgr._device = _DiscoveredDevice(
            endpoint=ep,
            dev_idx=1,
            protocol="4.2",
            raw_name="PRO X Wireless",
            display_name="PRO X SUPERLIGHT",
            features={
                FEAT_DEVICE_NAME: 3,
                FEAT_UNIFIED_BATTERY: 6,
                FEAT_ONBOARD_PROFILES: 7,
                FEAT_REPORT_RATE: 9,
                FEAT_ADJUSTABLE_DPI: 10,
            },
            battery_caps_flags=0x07,
            dpi_caps=DpiCapabilities(100, 25600, 50),
            supported_report_rates=(1000, 500, 250, 125),
        )
        st = mgr.read_state()
        self.assertTrue(st.connected)
        self.assertEqual(st.name, "PRO X SUPERLIGHT")
        self.assertEqual(st.battery_percent, 88)
        self.assertEqual(st.current_dpi, 3550)
        self.assertEqual(st.current_report_rate, 1000)

        ok, new_dpi, err = mgr.set_dpi(1615)
        self.assertTrue(ok)
        self.assertEqual(new_dpi, 1600)
        self.assertEqual(err, "")
        self.assertEqual(ch.dpi, 1600)

        ok_r, new_r, err_r = mgr.set_report_rate(500)
        self.assertTrue(ok_r)
        self.assertEqual(new_r, 500)
        self.assertEqual(err_r, "")
        self.assertEqual(ch.report_interval_ms, 2)

        mgr.close()
        self.assertTrue(ch.closed)

    def test_classify_hidpp_wake_and_sleep_notifications(self):
        # HID++ 1.0 Device Connection (0x10, dev=1, sub_id=0x41): bit6=0 => WAKE, bit6=1 => SLEEP
        self.assertEqual(classify_hidpp_notification(bytes([0x10, 0x01, 0x41, 0x04, 0x11, 0x20, 0x40])), ("WAKE", 1))
        self.assertEqual(classify_hidpp_notification(bytes([0x10, 0x01, 0x41, 0x04, 0x51, 0x20, 0x40])), ("SLEEP", 1))
        # HID++ 2.0 WirelessDeviceStatus (0x1D4B at feat_idx=4), event 0x00, status=0x01 => WAKE
        pkt_1d4b = bytes([0x11, 0x01, 0x04, 0x00, 0x01, 0x01, 0x01]) + b"\x00" * 13
        self.assertEqual(classify_hidpp_notification(pkt_1d4b, wireless_status_feat_idx=4), ("WAKE", 1))
        # Unrelated notification ignored
        self.assertIsNone(classify_hidpp_notification(bytes([0x11, 0x01, 0x06, 0x10, 0x58, 0x08]) + b"\x00" * 14, 4))

    def test_wake_restore_guard_reapplies_dpi_and_rate_from_default(self):
        mgr = LogitechHidppManager()
        ch = _MockChannel()
        # Simulate mouse waking up from deep sleep at firmware default 800 DPI & 500 Hz
        ch.dpi = 800
        ch.report_interval_ms = 2
        ep = _HidEndpointGroup(key="mock", vid=0x046D, pid=0xC547, usage_page=0xFF00, long_path="mock")
        mgr._channel = ch
        mgr._device = _DiscoveredDevice(
            endpoint=ep,
            dev_idx=1,
            protocol="4.2",
            raw_name="PRO X Wireless",
            display_name="PRO X SUPERLIGHT",
            features={
                FEAT_DEVICE_NAME: 3,
                FEAT_WIRELESS_STATUS: 4,
                FEAT_UNIFIED_BATTERY: 6,
                FEAT_ONBOARD_PROFILES: 7,
                FEAT_REPORT_RATE: 9,
                FEAT_ADJUSTABLE_DPI: 10,
            },
            battery_caps_flags=0x07,
            dpi_caps=DpiCapabilities(100, 25600, 50),
            supported_report_rates=(1000, 500, 250, 125),
        )
        restored_states = []
        cfg = {"last_dpi": 3550, "last_report_rate": 1000, "auto_restore_on_wake": True}
        guard = LogitechWakeRestoreGuard(
            desired_cfg_provider=lambda: cfg,
            on_restored=lambda st: restored_states.append(st),
            manager=mgr,
        )
        changed = guard._restore_if_needed(reason="event")
        self.assertTrue(changed)
        self.assertEqual(ch.dpi, 3550)
        self.assertEqual(ch.report_interval_ms, 1)
        self.assertEqual(len(restored_states), 1)
        self.assertEqual(restored_states[0].current_dpi, 3550)
        self.assertEqual(restored_states[0].current_report_rate, 1000)

        # Second call when already at 3550/1000 should be a no-op
        self.assertFalse(guard._restore_if_needed(reason="wake_poll"))

        # Disabled auto_restore should never overwrite
        ch.dpi = 800
        cfg["auto_restore_on_wake"] = False
        self.assertFalse(guard._restore_if_needed(reason="event"))
        self.assertEqual(ch.dpi, 800)
        mgr.close()


class TestNonLinearScaleAndConfigSync(unittest.TestCase):
    def test_superlight_anchors_and_roundtrip(self):
        caps = DpiCapabilities(100, 25600, 50)
        anchors = build_dpi_scale_anchors(100, 25600)
        self.assertEqual(anchors, (100, 1000, 2000, 3000, 4000, 14800, 25600))
        for dpi in (100, 400, 800, 1600, 3550, 4000, 6400, 14800, 25600):
            n = dpi_to_norm(dpi, anchors)
            self.assertGreaterEqual(n, 0.0)
            self.assertLessEqual(n, 1.0)
            back = norm_to_dpi(n, anchors, caps)
            self.assertEqual(back, dpi)

    def test_sync_presets_with_live_dpi(self):
        caps = DpiCapabilities(100, 25600, 50)
        cfg = normalize_mouse_cfg({"presets": [400, 800, 1600, 6400], "active_index": 1, "shift_index": 0}, caps)
        synced = sync_presets_with_live_dpi(cfg, 3550, caps)
        self.assertEqual(synced["presets"], [400, 800, 1600, 3550, 6400])
        self.assertEqual(synced["active_index"], 3)
        self.assertEqual(synced["shift_index"], 0)


class TestMouseControlQtWidgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_slider_panel_and_flyout_headless_render(self):
        mgr = LogitechHidppManager()
        ch = _MockChannel()
        ep = _HidEndpointGroup(key="mock", vid=0x046D, pid=0xC547, usage_page=0xFF00, long_path="mock")
        mgr._channel = ch
        mgr._device = _DiscoveredDevice(
            endpoint=ep,
            dev_idx=1,
            protocol="4.2",
            raw_name="PRO X Wireless",
            display_name="PRO X SUPERLIGHT",
            features={
                FEAT_DEVICE_NAME: 3,
                FEAT_UNIFIED_BATTERY: 6,
                FEAT_ONBOARD_PROFILES: 7,
                FEAT_REPORT_RATE: 9,
                FEAT_ADJUSTABLE_DPI: 10,
            },
            battery_caps_flags=0x07,
            dpi_caps=DpiCapabilities(100, 25600, 50),
            supported_report_rates=(1000, 500, 250, 125),
        )

        panel = LogitechMouseControlPanel(
            mouse_cfg={"presets": [400, 800, 1600, 3550, 6400], "active_index": 3, "shift_index": 0},
            manager=mgr,
        )
        try:
            panel.resize(740, 560)
            panel._on_state_refreshed(mgr.read_state())
            pm = panel.grab()
            self.assertFalse(pm.isNull())
            self.assertEqual(panel.lbl_device_name.text(), "PRO X SUPERLIGHT")
            self.assertEqual(panel.dpi_slider.presets(), [400, 800, 1600, 3550, 6400])
            self.assertEqual(panel.dpi_slider.active_index(), 3)

            # Exercise inline editor open/close without crash
            panel.dpi_slider.open_inline_editor(3)
            self.assertIsNotNone(panel.dpi_slider._inline_edit)
            panel.dpi_slider._inline_edit.setText("3600")
            panel.dpi_slider._close_inline_editor(commit=True)
            self.assertIn(3600, panel.dpi_slider.presets())

            # Exercise shift toggle & reset defaults
            panel._on_set_current_as_shift()
            self.assertEqual(panel._cfg["shift_index"], panel._cfg["active_index"])
            panel._on_reset_defaults()
            self.assertIn(800, panel._cfg["presets"])
        finally:
            panel.shutdown()
            panel.close()

        flyout = MouseControlFlyout(
            mouse_cfg_provider=lambda: {"presets": [400, 800, 1600, 3550, 6400], "active_index": 3, "shift_index": 0},
            theme_provider=lambda: (QColor("#2dd4bf"), QColor("#38bdf8"), QColor("#818cf8")),
            manager=mgr,
        )
        try:
            flyout._on_state_refreshed(mgr.read_state())
            pm_f = flyout.grab()
            self.assertFalse(pm_f.isNull())
            self.assertEqual(flyout.lbl_name.text(), "PRO X SUPERLIGHT")
        finally:
            flyout.shutdown()
            mgr.close()

    def test_battery_widget_prefers_native_hidpp(self):
        fake_state = LogitechMouseState(
            connected=True,
            name="PRO X SUPERLIGHT",
            battery_percent=88,
            charging=False,
            current_dpi=3550,
            current_report_rate=1000,
        )
        fake_mgr = mock.MagicMock()
        fake_mgr.read_state.return_value = fake_state
        with mock.patch.object(battery_widget, "get_shared_hidpp_manager", return_value=fake_mgr):
            info = battery_widget.read_mouse_battery()
            self.assertEqual(info.name, "PRO X SUPERLIGHT")
            self.assertEqual(info.percent, 88)
            self.assertEqual(info.source, "HID++ 2.0")
            self.assertEqual(info.dpi, 3550)
            self.assertEqual(info.report_rate, 1000)
            self.assertTrue(info.is_logitech_hidpp)


if __name__ == "__main__":
    unittest.main()
