import math
from pathlib import Path
import random
import sys
import tempfile
import unittest

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from audio_visualizer import (
    AuroraAmbientOverlayWidget,
    compute_spectrum_bars,
    normalize_ambient_cfg,
)
from live_scene_renderer import SHADER_MAP, load_scene_metadata
from wallpaper_engine import (
    WallpaperItem,
    WallpaperThumbnailGenerator,
    normalize_wallpaper_cfg,
    pick_next_slideshow_item,
    scan_wallpapers_dir,
)


def _ensure_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    return app


class TestWallpaperAndVisualizer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_qapp()

    def test_normalize_wallpaper_cfg_defaults_and_clamping(self):
        cfg = normalize_wallpaper_cfg(None)
        self.assertTrue(cfg["enabled"])
        self.assertTrue(cfg["muted"])
        self.assertEqual(cfg["fit_mode"], "fill")
        self.assertEqual(cfg["slideshow"]["interval_min"], 15)

        dirty = normalize_wallpaper_cfg({
            "enabled": False,
            "monitors": {"\\\\.\\DISPLAY1": "sub\\clip.mp4", "": "bad.png"},
            "fit_mode": "invalid",
            "volume": 999,
            "slideshow": {"enabled": True, "interval_min": 0, "mode": "bad", "scope": "video"},
        })
        self.assertFalse(dirty["enabled"])
        self.assertEqual(dirty["monitors"], {"\\\\.\\DISPLAY1": "sub/clip.mp4"})
        self.assertEqual(dirty["fit_mode"], "fill")
        self.assertEqual(dirty["volume"], 100)
        self.assertTrue(dirty["slideshow"]["enabled"])
        self.assertEqual(dirty["slideshow"]["interval_min"], 1)
        self.assertEqual(dirty["slideshow"]["mode"], "sequential")
        self.assertEqual(dirty["slideshow"]["scope"], "video")

    def test_normalize_ambient_cfg_defaults_and_clamping(self):
        cfg = normalize_ambient_cfg({
            "day_lang": "jp",
            "color_mode": "lavender",
            "bar_count": 99,
            "sensitivity": 10.0,
            "scale": 0.1,
            "x": "320",
            "y": "-40",
        })
        self.assertEqual(cfg["day_lang"], "jp")
        self.assertEqual(cfg["color_mode"], "lavender")
        self.assertEqual(cfg["bar_count"], 48)
        self.assertEqual(cfg["sensitivity"], 3.0)
        self.assertEqual(cfg["scale"], 0.6)
        self.assertEqual(cfg["x"], 320)
        self.assertEqual(cfg["y"], -40)

    def test_scan_wallpapers_dir_and_slideshow_picker(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "lake.mp4").write_bytes(b"fake-mp4")
            (root / "fuji.webm").write_bytes(b"fake-webm")
            (root / "night.png").write_bytes(b"fake-png")
            (root / ".hidden.jpg").write_bytes(b"ignore-me")
            (root / "readme.txt").write_text("ignore", encoding="utf-8")
            sub = root / "Anime"
            sub.mkdir()
            (sub / "sky.jpg").write_bytes(b"fake-jpg")

            items = scan_wallpapers_dir(root)
            rels = [it.rel_path for it in items]
            # Videos sorted first, then static images; dotfiles and txt ignored
            self.assertEqual(rels, ["fuji.webm", "lake.mp4", "night.png", "Anime/sky.jpg"])

            # Sequential wrap-around
            nxt = pick_next_slideshow_item(items, "Anime/sky.jpg", mode="sequential", scope="all")
            self.assertIsNotNone(nxt)
            self.assertEqual(nxt.rel_path, "fuji.webm")

            # Scope filtering: video only
            nxt_vid = pick_next_slideshow_item(items, "fuji.webm", mode="sequential", scope="video")
            self.assertIsNotNone(nxt_vid)
            self.assertEqual(nxt_vid.rel_path, "lake.mp4")

            # Random never repeats current when >= 2 items exist
            rng = random.Random(42)
            for _ in range(20):
                pick = pick_next_slideshow_item(items, "lake.mp4", mode="random", scope="all", rng=rng)
                self.assertIsNotNone(pick)
                self.assertNotEqual(pick.rel_path, "lake.mp4")

    def test_static_thumbnail_generation_and_caching(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img_path = root / "sample.png"
            img = QImage(640, 360, QImage.Format_ARGB32)
            img.fill(QColor(48, 32, 110))
            self.assertTrue(img.save(str(img_path)))

            cache_dir = root / "thumbs"
            gen = WallpaperThumbnailGenerator(cache_dir=cache_dir)
            try:
                items = scan_wallpapers_dir(root)
                self.assertEqual(len(items), 1)
                pm = gen.get_thumbnail(items[0])
                self.assertFalse(pm.isNull())
                self.assertEqual(pm.width(), 320)
                self.assertEqual(pm.height(), 180)
                # Cached jpg should exist on disk
                cached_files = list(cache_dir.glob("*.jpg"))
                self.assertEqual(len(cached_files), 1)
            finally:
                gen.shutdown()

    def test_fft_spectrum_silence_and_frequency_discrimination(self):
        # Silence returns exact zeros
        silent = compute_spectrum_bars([0.0] * 512, sample_rate=48000, bar_count=32)
        self.assertEqual(silent, [0.0] * 32)

        # Pure 120 Hz bass sine wave should light up lower bands much stronger than upper bands
        sr = 48000
        bass = [0.6 * math.sin(2.0 * math.pi * 120.0 * i / sr) for i in range(512)]
        bars_bass = compute_spectrum_bars(bass, sample_rate=sr, bar_count=32, sensitivity=1.2)
        self.assertEqual(len(bars_bass), 32)
        self.assertTrue(all(0.0 <= v <= 1.0 for v in bars_bass))
        low_avg = sum(bars_bass[:8]) / 8.0
        high_avg = sum(bars_bass[20:]) / 12.0
        self.assertGreater(low_avg, high_avg * 2.0)

        # Pure 4000 Hz treble sine wave should light up upper bands stronger than sub-bass
        treble = [0.5 * math.sin(2.0 * math.pi * 4000.0 * i / sr) for i in range(512)]
        bars_treble = compute_spectrum_bars(treble, sample_rate=sr, bar_count=32, sensitivity=1.2)
        treble_peak_idx = max(range(32), key=lambda i: bars_treble[i])
        self.assertGreater(treble_peak_idx, 18)

    def test_ambient_overlay_headless_rendering_and_modes(self):
        widget = AuroraAmbientOverlayWidget(
            ambient_cfg={"enabled": True, "show_visualizer": True, "show_clock": True, "day_lang": "en"},
            theme_provider=lambda: ((45, 212, 191), (96, 165, 250), (168, 85, 247)),
            start_audio=False,
        )
        try:
            # Feed simulated audio bars and verify rendering in all color modes & languages
            widget._display_bars = [0.15 + 0.7 * ((i % 7) / 6.0) for i in range(32)]
            for cmode in ("white", "aurora", "lavender"):
                for lang in ("en", "cn", "jp"):
                    widget.cfg["color_mode"] = cmode
                    widget.cfg["day_lang"] = lang
                    pm = widget.grab()
                    self.assertFalse(pm.isNull())
                    self.assertGreater(pm.width(), 200)
                    self.assertGreater(pm.height(), 120)
                    # Verify non-transparent pixels were actually painted
                    img = pm.toImage()
                    non_empty = False
                    for y in range(0, img.height(), 6):
                        for x in range(0, img.width(), 8):
                            if img.pixelColor(x, y).alpha() > 20:
                                non_empty = True
                                break
                        if non_empty:
                            break
                    self.assertTrue(non_empty, f"Blank render for {cmode}/{lang}")

            # Verify height shrinks cleanly when hiding visualizer or clock
            h_both = widget.height()
            widget.apply_config_changes(show_visualizer=False, show_clock=True)
            self.assertLess(widget.height(), h_both)
            widget.apply_config_changes(show_visualizer=True, show_clock=False)
            self.assertLess(widget.height(), h_both)
        finally:
            widget.shutdown()
            widget.close()

    def test_aurorascene_discovery_and_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sc = root / "Aurora_Lake.aurorascene"
            sc.mkdir()
            (sc / "scene.json").write_text('{"name": "Aurora Lake", "shader": "aurora_lake", "fps": 30}', encoding="utf-8")
            (sc / "bg.png").write_bytes(b"fake")
            bad = root / "Bad.aurorascene"
            bad.mkdir()
            (bad / "scene.json").write_text('{"name": "Bad", "shader": "unknown"}', encoding="utf-8")

            meta = load_scene_metadata(sc)
            self.assertIsNotNone(meta)
            self.assertEqual(meta["shader"], "aurora_lake")
            self.assertIsNone(load_scene_metadata(bad))

            items = scan_wallpapers_dir(root)
            self.assertEqual(len(items), 1)
            self.assertTrue(items[0].is_scene)
            self.assertTrue(items[0].is_live)
            self.assertEqual(items[0].rel_path, "Aurora_Lake.aurorascene")
            self.assertIn("aurora_lake", SHADER_MAP)
            self.assertIn("mount_fuji", SHADER_MAP)


if __name__ == "__main__":
    unittest.main()
