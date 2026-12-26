import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import paths
import widgets


class TestOnedirPaths(unittest.TestCase):
    def test_get_bundle_dir_uses_meipass_in_onedir(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp) / "AuroraDesktop"
            internal_dir = install_dir / "_internal"
            internal_dir.mkdir(parents=True)
            exe_path = install_dir / "AuroraDesktop.exe"
            exe_path.write_bytes(b"")

            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", str(internal_dir), create=True), \
                 mock.patch.object(sys, "executable", str(exe_path)):
                self.assertEqual(paths.get_bundle_dir(), internal_dir)

    def test_get_bundle_dir_falls_back_to_exe_parent_when_meipass_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp) / "AuroraDesktop"
            install_dir.mkdir(parents=True)
            exe_path = install_dir / "AuroraDesktop.exe"
            exe_path.write_bytes(b"")

            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "_MEIPASS", None, create=True), \
                 mock.patch.object(sys, "executable", str(exe_path)):
                self.assertEqual(paths.get_bundle_dir(), install_dir.resolve())

    def test_get_data_root_uses_install_dir_with_existing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp) / "AuroraDesktop"
            install_dir.mkdir(parents=True)
            exe_path = install_dir / "AuroraDesktop.exe"
            exe_path.write_bytes(b"")
            (install_dir / "config.json").write_text("{}", encoding="utf-8")
            (install_dir / "Groups").mkdir()

            with mock.patch.object(sys, "frozen", True, create=True), \
                 mock.patch.object(sys, "executable", str(exe_path)):
                self.assertEqual(paths.get_data_root(), install_dir.resolve())

    def test_clean_pyinstaller_env_strips_internal_and_qt_vars(self):
        with tempfile.TemporaryDirectory() as tmp:
            install_dir = Path(tmp) / "AuroraDesktop"
            internal_dir = install_dir / "_internal"
            sub_dir = internal_dir / "PySide6" / "Qt6" / "bin"
            sub_dir.mkdir(parents=True)
            other_dir = install_dir / "tools"
            other_dir.mkdir(parents=True)

            fake_env = {
                "PATH": os.pathsep.join([str(internal_dir), str(sub_dir), str(other_dir)]),
                "QT_PLUGIN_PATH": str(internal_dir / "PySide6" / "plugins"),
                "QML2_IMPORT_PATH": str(internal_dir / "PySide6" / "qml"),
                "_MEIPASS2": str(internal_dir),
                "PYTHONPATH": str(internal_dir),
                "PYTHONHOME": str(internal_dir),
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
            }

            with mock.patch.object(sys, "_MEIPASS", str(internal_dir), create=True), \
                 mock.patch.dict(os.environ, fake_env, clear=True):
                cleaned = widgets._clean_pyinstaller_env()

            self.assertEqual(cleaned["PATH"], str(other_dir))
            for key in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "_MEIPASS2", "PYTHONPATH", "PYTHONHOME"):
                self.assertNotIn(key, cleaned)
            self.assertEqual(cleaned["SYSTEMROOT"], fake_env["SYSTEMROOT"])


if __name__ == "__main__":
    unittest.main()
