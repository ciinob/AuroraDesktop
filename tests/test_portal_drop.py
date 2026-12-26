# -*- coding: utf-8 -*-
"""Unit & headless Qt tests for Folder Portal drag-and-drop file/folder/link/image support."""
import ctypes
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import widgets
from icon_extractor import ShortcutIconLoader
from widgets import (
    AuroraIconTile,
    CollapsibleAuroraCard,
    FO_DELETE,
    FOF_ALLOWUNDO,
    FOF_NOCONFIRMATION,
    FOF_NOERRORUI,
    FOF_SILENT,
    SHFILEOPSTRUCTW,
    _is_self_or_ancestor,
    _unique_dest_path,
    create_system_shell_shortcut,
    move_to_recycle_bin,
    resolve_portal_drop_action,
    save_dropped_image_into_portal,
    save_web_url_shortcut,
    transfer_items_into_portal_folder,
)


class TestPortalDropHelpers(unittest.TestCase):
    def test_unique_dest_path_avoids_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)
            self.assertEqual(_unique_dest_path(dest, "note.txt"), dest / "note.txt")

            (dest / "note.txt").write_text("v1", encoding="utf-8")
            self.assertEqual(_unique_dest_path(dest, "note.txt"), dest / "note (2).txt")

            (dest / "note (2).txt").write_text("v2", encoding="utf-8")
            self.assertEqual(_unique_dest_path(dest, "note.txt"), dest / "note (3).txt")

            (dest / "myfolder").mkdir()
            self.assertEqual(_unique_dest_path(dest, "myfolder"), dest / "myfolder (2)")

    def test_resolve_portal_drop_action_semantics(self):
        dest = Path(r"D:\桌面文件")
        same_drive = [Path(r"D:\Downloads\report.pdf")]
        cross_drive = [Path(r"C:\Users\Administrator\Desktop\doc.docx")]

        self.assertEqual(resolve_portal_drop_action(same_drive, dest, Qt.NoModifier), Qt.MoveAction)
        self.assertEqual(resolve_portal_drop_action(same_drive, dest, Qt.ControlModifier), Qt.CopyAction)
        self.assertEqual(resolve_portal_drop_action(cross_drive, dest, Qt.NoModifier), Qt.CopyAction)
        self.assertEqual(resolve_portal_drop_action(cross_drive, dest, Qt.ShiftModifier), Qt.MoveAction)
        self.assertEqual(
            resolve_portal_drop_action(same_drive, dest, Qt.NoModifier, is_internal_aurora=True),
            Qt.CopyAction,
        )

    def test_transfer_files_folders_and_ancestor_guards(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            portal_dir = root / "portal"
            src_dir.mkdir()
            portal_dir.mkdir()

            # File copy + collision auto-rename
            f1 = src_dir / "hello.txt"
            f1.write_text("new", encoding="utf-8")
            (portal_dir / "hello.txt").write_text("existing", encoding="utf-8")

            ok, skipped, errs = transfer_items_into_portal_folder([f1], portal_dir, move=False)
            self.assertEqual((ok, skipped, errs), (1, 0, []))
            self.assertTrue(f1.exists())
            self.assertEqual((portal_dir / "hello.txt").read_text(encoding="utf-8"), "existing")
            self.assertEqual((portal_dir / "hello (2).txt").read_text(encoding="utf-8"), "new")

            # Directory move
            sub = src_dir / "bundle"
            sub.mkdir()
            (sub / "data.txt").write_text("payload", encoding="utf-8")
            ok, skipped, errs = transfer_items_into_portal_folder([sub], portal_dir, move=True)
            self.assertEqual((ok, skipped, errs), (1, 0, []))
            self.assertFalse(sub.exists())
            self.assertEqual((portal_dir / "bundle" / "data.txt").read_text(encoding="utf-8"), "payload")

            # Self / ancestor / already-in-portal guards
            already_inside = portal_dir / "hello.txt"
            nested_portal = portal_dir / "nested"
            nested_portal.mkdir()
            self.assertTrue(_is_self_or_ancestor(already_inside, portal_dir))
            self.assertTrue(_is_self_or_ancestor(portal_dir, portal_dir))
            self.assertTrue(_is_self_or_ancestor(portal_dir, nested_portal))

            ok, skipped, errs = transfer_items_into_portal_folder([already_inside, portal_dir], nested_portal)
            self.assertEqual((ok, skipped, errs), (1, 1, []))

    def test_transfer_skips_direct_child_and_self(self):
        with tempfile.TemporaryDirectory() as td:
            portal = Path(td) / "portal"
            nested = portal / "sub"
            nested.mkdir(parents=True)
            child = portal / "inside.txt"
            child.write_text("ok", encoding="utf-8")

            ok, skipped, errs = transfer_items_into_portal_folder([child, portal], portal, move=True)
            self.assertEqual((ok, skipped, errs), (0, 2, []))
            ok2, skipped2, errs2 = transfer_items_into_portal_folder([portal], nested, move=True)
            self.assertEqual((ok2, skipped2, errs2), (0, 1, []))

    def test_save_web_url_shortcut_and_image(self):
        with tempfile.TemporaryDirectory() as td:
            portal = Path(td)
            out_url = save_web_url_shortcut(
                "https://github.com/ciinob/AuroraDesktop",
                portal,
                title_hint="Aurora: <Desktop?>",
            )
            self.assertIsNotNone(out_url)
            self.assertEqual(out_url.name, "Aurora_ _Desktop_.url")
            self.assertIn("URL=https://github.com/ciinob/AuroraDesktop", out_url.read_text(encoding="utf-8"))

            self.assertIsNone(save_web_url_shortcut("ftp://example.com/a", portal))

            img = QImage(16, 16, QImage.Format_ARGB32)
            img.fill(QColor("#2dd4bf"))
            out_img = save_dropped_image_into_portal(img, portal)
            self.assertIsNotNone(out_img)
            self.assertTrue(out_img.exists())
            self.assertEqual(out_img.suffix.lower(), ".png")


class TestPortalCardDropQt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_portal_card_accepts_drops_and_paints_overlay(self):
        with tempfile.TemporaryDirectory() as td:
            portal = Path(td)
            (portal / "demo.txt").write_text("hi", encoding="utf-8")
            loader = ShortcutIconLoader({})
            card = CollapsibleAuroraCard(
                group_key="CAP_PORTAL_TEST",
                title="TEST PORTAL",
                folder_path=portal,
                icon_loader=loader,
                header_font_family="Inter",
                all_groups={},
                pinned=True,
                is_portal=True,
            )
            try:
                self.assertTrue(card.acceptDrops())
                card._portal_drop_active = True
                card._portal_drop_label = "📦 松开移入目录 (按住 Ctrl 复制)"
                pm = card.grab()
                self.assertFalse(pm.isNull())

                card._on_portal_drop_done(2, 0, "复制", [])
                self.assertEqual(card._portal_status_text, "✓ 已复制 2 项")

                card.show_portal_status("🗑️ 已移至回收站", duration_ms=1500)
                self.assertEqual(card._portal_status_text, "🗑️ 已移至回收站")
                self.assertTrue(card._portal_status_timer.isActive())
            finally:
                card.close()
                card.deleteLater()

    def test_shfileopstruct_layout_and_move_to_recycle_bin(self):
        self.assertEqual(ctypes.sizeof(SHFILEOPSTRUCTW), 56)
        self.assertEqual(SHFILEOPSTRUCTW.hwnd.offset, 0)
        self.assertEqual(SHFILEOPSTRUCTW.wFunc.offset, 8)
        self.assertEqual(SHFILEOPSTRUCTW.pFrom.offset, 16)
        self.assertEqual(SHFILEOPSTRUCTW.pTo.offset, 24)
        self.assertEqual(SHFILEOPSTRUCTW.fFlags.offset, 32)
        self.assertEqual(SHFILEOPSTRUCTW.fAnyOperationsAborted.offset, 36)
        self.assertEqual(SHFILEOPSTRUCTW.hNameMappings.offset, 40)
        self.assertEqual(SHFILEOPSTRUCTW.lpszProgressTitle.offset, 48)

        with tempfile.TemporaryDirectory() as td:
            victim = Path(td) / "trash_me.txt"
            victim.write_text("bye", encoding="utf-8")

            captured = {}

            def fake_sh_file_op(op_ptr):
                op = ctypes.cast(op_ptr, ctypes.POINTER(SHFILEOPSTRUCTW)).contents
                captured["wFunc"] = op.wFunc
                captured["fFlags"] = op.fFlags
                captured["pFrom"] = op.pFrom
                victim.unlink()
                return 0

            with mock.patch.object(widgets.shell32, "SHFileOperationW", side_effect=fake_sh_file_op):
                ok, err = move_to_recycle_bin(victim)
                self.assertTrue(ok)
                self.assertEqual(err, "")
                self.assertEqual(captured["wFunc"], FO_DELETE)
                self.assertEqual(
                    captured["fFlags"],
                    FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI,
                )
                self.assertEqual(captured["pFrom"], str(victim.resolve()))

            # Non-existent file
            ok_missing, err_missing = move_to_recycle_bin(victim)
            self.assertFalse(ok_missing)
            self.assertIn("不存在", err_missing)

            # Non-zero error code
            locked = Path(td) / "locked.txt"
            locked.write_text("busy", encoding="utf-8")
            with mock.patch.object(widgets.shell32, "SHFileOperationW", return_value=32):
                ok_fail, err_fail = move_to_recycle_bin(locked)
                self.assertFalse(ok_fail)
                self.assertIn("32", err_fail)

    def test_recycle_bin_tile_accepts_drops_and_paints_hover(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rb_lnk = create_system_shell_shortcut("recycle_bin", root)
            self.assertIsNotNone(rb_lnk)
            normal_file = root / "doc.txt"
            normal_file.write_text("doc", encoding="utf-8")
            loader = ShortcutIconLoader({})

            rb_tile = AuroraIconTile(rb_lnk, loader, is_portal_item=False)
            portal_tile = AuroraIconTile(normal_file, loader, is_portal_item=True)
            try:
                self.assertTrue(rb_tile._is_recycle_bin)
                self.assertTrue(rb_tile.acceptDrops())
                self.assertFalse(portal_tile.acceptDrops())

                rb_tile._recycle_drop_hover = True
                pm = rb_tile.grab()
                self.assertFalse(pm.isNull())
            finally:
                rb_tile.close()
                portal_tile.close()


if __name__ == "__main__":
    unittest.main()
