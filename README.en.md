<div align="center">

<img src="assets/aurora.png" width="96" alt="Aurora Desktop Logo"/>

# Aurora Desktop

**A Windows 11 desktop aesthetics & hardware control suite: frosted-glass organizer · local live wallpapers & GPU shaders · ambient audio visualizer · native volume mixer · Logitech / Sony / ASUS TX hardware hubs · Dynamic Island media · dual-engine search · artistic clock · multi-monitor transparent taskbar**

[![Platform](https://img.shields.io/badge/Platform-Windows%2011-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Release](https://img.shields.io/github/v/release/ciinob/AuroraDesktop?color=2dd4bf&label=Release)](https://github.com/ciinob/AuroraDesktop/releases)
[![Built with](https://img.shields.io/badge/Built%20with-PySide6%20%2B%20C%2B%2B-a855f7)](https://github.com/ciinob/AuroraDesktop)

**[中文文档](README.md)** | English | **[Changelog](CHANGELOG.md)**

Portable, zero-installer, auto-starts with Windows, ultra-low background RAM. Unzip and launch `AuroraDesktop.exe` to transform both your desktop aesthetics and peripheral workflow.

</div>

---

## ✨ What is it

Aurora Desktop is an all-in-one desktop enhancement suite crafted for dark wallpapers and power Windows 11 setups:

- **Desktop Aesthetics & Productivity**: Sweep cluttered desktop icons into **frosted-glass capsule cards** and **live Folder Portals**; launch any app or disk file in milliseconds via **App Spotlight + native NTFS MFT search**; anchor a **Dynamic Island media capsule**, **Apple liquid-glass weather card**, **8 haute-couture clocks**, and a **multi-monitor transparent taskbar**.
- **Live Wallpapers & Audio**: Includes a **multi-monitor local wallpaper engine** (static images, hardware-accelerated video loops, and seamless **GPU GLSL 330 live shader scenes**), a **WASAPI ambient audio spectrum HUD**, and a **native EarTrumpet-grade per-app volume mixer**.
- **Driverless Peripheral & Hardware Hubs**: Pure Win32 `ctypes` hardware control for **Logitech HID++ 2.0 mice**, **Sony INZONE headsets**, and **ASUS TX / TUF gaming laptops** — complete with taskbar status badges and Acrylic quick flyouts, without bloated vendor suites.

No Electron bloat, no background memory leaks — running quietly at **~12 MB working set / ~76 MB private memory** when idle.

## 📸 Screenshots

![Aurora Desktop overview: frosted capsules, SMTC media capsule, artistic clock & transparent taskbar](docs/images/hero-desktop.jpg)

![Frosted capsule cards: AI bar & auto-grouped organizer](docs/images/capsule-cards.png)

![Full view: AI / Dev / Play / Tools capsules on the wallpaper](docs/images/capsule-full.jpg)

## 🚀 Core Powers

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
- **📂 Live Folder Portals**: map `Downloads`, screenshots, or active project folders straight onto your desktop — supports **two-way drag-and-drop** (drag files out into chat/browsers, or drop files, folders, web URLs, and images straight into a portal)
- **✨ One-click Native Desktop Icon Hiding & Dynamic Recycle Bin**: hide cluttered Windows desktop icons non-destructively (auto-restored on exit), with built-in This PC & live empty/full Recycle Bin tiles (drag-to-delete supported)
- **Live Drop Indicators & Custom Icons**: drag-to-reorder renders a glowing aurora insertion bar; override any item with PNG / ICO / EXE icons refracting adaptive brand-color halos
- 4 aurora color temperatures × 3 glass opacity levels in the Control Center

### 🌌 Multi-Monitor Local Live Wallpapers & Ambient Audio Visualizer
- **Local Wallpaper Engine (`Wallpapers/`)**: zero network calls, live directory watcher, supporting **static images** (JPG / PNG / WebP / BMP), **hardware-accelerated looping videos** (MP4 / WebM / MOV / MKV, etc.), and **native GPU GLSL 330 live shader scenes (`*.aurorascene`)** with zero loop seams and minimal RAM overhead
- **Multi-Monitor & Power Discipline**: compatible with Windows 11 26H2 / 24H2 ("Raised Desktop") and classic WorkerW layers; per-monitor wallpaper assignment with mixed-DPI physical coordinate accuracy, sequential/random slideshows, **per-monitor auto-pause (0% GPU) when occluded by fullscreen/maximized windows**, and audio volume/auto-mute controls
- **Ambient Audio Spectrum HUD**: pure-`ctypes` WASAPI Loopback capture + pure-Python Radix-2 FFT (`N=512`), uniting **live spectrum bars + wide-tracked EN/ZH/JA weekday banner + crisp date/time**; automatically sleeps on silence with zero repaints and survives `Win + D`

### 🔊 Native Multi-App Volume Mixer (EarTrumpet-Grade)
- Pure-`ctypes` Windows Core Audio (WASAPI / MMDeviceAPI / PolicyConfig / WinRT AudioPolicyConfig) with zero third-party dependencies, running all COM calls on a dedicated STA thread so the UI never stalls
- Native taskbar speaker icon + Acrylic flyout: **one-click default output switching**, **live VU peak sliders**, **per-app volume & mute**, and **Move App audio routing** to any playback endpoint

### 🎮 Integrated Driverless Peripheral & Hardware Hubs
All built on pure Win32 `ctypes` protocols with taskbar badges, Acrylic quick flyouts, and full Control Center panels:
- **🖱️ Logitech HID++ 2.0 Mouse Hub**: direct communication with LIGHTSPEED / Bolt / Unifying receivers and USB/Bluetooth Logitech mice (works standalone or alongside G HUB), featuring live battery readout, multi-stage DPI slider (including HERO 2), 125–8000 Hz report rate control, and wake-restore guard
- **🎧 Sony INZONE H9 II Headset Hub**: USB HID control channel + exact 48 kHz RBJ peaking biquad APO YAML bridge + Core Audio mic controller — Sound Profiles, 10-band EQ (Standard/Immersive axis), DRC, Spatial Sound, ANC / Ambient (1–20) / Voice Focus, hardware volume, Game/Chat balance, sidetone, and live mic peak test
- **⚡ ASUS TX / TUF Gaming Hardware Hub**: direct ASUS ATKACPI + NVIDIA NVML/NVAPI64 + Windows PDH telemetry — 2×2 live telemetry matrix & sparklines, 5 performance modes, battery health limit, **persistent CPU Boost with cross-mode lock**, frameless 8-node EC fan curve & GPU TGP/Boost/Temp manual editor

### 🎵 Dynamic Island Media Capsule (Windows SMTC) & 🌤 Liquid-Glass Weather
- **Dynamic Island Media Capsule**: automatically detects active playback from **NetEase Cloud Music / Apple Music / Spotify / QQ Music / Edge / Chrome / Firefox / Bilibili**, samples dominant album art hues for adaptive aurora backlighting, and expands on click with a **seekable timeline**, system volume slider, hover controls, and scroll-to-switch sources
- **Apple Liquid-Glass Weather Card**: dual-source China Meteorological Administration + Open-Meteo forecast with live temperature, daily high/low, sunset marker, 6-hour strip, city picker, and offline cache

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

### 🪟 Multi-Monitor Transparent Taskbar Engine · 🎛️ 10-Tab Control Center & Ultra-Low RAM
A custom C++ native engine (`AuroraTaskbarTAP.dll` v2, combining XAML `BackgroundFill` visual-tree tracking, shared-memory per-monitor config, and Win32 DWM) makes the taskbar genuinely disappear on the desktop, while **automatically switching to dark frosted acrylic per monitor whenever a window is maximized**. Built-in display-topology cooldown prevents DWM gray-screen hangs on monitor disconnect and rescues stranded widgets back onto active screens.

The expanded **10-tab Aurora Control Center** (General & Performance / Widgets / Wallpapers / Logitech Mouse / Sony Headset / ASUS TX / Groups / Custom Icons / Hotkeys / Appearance & Taskbar) features **2×2 visual Aurora gradient swatch cards**, **segmented pill controls**, and a **live RAM monitor with one-click cleanup**. Closing the Control Center destroys its UI tree and trims the Windows working set, keeping idle background memory minimal:

![Aurora Control Center: visual theme swatches and segmented controls](docs/images/settings-center.png)

## 📦 Install

1. Grab `AuroraDesktop-win64-portable.zip` from [**Releases**](https://github.com/ciinob/AuroraDesktop/releases) and extract it to any writable folder (e.g. `D:\AuroraDesktop`)
2. Double-click `AuroraDesktop.exe` to open the **Aurora Control Center** (while mounting your desktop capsules, live wallpapers, volume mixer, media/weather/hardware widgets, clock & transparent taskbar):
   - **General & Performance**: desktop takeover, silent auto-start, layout presets, **live RAM monitor & one-click memory cleanup**
   - **Desktop Widgets**: toggle media capsule, weather widget, quick memo, volume mixer, peripheral taskbar badges & 8 clock styles
   - **Wallpapers**: manage static/video/GLSL live wallpapers, per-monitor assignment, slideshows & ambient audio visualizer
   - **Mouse / Headset / ASUS TX**: driverless control for DPI/polling rate, 10-band EQ/ANC/Spatial Sound, fan curves & CPU Boost
   - **Groups & Custom Icons**: manage capsule groups, Folder Portals, and PNG / ICO / EXE custom icons
   - **Hotkeys & Appearance**: interactive shortcut recorder with conflict detection, 2×2 visual theme cards & multi-monitor taskbar modes
3. Closing the Control Center releases its UI memory and leaves the desktop widgets running quietly in the background; **re-opening the exe, left-clicking the tray icon, clicking the ⚙️ gear button on the top AI bar, or pressing `Alt + ,`** brings the Control Center right back. Right-clicking the tray icon provides grouped **Desktop Widgets**, **Appearance & Taskbar**, and **🧹 Free Background Memory** actions.

> Requirement: Windows 11 (verified on 24H2 / 26H2)
>
> Portable builds keep `config.json`, `Groups/`, `Wallpapers/`, and `memo.txt` next to the exe; if placed in a read-only directory (e.g. Program Files), data moves to `%APPDATA%\AuroraDesktop`. Use the tray menu "🔄 Check for updates" to see new releases.

## 🛠️ Run from Source

```bash
pip install -r requirements.txt          # PySide6 / pywin32 / pyinstaller / Pillow / winrt-*
python src/main.py                       # or scripts\dev_run.bat for debugging
python -m unittest discover -s tests -v  # run all 95 unit & headless Qt tests
scripts\rebuild_exe.bat                  # PyInstaller (onedir) build + hot-swap
```

## 🧱 Tech Stack

- **UI & Graphics**: Python 3.13 + PySide6 (custom frosted glass, `QOpenGLWidget` + GLSL 330 live shader scenes, `QtMultimedia` hardware video, `QPainterPath` text halos, high-refresh animations)
- **Native System & Hardware Layer**: C++ XAML taskbar engine (`src/native/CMakeLists.txt`) + pure-`ctypes` Win32 APIs (`FSCTL_ENUM_USN_DATA` MFT indexing, Core Audio / WASAPI Loopback / PolicyConfig, Logitech HID++ 2.0, Sony INZONE USB HID & APO, ASUS ATKACPI / NVML / PDH, working-set trimming)
- **Typography**: Outfit / Cormorant Garamond / Playfair Display / Great Vibes / Ruthligos / STXingkai — all bundled
- **CI**: GitHub Actions builds the C++ DLL & `onedir` portable zip and publishes a Release with `CHANGELOG.md` notes and a SHA256 checksum on every version tag

## 📄 License

Application source is [MIT](LICENSE); bundled fonts keep their own licenses — see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

<div align="center">
If it makes your desktop a little prettier, a ⭐ Star means a lot
</div>
