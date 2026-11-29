<div align="center">

<img src="assets/aurora.png" width="96" alt="Aurora Desktop Logo"/>

# Aurora Desktop

**A Windows 11 desktop aesthetics suite: frosted-glass organizer · Dynamic Island media capsule · liquid-glass weather · taskbar mouse battery · dual-engine search · artistic clock · transparent taskbar**

[![Platform](https://img.shields.io/badge/Platform-Windows%2011-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Release](https://img.shields.io/github/v/release/ciinob/AuroraDesktop?color=2dd4bf&label=Release)](https://github.com/ciinob/AuroraDesktop/releases)
[![Built with](https://img.shields.io/badge/Built%20with-PySide6%20%2B%20C%2B%2B-a855f7)](https://github.com/ciinob/AuroraDesktop)

**[中文文档](README.md)** | English | **[Changelog](CHANGELOG.md)**

Single-file, portable, auto-starts with Windows, ultra-low background RAM. Double-click `AuroraDesktop.exe` and your desktop is instantly reborn.

</div>

---

## ✨ What is it

Aurora Desktop is a desktop enhancement suite crafted for dark wallpapers: it sweeps your cluttered desktop icons into **frosted-glass capsule cards**, launches any app or disk file in milliseconds with **Spotlight + native NTFS MFT search**, anchors a **Dynamic Island media capsule**, **Apple liquid-glass weather card**, **haute-couture artistic clock**, and **taskbar wireless mouse battery badge**, and gives you a **truly transparent taskbar** that lets the wallpaper shine through.

No bloated framework, no heavyweight background service — one exe running quietly at **~12 MB working set / ~76 MB private memory** when idle.

## 📸 Screenshots

![Aurora Desktop overview: frosted capsules, SMTC media capsule, artistic clock & transparent taskbar](docs/images/hero-desktop.jpg)

![Frosted capsule cards: AI bar & auto-grouped organizer](docs/images/capsule-cards.png)

![Full view: AI / Dev / Play / Tools capsules on the wallpaper](docs/images/capsule-full.jpg)

## 🚀 Six Core Powers

### 🔍 Dual-Engine Instant Search (App Spotlight + Native NTFS File Search)
From anywhere, **double-tap `Ctrl`** (or press `Alt + S`) for App Spotlight, or press **`Alt + F`** for Full-Disk File Search (toggle between the two right from the header pill):

![Aurora Spotlight: pinyin-initial & fuzzy matching](docs/images/spotlight-search.png)

- **Aurora Spotlight (`Alt + S` / Double `Ctrl`)**:
  - **Pinyin-initial fuzzy matching**: type `wx` for WeChat, `wyy` for NetEase Cloud Music, `vsc` for VS Code
  - **Full coverage**: apps / PDFs / images / folders inside your capsules, plus everything in the Start Menu (indexed lazily on first summon)
  - **Instant calculator & system commands**: `128 * 4.5`, `sqrt(2)`, `sin(pi/4)` to copy; type `lock` to lock the screen, `ip` to copy your IPv4, or hit Enter on any query to search the web
- **Native NTFS MFT File Search (`Alt + F`)**:
  - Built-in Win32 `FSCTL_ENUM_USN_DATA` indexer searches all fixed NTFS drives with zero external `everything.exe` process — supports multi-term AND, wildcards (`*.pdf`), and path filters
  - **On-demand & zero-idle footprint**: builds only when opened and automatically evicts the MFT index after 60s of idle time

| Key | App Spotlight (`Alt + S`) | Full-Disk File Search (`Alt + F`) |
| --- | --- | --- |
| `↑` / `↓` | Select result | Select result |
| `Enter` | Open | Open |
| `Ctrl + Enter` | Run as administrator | Copy full path |
| `Alt + Enter` | Open file location | Open file location |
| `Esc` | Close | Close |

### 🧊 Frosted Capsule Organizer, Smart Guides & Layout Presets
- Desktop icons are auto-grouped into frosted-glass cards (**AI / Dev / Play / Tools / Documents**) with auto roll-up and multi-monitor safe bounds clamping
- **🧲 Smart Guides & Magnetic Snap Preview**: dragging any capsule, card, media bar, or clock reveals live edge/center guides, Figma-style equal-spacing callouts, and a glowing snap-target preview (hold `Alt` to temporarily bypass snapping)
- **📐 Multi-Layout Presets**: switch between built-in **Left Golden / Dual Wings / Zen Minimal** layouts or save/restore unlimited custom desktop layouts
- **📂 Live Folder Portals**: map `Downloads`, screenshots, or active project folders straight onto your desktop — newest files surface automatically and can be dragged right into chat or browser uploads
- **✨ One-click Native Desktop Icon Hiding & Dynamic Recycle Bin**: hide cluttered Windows desktop icons non-destructively (auto-restored on exit), with built-in This PC & live empty/full Recycle Bin tiles
- **Live Drop Indicators & Custom Icons**: drag-to-reorder renders a glowing aurora insertion bar; override any item with PNG / ICO / EXE icons refracting adaptive brand-color halos
- 4 aurora color temperatures × 3 glass opacity levels in the Control Center

### 🎵 Dynamic Island Media Capsule (Windows SMTC)
- Automatically detects active playback from **NetEase Cloud Music / Apple Music / Spotify / QQ Music / Edge / Chrome / Firefox / Bilibili**, prioritizing dedicated music players
- **Album-Cover Adaptive Backlight**: samples dominant artwork hues for a dynamic aurora backlight and accent rim, paired with crisp high-contrast typography and a 2px progress hairline
- **Dynamic Island Expansion**: click the capsule to morph into a full player with a **seekable timeline & timestamps** (or an ambient aurora waveform when timeline data is unavailable), track metadata, and a pure-ctypes Core Audio **system volume slider & mute toggle**
- **Hover Controls & Source Switching**: reveals Prev / Play-Pause / Next controls on hover; scroll the mouse wheel or right-click to switch between multiple active media sessions

### 🌤 Liquid-Glass Weather Widget & 🖱️ Taskbar Mouse Battery
- **Apple Liquid-Glass Weather Card**: dual-source China Meteorological Administration + Open-Meteo forecast with live temperature, daily high/low, sunset marker, 6-hour strip, city picker, and offline cache
- **Windows 11 Taskbar Mouse Battery Badge**: docks cleanly next to the system tray, reading live battery & charging state from **Logitech G HUB** and **Windows Bluetooth PnP**, adapting to light/dark taskbar themes and auto-hiding in fullscreen apps

### 🕒 Haute-Couture Desktop Clock
8 hand-tuned typographic styles. Colons and hairlines follow the active aurora theme; ticking is aligned to second/minute boundaries (one repaint per minute when seconds are hidden — zero idle cost):

| Style | Typeface |
| --- | --- |
| ✨ Nordic Modern | Outfit ExtraLight |
| 🌈 Aurora Gradient | Outfit Light (theme gradient fill) |
| 🌌 Aurora Calligraphy | Playfair Display Italic × Great Vibes |
| 🏛️ Editorial Serif | Cormorant Garamond |
| 🕰️ Roman Inscription | Cormorant Italic · Roman numerals |
| 🖌️ Eastern Ink | STXingkai · sexagenary year, solar terms & vermilion seal |
| 🍎 macOS Sonoma | Outfit Light |
| ✍️ Script Layered | Ruthligos |

All 8 styles on a dark wallpaper:

![Clock styles on dark wallpaper](docs/images/clock-styles-dark.png)

Still perfectly legible on bright wallpapers (multi-layer soft halo):

![Clock styles on light wallpaper](docs/images/clock-styles-light.png)

### 🪟 Dynamic Transparent Taskbar Engine · 🎛️ Redesigned Control Center & Ultra-Low RAM
A custom C++ native engine (`AuroraTaskbarTAP.dll`, combining XAML `BackgroundFill` with Win32 `ACCENT_ENABLE_TRANSPARENTGRADIENT`) makes the taskbar genuinely disappear on the desktop, while **automatically switching to dark frosted acrylic whenever a window is maximized** for crisp legibility against bright apps. Built-in display-topology cooldown prevents DWM gray-screen hangs on monitor disconnect and rescues stranded widgets back onto the active screen.

The redesigned **6-tab Aurora Control Center** (General & Performance / Widgets / Groups / Custom Icons / Hotkeys / Appearance & Taskbar) features **2×2 visual Aurora gradient swatch cards**, **segmented pill controls**, and a **live RAM monitor with one-click cleanup**. Closing the Control Center destroys its UI tree and trims the Windows working set (`SetProcessWorkingSetSize` / `EmptyWorkingSet`), keeping idle background memory minimal:

![Aurora Control Center: visual theme swatches and segmented controls](docs/images/settings-center.png)

## 📦 Install

1. Grab `AuroraDesktop.exe` from [**Releases**](https://github.com/ciinob/AuroraDesktop/releases)
2. Double-click `AuroraDesktop.exe` to open the **Aurora Control Center** (while mounting your desktop capsules, media/weather widgets, clock & transparent taskbar):
   - **General & Performance**: desktop takeover, silent auto-start, layout presets, **live RAM monitor & one-click memory cleanup**
   - **Desktop Widgets**: toggle media capsule, weather widget (with city picker), quick memo, taskbar mouse battery & 8 clock styles
   - **Capsule Groups**: create, rename, switch card/bar/Folder Portal layout, reorder, and delete groups
   - **Custom Icons**: lazy-loaded customizer with PNG / ICO / EXE icons + live adaptive halo preview
   - **Global Hotkeys**: interactive shortcut recorder with conflict detection
   - **Appearance & Taskbar**: 2×2 visual aurora theme cards, segmented glass opacity & taskbar transparency modes
3. Closing the Control Center releases its UI memory and leaves the desktop widgets running quietly in the background; **re-opening the exe, left-clicking the tray icon, clicking the ⚙️ gear button on the top AI bar, or pressing `Alt + ,`** brings the Control Center right back. Right-clicking the tray icon provides grouped **Desktop Widgets**, **Appearance & Taskbar**, and **🧹 Free Background Memory** actions.

> Requirement: Windows 11 (verified on 24H2)
>
> Portable builds keep `config.json`, `Groups/` and `memo.txt` next to the exe; if installed in a read-only directory (e.g. Program Files), data moves to `%APPDATA%\AuroraDesktop`. Use the tray menu "🔄 Check for updates" to see new releases.

## 🛠️ Run from Source

```bash
pip install -r requirements.txt          # PySide6 / pywin32 / pyinstaller / Pillow / winrt-*
python src/main.py                       # or scripts\dev_run.bat for debugging
python -m unittest discover -s tests -v  # run all 31 unit & headless Qt tests
scripts\rebuild_exe.bat                  # PyInstaller build + hot-swap exe
```

## 🧱 Tech Stack

- **UI**: Python 3.13 + PySide6 (custom frosted glass, QPainterPath text halos, high-refresh animations, visual theme swatches & segmented controls)
- **Native layer**: C++ XAML taskbar engine + Win32 API (`FSCTL_ENUM_USN_DATA` MFT indexing, Core Audio volume control, desktop pinning, click-through, global hotkeys, working-set trimming); rebuild the DLL from source via `src/native/CMakeLists.txt`
- **Typography**: Outfit / Cormorant Garamond / Playfair Display / Great Vibes / Ruthligos / STXingkai — all bundled
- **CI**: GitHub Actions builds the DLL & single-file exe and publishes a Release with `CHANGELOG.md` notes and a SHA256 checksum on every version tag

## 📄 License

Application source is [MIT](LICENSE); bundled fonts keep their own licenses — see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

<div align="center">
If it makes your desktop a little prettier, a ⭐ Star means a lot
</div>
