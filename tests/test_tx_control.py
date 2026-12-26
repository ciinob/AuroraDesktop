# -*- coding: utf-8 -*-
"""Unit & headless Qt tests for TXControl hardware backend, CPU Boost persistence fix & UI."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from tx_control_widget import (
    TxControlFlyout,
    TxControlPanel,
    TxManualModeDialog,
    TxPerformanceTaskbarWidget,
    TxSysInfoDialog,
)
from tx_hardware import (
    AsusACPI,
    DEFAULT_TX_CONFIG,
    HardwareCapabilities,
    TxHardwareManager,
    _SystemCpuUsageReader,
    _get_battery_status,
    _get_fixed_disks,
    _get_virtual_memory_info,
    estimate_fan_noise_dba,
    normalize_tx_cfg,
)


class _MockPower:
    def __init__(self) -> None:
        self.schemes = {
            "381b4222-f694-41f0-9685-ff5bb260df2e": "平衡",
            "27fa6203-3987-4dcc-918d-748559d549ec": "Performance",
            "6fecc5ae-f350-48a5-b669-b472cb895ccf": "Turbo",
        }
        self.active = "27fa6203-3987-4dcc-918d-748559d549ec"
        # Intentionally simulate the user's real bug: diverging boost per scheme
        self.boost_ac = {
            "381b4222-f694-41f0-9685-ff5bb260df2e": 2,
            "27fa6203-3987-4dcc-918d-748559d549ec": 0,
            "6fecc5ae-f350-48a5-b669-b472cb895ccf": 4,
        }
        self.boost_dc = dict(self.boost_ac)
        self.max_ac = {g: 100 for g in self.schemes}
        self.max_dc = {g: 100 for g in self.schemes}
        self.last_apply_all_schemes: bool | None = None

    def get_active_scheme_name(self) -> str:
        return self.schemes[self.active]

    def apply_windows_mode(self, mode_key: str) -> dict:
        mapping = {
            "windows": "381b4222-f694-41f0-9685-ff5bb260df2e",
            "silent": "381b4222-f694-41f0-9685-ff5bb260df2e",
            "performance": "27fa6203-3987-4dcc-918d-748559d549ec",
            "turbo": "6fecc5ae-f350-48a5-b669-b472cb895ccf",
            "manual": "6fecc5ae-f350-48a5-b669-b472cb895ccf",
        }
        self.active = mapping.get(mode_key, self.active)
        return {"scheme_guid": self.active, "scheme_name": self.schemes[self.active], "scheme_ok": True, "overlay_ok": True}

    def get_cpu_boost_settings(self, scheme_guid: str | None = None) -> dict[str, int]:
        g = scheme_guid or self.active
        return {
            "cpu_boost_mode": self.boost_ac[g],
            "cpu_max_state": self.max_ac[g],
            "ac_boost": self.boost_ac[g],
            "dc_boost": self.boost_dc[g],
        }

    def set_cpu_boost_settings(self, boost_mode: int, max_state: int = 100, apply_all_schemes: bool = True) -> bool:
        self.last_apply_all_schemes = apply_all_schemes
        targets = self.schemes.keys() if apply_all_schemes else [self.active]
        for g in targets:
            self.boost_ac[g] = boost_mode
            self.boost_dc[g] = boost_mode
            self.max_ac[g] = max_state
            self.max_dc[g] = max_state
        return True


class _MockAcpi:
    def __init__(self) -> None:
        self.capabilities = HardwareCapabilities(
            connected=True,
            performance_mode=True,
            cpu_fan=True,
            gpu_fan=True,
            cpu_temp=True,
            fan_curve=True,
            gpu_base_tgp=55,
            gpu_max_extra_tgp=45,
            gpu_power_control=True,
            gpu_boost_control=True,
            gpu_boost_max=15,
            gpu_temp_control=True,
            battery_limit=True,
        )
        self.last_mode = None
        self.battery_limit = 100

    def is_connected(self) -> bool:
        return True

    def set_performance_mode(self, mode_key: str) -> dict:
        self.last_mode = mode_key
        return {"ok": True, "raw_result": 1, "firmware_code": 0}

    def apply_manual_profile(self, _manual_cfg: dict) -> dict:
        return {"mode_ok": True, "cpu_fan_ok": True, "gpu_fan_ok": True, "gpu_power_ok": True, "gpu_boost_ok": True}

    def set_battery_limit(self, limit: int) -> bool:
        self.battery_limit = limit
        return True

    def get_default_fan_curve(self, _fan: str, _mode: str = "performance") -> dict:
        return {"temps": [30, 40, 50, 60, 70, 78, 84, 90], "speeds": [5, 14, 24, 34, 46, 60, 74, 88]}

    def close(self) -> None:
        pass


class _MockMonitor:
    def __init__(self) -> None:
        self.model_full = "TX Gaming FA608UM_FA608UM"

    def get_static_info(self) -> dict:
        return {
            "brand_title": "TX Gaming",
            "model_code": "FA608UM",
            "model_full": self.model_full,
            "cpu_name": "AMD Ryzen 7 260 w/ Radeon 780M Graphics",
            "cpu_base_mhz": 3800,
            "cpu_max_mhz": 5100,
            "cpu_cores": 8,
            "cpu_threads": 16,
            "gpu_spec": "NVIDIA GeForce RTX 5060 Laptop GPU @ 8GB 128 bits",
            "gpu_name": "NVIDIA GeForce RTX 5060 Laptop GPU",
            "ram_speed_mts": 5600,
            "armoury_running": False,
        }

    def read_snapshot(self) -> dict:
        return {
            "timestamp": 1.0,
            "light": False,
            "acpi_connected": True,
            "cpu": {"clock_mhz": 3700, "peak_mhz": 3800, "max_mhz": 5100, "usage_percent": 22, "ram_speed_mts": 5600, "temp_c": 54, "voltage_mv": 1200, "voltage_live": False},
            "gpu": {"available": True, "sleeping": False, "clock_mhz": 1650, "base_clock_mhz": 1440, "max_clock_mhz": 2600, "usage_percent": 15, "mem_clock_mhz": 12000, "temp_c": 46, "voltage_mv": 720, "power_w": 18.4, "max_tgp_w": 115, "vram_used_gb": 1.2, "vram_total_gb": 8.0},
            "fan": {"cpu_rpm": 2600, "gpu_rpm": 2500, "max_rpm": 6200, "noise_dba": 26.5},
            "memory": {"storage_used_gb": 320.0, "storage_total_gb": 1024.0, "storage_percent": 31.3, "drives": [{"drive": "C:", "used_gb": 120.0, "total_gb": 300.0, "free_gb": 180.0, "percent": 40.0}], "ram_used_gb": 12.0, "ram_total_gb": 32.0, "ram_avail_gb": 20.0, "ram_percent": 37.5},
            "battery": {"present": True, "percent": 100, "plugged": True},
        }

    def read_light_snapshot(self) -> dict:
        return {
            "timestamp": 1.0,
            "light": True,
            "acpi_connected": True,
            "cpu": {"temp_c": 54},
            "gpu": {"sleeping": False, "temp_c": 46, "power_w": 18.4},
            "fan": {"cpu_rpm": 2600, "gpu_rpm": 2500, "max_rpm": 6200, "noise_dba": 26.5},
            "battery": {"present": True, "percent": 100, "plugged": True},
        }

    def close(self) -> None:
        pass


class TestTxConfigAndCpuBoostPersistence(unittest.TestCase):
    def test_normalize_legacy_txcontrol_config(self):
        legacy = {
            "current_mode": "turbo",
            "battery_limit": 80,
            "manual": {
                "cpu_curve": {"temps": [20, 55, 59, 62, 66, 74, 77, 255], "speeds": [10, 5, 20, 30, 40, 50, 60, 120]},
                "gpu_extra_tgp": 999,
                "cpu_boost_mode": 4,
                "cpu_max_state": 95,
            },
        }
        norm = normalize_tx_cfg(legacy)
        self.assertEqual(norm["current_mode"], "turbo")
        self.assertEqual(norm["battery_limit"], 80)
        self.assertTrue(norm["cpu_boost_lock_all_modes"])
        self.assertEqual(norm["cpu_boost_mode"], 4)
        self.assertEqual(norm["cpu_max_state"], 95)
        self.assertEqual(norm["manual"]["gpu_extra_tgp"], 90)
        self.assertTrue(all(v == 4 for v in norm["mode_boost_map"].values()))
        # Sanitized curve has strictly increasing temps <= 100 and non-decreasing speeds <= 100
        temps = norm["manual"]["cpu_curve"]["temps"]
        speeds = norm["manual"]["cpu_curve"]["speeds"]
        self.assertTrue(all(temps[i] < temps[i + 1] for i in range(7)))
        self.assertTrue(all(speeds[i] <= speeds[i + 1] for i in range(7)))
        self.assertLessEqual(temps[-1], 100)
        self.assertLessEqual(speeds[-1], 100)

    def test_cpu_boost_locked_persists_across_all_mode_switches_and_manual_exit(self):
        power = _MockPower()
        acpi = _MockAcpi()
        mgr = TxHardwareManager(acpi=acpi, power=power, monitor=_MockMonitor())
        cfg = copy.deepcopy(DEFAULT_TX_CONFIG)

        # User sets CPU Boost to 0 ("关闭") while locked
        res = mgr.set_cpu_boost(0, 100, cfg)
        self.assertTrue(res["ok"])
        self.assertTrue(power.last_apply_all_schemes)
        cfg = res["cfg"]
        # ALL schemes (AC and DC) must now have boost=0
        for g in power.schemes:
            self.assertEqual(power.boost_ac[g], 0)
            self.assertEqual(power.boost_dc[g], 0)

        # Switch across every single mode including entering and exiting manual
        for mode in ("performance", "turbo", "silent", "windows", "manual", "performance"):
            s_res = mgr.switch_mode(mode, cfg)
            cfg = s_res["cfg"]
            self.assertEqual(cfg["cpu_boost_mode"], 0)
            self.assertEqual(power.get_cpu_boost_settings()["cpu_boost_mode"], 0)
            # Never clobbered back to 2 on manual exit!
            self.assertNotEqual(power.get_cpu_boost_settings()["cpu_boost_mode"], 2)

    def test_verify_and_enforce_boost_recovers_external_drift(self):
        power = _MockPower()
        acpi = _MockAcpi()
        mgr = TxHardwareManager(acpi=acpi, power=power, monitor=_MockMonitor())
        cfg = copy.deepcopy(DEFAULT_TX_CONFIG)
        cfg["cpu_boost_mode"] = 0
        cfg["cpu_boost_lock_all_modes"] = True

        # Simulate ASUSOptimization or Windows resetting Turbo/Performance boost to 4
        for g in power.schemes:
            power.boost_ac[g] = 4
            power.boost_dc[g] = 4

        res = mgr.verify_and_enforce_boost(cfg)
        self.assertTrue(res["drifted"])
        self.assertTrue(res["ok"])
        for g in power.schemes:
            self.assertEqual(power.boost_ac[g], 0)
            self.assertEqual(power.boost_dc[g], 0)

    def test_cpu_boost_unlocked_tracks_per_mode_map(self):
        power = _MockPower()
        acpi = _MockAcpi()
        mgr = TxHardwareManager(acpi=acpi, power=power, monitor=_MockMonitor())
        cfg = copy.deepcopy(DEFAULT_TX_CONFIG)
        cfg = mgr.set_boost_lock_all_modes(False, cfg)["cfg"]

        # Set silent -> 0, turbo -> 2
        cfg = mgr.switch_mode("silent", cfg)["cfg"]
        cfg = mgr.set_cpu_boost(0, 100, cfg)["cfg"]
        cfg = mgr.switch_mode("turbo", cfg)["cfg"]
        cfg = mgr.set_cpu_boost(2, 100, cfg)["cfg"]

        # Switching back to silent restores 0; back to turbo restores 2
        cfg = mgr.switch_mode("silent", cfg)["cfg"]
        self.assertEqual(cfg["cpu_boost_mode"], 0)
        self.assertEqual(power.get_cpu_boost_settings()["cpu_boost_mode"], 0)
        cfg = mgr.switch_mode("turbo", cfg)["cfg"]
        self.assertEqual(cfg["cpu_boost_mode"], 2)
        self.assertEqual(power.get_cpu_boost_settings()["cpu_boost_mode"], 2)


class TestPureWin32TelemetryHelpers(unittest.TestCase):
    def test_helpers_return_valid_values(self):
        vm = _get_virtual_memory_info()
        self.assertGreater(vm["ram_total_gb"], 0.0)
        disks = _get_fixed_disks()
        self.assertGreater(disks["total_gb"], 0.0)
        self.assertGreater(len(disks["drives"]), 0)
        bat = _get_battery_status()
        self.assertIn("percent", bat)
        cpu = _SystemCpuUsageReader()
        pct = cpu.read()
        self.assertGreaterEqual(pct, 0)
        self.assertLessEqual(pct, 100)
        self.assertEqual(estimate_fan_noise_dba(0, 0), 0.0)
        self.assertGreater(estimate_fan_noise_dba(3000, 3000), 20.0)
        tc, sc = AsusACPI._sanitize_curve([255, 50, 50, 60, 70, 80, 90, 95], [10, 5, 20, 30, 40, 50, 60, 120])
        self.assertEqual(len(tc), 8)
        self.assertEqual(len(sc), 8)


class TestTxControlQtWidgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_panel_dialogs_flyout_and_taskbar_badge_render(self):
        mgr = TxHardwareManager(acpi=_MockAcpi(), power=_MockPower(), monitor=_MockMonitor())
        cfg = copy.deepcopy(DEFAULT_TX_CONFIG)

        panel = TxControlPanel(tx_cfg=cfg, manager=mgr)
        try:
            panel.resize(740, 680)
            panel._on_snapshot(mgr.read_full_snapshot())
            pm = panel.grab()
            self.assertFalse(pm.isNull())
        finally:
            panel.shutdown()

        manual = TxManualModeDialog(
            manual_cfg=cfg["manual"],
            capabilities=mgr.get_capabilities_dict(),
            get_bios_curve_fn=mgr.get_default_fan_curve,
            on_save_fn=lambda _m, _a: None,
        )
        manual.update_live_temps(55, 47, 2600, 2500)
        self.assertFalse(manual.grab().isNull())
        manual.close()

        info = TxSysInfoDialog(
            static_info=mgr.get_static_info(),
            capabilities=mgr.get_capabilities_dict(),
            logs=["[12:00:00] test ok"],
        )
        self.assertFalse(info.grab().isNull())
        info.close()

        badge = TxPerformanceTaskbarWidget(tx_cfg_provider=lambda: cfg)
        badge._running = True
        badge._sync_position()
        badge.update_live_snapshot(mgr.read_light_snapshot())
        self.assertFalse(badge.grab().isNull())
        badge.shutdown()

        flyout = TxControlFlyout(
            tx_cfg_provider=lambda: cfg,
            theme_provider=lambda: ("#2dd4bf", "#38bdf8", "#818cf8"),
            manager=mgr,
        )
        try:
            flyout._on_snapshot(mgr.read_light_snapshot())
            self.assertFalse(flyout.grab().isNull())
            # Position calculation smoke check
            flyout.toggle_at_anchor(QRect(1500, 1000, 62, 30))
            flyout.dismiss()
        finally:
            flyout.shutdown()


if __name__ == "__main__":
    unittest.main()
