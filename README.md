<div align="center">

<img src="assets/aurora.png" width="96" alt="Aurora Desktop Logo"/>

# Aurora Desktop · 极光桌面

**Windows 11 桌面美学与外设控制套件：毛玻璃收纳 · 本地动态壁纸与 GPU 场景 · 氛围频谱 HUD · 原生音量混音器 · 罗技/索尼/天选硬件中心 · 灵动岛媒体 · 双引擎秒搜 · 艺术时钟 · 多屏透明任务栏**

[![Platform](https://img.shields.io/badge/Platform-Windows%2011-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Release](https://img.shields.io/github/v/release/ciinob/AuroraDesktop?color=2dd4bf&label=Release)](https://github.com/ciinob/AuroraDesktop/releases)
[![Built with](https://img.shields.io/badge/Built%20with-PySide6%20%2B%20C%2B%2B-a855f7)](https://github.com/ciinob/AuroraDesktop)

中文 | **[English](README.en.md)** | **[更新日志](CHANGELOG.md)**

绿色便携、免安装、开机自启、极致低内存占用。解压运行 `AuroraDesktop.exe`，桌面美学与外设中枢一步到位。

</div>

---

## ✨ 它是什么

Aurora Desktop 是一套专为深色壁纸与高阶 Windows 11 桌面深度定制的一体化桌面增强套件：

- **桌面美学与效率**：将凌乱图标收进**极光毛玻璃胶囊卡片**与**文件夹实时传送门**；以 **Spotlight 应用搜索 + 原生 NTFS 全盘秒搜**直达任意应用和文件；常驻**灵动岛媒体胶囊**、**液态玻璃天气卡**、**8 款高定艺术时钟**与**多屏全透明动态任务栏**。
- **视听与动态壁纸**：内置**多屏本地动态壁纸引擎**（支持静态图、硬件加速视频与无接缝 **GPU GLSL 330 实时着色器场景**）、**WASAPI 氛围音频频谱 HUD** 以及 **EarTrumpet 级原生多应用音量混音器**。
- **零驱动外设硬件中枢**：纯 Win32 `ctypes` 直连硬件，一站式集成 **罗技 HID++ 2.0 鼠标控制**、**索尼 INZONE 耳机控制** 与 **华硕天选（ASUS TX / TUF）性能调控**，可在任务栏右侧实时显示状态并呼出 Acrylic 快捷控制面板，告别臃肿的官方全家桶。

没有臃肿的 Electron 框架，没有常驻内存泄漏——静默后台仅约 **~12 MB 工作集 / ~76 MB 专用内存**，一套软件全部搞定。

## 📸 效果图

![Aurora Desktop 全景：极光胶囊收纳 + 媒体播放胶囊 + 艺术时钟 + 全透明任务栏](docs/images/hero-desktop.jpg)

![极光胶囊卡片：AI 悬浮栏 + 自动分组收纳](docs/images/capsule-cards.png)

![竖版全景：AI 栏 / 研发 / 娱乐 / 网络工具四组胶囊](docs/images/capsule-full.jpg)

## 🚀 核心能力一览

### 🔍 双引擎极光秒搜（Spotlight 应用搜索 + 原生 NTFS 全盘文件秒搜）
任何界面下，**连按两下 `Ctrl`**（或 `Alt + S`）呼出应用搜索，**`Alt + F`** 呼出全盘文件秒搜（可在界面右上角胶囊一键互切）：

![极光全局搜索：拼音首字母与模糊匹配](docs/images/spotlight-search.png)

- **极光应用搜索（Spotlight）**：
  - **拼音首字母模糊匹配**：输入 `wx` 秒出微信、`wyy` 出网易云、`vsc` 出 VS Code
  - **全覆盖检索**：胶囊内的应用 / PDF / 图片 / 文件夹 + 开始菜单全部已安装应用
  - **即时计算器 & 系统指令**：`128 * 4.5`、`sqrt(2)`、`sin(pi/4)` 回车直接复制；输入 `lock` 锁屏、`ip` 查本机 IP，任意词条回车直达网页搜索
- **原生 NTFS 全盘文件秒搜（`Alt + F`）**：
  - 内置 Win32 `FSCTL_ENUM_USN_DATA` 引擎直接索引本地 NTFS 磁盘（零外部 `everything.exe` 进程、零多余图标），支持空格多词 AND、`*.pdf` 通配符与路径筛选
  - **按需构建 + 闲置自动回收**：首次呼出时构建索引，关闭后 60 秒无操作自动销毁索引并释放内存，日常零后台负担

| 按键 | 应用搜索 (`Alt + S`) | 全盘文件秒搜 (`Alt + F`) |
| --- | --- | --- |
| `↑` / `↓` | 选择结果 | 选择结果 |
| `Enter` | 打开 | 打开 |
| `Ctrl + Enter` | 以管理员身份运行 | 复制完整路径 |
| `Alt + Enter` | 打开文件所在位置 | 打开文件所在位置 |
| `Esc` | 关闭 | 关闭 |

### 🧊 极光胶囊收纳、智能参考线与布局预设
- 桌面图标按 **AI 工具 / 研发 / 娱乐 / 网络工具 / 文档** 自动分组进毛玻璃卡片，支持自动卷起与多屏防出屏保护
- **🧲 智能参考线与磁吸对齐预览（Smart Guides）**：拖动任意胶囊、卡片、媒体栏或时钟时，实时显示边缘/中线对齐参考线、Figma 级等距分布标尺与柔光磁吸预览框（按住 `Alt` 临时禁用吸附）
- **📐 多套桌面布局预设**：内置「左侧黄金纵列 / 双翼对称分栏 / 极简留白模式」一键切换，并支持保存任意自定义桌面布局
- **📂 文件夹实时映射胶囊（Folder Portal）**：直接将 `Downloads`、近期截图或工作目录映射为桌面胶囊，新文件毫秒级自动浮现；**支持双向拖放**——既可直接从胶囊拖出文件发微信/上传网页，也能直接把文件、文件夹、网页链接或图片拖入胶囊自动归档
- **✨ 一键隐藏系统原生桌面图标 + 动态回收站**：无损隐藏杂乱的原桌面图标（退出自动还原）；内置此电脑、动态空/满状态回收站（支持直接拖入文件删除 & 右键一键清空）
- **图标自由拖拽排序 & 自定义图标**：跨胶囊拖放实时显示极光发光插入指示线，支持为任意条目替换 PNG / ICO / EXE 图标并自适应提取品牌色光晕
- 4 套极光色温 × 3 档玻璃通透度，主控台一键切换

### 🌌 多屏本地动态壁纸引擎 & 氛围频谱 HUD
- **多格式本地壁纸引擎（`Wallpapers/`）**：零联网请求、实时监听目录变化，支持**静态图片**（JPG / PNG / WebP / BMP）、**硬件加速循环视频**（MP4 / WebM / MOV / MKV 等）与 **原生 GPU GLSL 330 实时着色器场景（`*.aurorascene`）**——连续无接缝渲染、低显存/内存占用
- **多屏与智能省电**：兼容 Windows 11 26H2 / 24H2 ("Raised Desktop") 与传统 WorkerW 层级；支持多显示器独立壁纸、混合 DPI 物理坐标对齐、顺序/随机轮播、**全屏/最大化窗口按屏自动暂停（0% GPU 占用）** 以及全局音量/静音与其他应用出声自动静音
- **氛围音频频谱可视化 HUD**：纯 `ctypes` Windows WASAPI Loopback 采集 + 纯 Python Radix-2 FFT（`N=512`），集**实时律动频谱条 + 宽字距三语星期横幅（英/中/日）+ 极简日期时间**于一体，静音自动休眠零重绘，支持自由拖拽与多种极光配色

### 🔊 原生多应用音量混音器（内置 EarTrumpet 级体验）
- 纯 `ctypes` 实现 Windows Core Audio（WASAPI / MMDeviceAPI / PolicyConfig / WinRT AudioPolicyConfig），零第三方依赖，独立 STA 线程隔离防卡顿
- 任务栏原生常驻音量图标 + Acrylic 毛玻璃弹出面板：支持**多播放设备一键切换**、**实时 VU 峰值电平滑块**、**按应用独立调节音量与静音**，以及**将指定应用音频路由（Move App）到任意播放设备**

### 🎮 一体化原生外设与硬件控制中心（零官方全家桶负担）
全部通过纯 Win32 `ctypes` 直连硬件协议，支持任务栏状态徽标 + Acrylic 快捷弹窗 + 主控台完整面板：
- **🖱️ 罗技 HID++ 2.0 鼠标控制**：直连 LIGHTSPEED / Bolt / Unifying 接收器及 USB/蓝牙罗技鼠标（可脱离 G HUB 独立运行或与之和平共存），支持实时精准电量、多档 DPI 可视化滑块（含 HERO 2）、125–8000 Hz 回报率调节与休眠唤醒配置自动恢复守卫
- **🎧 索尼 INZONE H9 II 耳机控制**：USB HID 协议直连 + INZONE APO YAML 精确 48kHz RBJ 双二阶滤波系数计算 + Core Audio 麦克风控制，完整覆盖音效预设、10 段 EQ（Standard/Immersive 轴）、DRC、空间音效、ANC 降噪 / 环境音（1–20 级）/ 人声聚焦、硬件音量、游戏/聊天平衡、侧音与麦克风实时峰值测试
- **⚡ 华硕天选（ASUS TX / TUF）硬件性能中心**：直连 ASUS ATKACPI + NVIDIA NVML/NVAPI64 + Windows PDH，提供 2×2 实时硬件遥测矩阵与折线图、5 档性能模式、电池健康充电上限、**持久 CPU 睿频（Boost）与跨模式锁定**、无边框 8 节点 EC 风扇曲线与 GPU TGP/Boost/温度墙手动编辑器

### 🎵 灵动岛极光媒体播放胶囊（Windows SMTC）& 🌤 液态玻璃天气
- **灵动岛媒体胶囊**：自动识别 **网易云音乐 / Apple Music / Spotify / QQ 音乐 / Edge / Chrome / Firefox / Bilibili** 等正在播放的媒体，实时提取专辑封面主色调渲染极光背光；单击弹性展开完整播放器，支持**可拖拽进度条与实时时间戳**、原生系统音量滑块与悬停切歌/滚轮切源
- **Apple 液态玻璃天气卡片**：中国气象局直连（免代理秒出）与 Open-Meteo 双源互补，提供实时温度、今日高低温、日落标记与未来 6 小时逐时预报，支持中英文/拼音城市搜索与离线缓存

### 🕒 高定艺术桌面时钟
8 种手工调校的字体风格，冒号与饰线实时跟随主题色温，秒/分钟边界精准对齐刷新（不显示秒时每分钟仅重绘一次，零负担）：

| 风格 | 字体 |
| --- | --- |
| ✨ 极光纤雅几何风 | Outfit ExtraLight |
| 🌈 极光渐变大字风 | Outfit Light（主题流光渐变） |
| 🌌 极光流光花体风 | Playfair Display Italic × Great Vibes |
| 🏛️ 高定古典衬线风 | Cormorant Garamond |
| 🕰️ 罗马铭文古典风 | Cormorant Italic · 罗马纪年 |
| 🖌️ 东方书韵行楷风 | 华文行楷 · 干支节气 · 时辰印章 |
| 🍎 macOS 锁屏中文风 | Outfit Light |
| ✍️ 手写艺术分层风 | Ruthligos |

深色壁纸上的 8 种风格：

![深色壁纸下的时钟风格](docs/images/clock-styles-dark.png)

浅色壁纸上依旧清晰（多层柔和暗影光晕）：

![浅色壁纸下的时钟风格](docs/images/clock-styles-light.png)

### 🪟 多屏全透明动态任务栏引擎 · 🎛️ 10 页签主控台 & 极致低内存
自绘 C++ 原生引擎（`AuroraTaskbarTAP.dll` v2，基于 XAML `BackgroundFill` 视觉树追踪 + 共享内存多屏配置 + Win32 DWM 双管齐下），桌面空闲时任务栏真正"消失"；**支持多显示器独立模式与窗口最大化时自动切换深色毛玻璃**，彻底告别黑边冲突。内置显示器热插拔 / 断电冷却保护，切屏后自动重建毛玻璃表面并将外接屏组件拉回可见屏幕。

全新扩充的 **10 页签极光桌面主控台**（常规与性能 / 桌面组件 / 动态壁纸 / 罗技鼠标 / 索尼耳机 / 天选性能 / 胶囊分组 / 图标自定义 / 全局热键 / 外观与任务栏）配备 **2×2 可视化极光渐变色卡**、**分段胶囊选择器**、**实时内存监控与一键释放按钮**；关闭主控台窗口后自动销毁界面对象并裁剪 Windows Working Set，长期静默运行仅占极少系统资源：

![极光桌面主控台：可视化色卡与分段控制](docs/images/settings-center.png)

## 📦 安装与使用

1. 前往 [**Releases**](https://github.com/ciinob/AuroraDesktop/releases) 下载 `AuroraDesktop-win64-portable.zip` 并解压到任意可写目录（如 `D:\AuroraDesktop`）
2. 双击 `AuroraDesktop.exe` 即可打开 **极光桌面主控台**（同时挂载桌面胶囊、动态壁纸、音量混音器、媒体/天气/外设组件、时钟与全透明任务栏）：
   - **常规与性能**：接管原生桌面图标、开机静默自启、多套布局预设、**实时内存占用查看与一键释放内存**
   - **桌面组件**：按需开关媒体胶囊、天气卡（含城市搜索切换）、速记便签、音量混音器、外设任务栏徽标及 8 款高定艺术时钟
   - **动态壁纸**：管理本地静态/视频/GLSL 场景壁纸、多屏独立分配、轮播策略与氛围音频频谱 HUD
   - **罗技鼠标 / 索尼耳机 / 天选性能**：零驱动管理 DPI/回报率、10 段 EQ/ANC/空间音效、风扇曲线/CPU 睿频与性能模式
   - **胶囊分组 & 图标自定义**：新建/重命名/排序分组、切换卡片/胶囊栏/文件夹传送门形态，替换 PNG / ICO / EXE 图标
   - **全局热键 & 外观与任务栏**：可视化按键录制（带冲突检测）、2×2 可视化主题色卡、毛玻璃通透度与多屏透明任务栏模式
3. 关闭主控台窗口后界面对象即刻销毁释放内存，程序在桌面与托盘静默低功耗运行；**再次双击 exe、左键单击托盘图标、点左上角 AI 栏齿轮按钮，或按 `Alt + ,`** 均可随时唤出主控台。托盘右键提供分组清晰的「桌面组件」「外观与任务栏」子菜单及「🧹 释放后台内存」。

> 系统要求：Windows 11（24H2 / 26H2 已验证）
>
> 便携版将 `config.json`、`Groups/`、`Wallpapers/`、`memo.txt` 放在 exe 同目录；装在只读目录（如 Program Files）时自动改用 `%APPDATA%\AuroraDesktop`。托盘菜单「🔄 检查更新」可一键查看新版本。

## 🛠️ 从源码运行

```bash
pip install -r requirements.txt          # PySide6 / pywin32 / pyinstaller / Pillow / winrt-*
python src/main.py                       # 或运行 scripts\dev_run.bat 一键调试
python -m unittest discover -s tests -v  # 运行全部 95 项单元与无头渲染测试
scripts\rebuild_exe.bat                  # PyInstaller (onedir) 重新打包并热替换
```

## 🧱 技术栈

- **UI 与图形层**：Python 3.13 + PySide6（自绘毛玻璃、QOpenGLWidget + GLSL 330 实时着色器场景、QtMultimedia 硬件加速视频、QPainterPath 文字光晕、高刷新动画）
- **原生系统与硬件层**：C++ XAML 任务栏引擎（`src/native/CMakeLists.txt` 可从源码重建 DLL）+ 纯 `ctypes` Win32 API（`FSCTL_ENUM_USN_DATA` 全盘索引、Core Audio / WASAPI Loopback / PolicyConfig、Logitech HID++ 2.0、Sony INZONE USB HID & APO、ASUS ATKACPI / NVML / PDH、Working Set 裁剪）
- **字体排版**：Outfit / Cormorant Garamond / Playfair Display / Great Vibes / Ruthligos / 华文行楷，全部随包内置
- **持续集成**：GitHub Actions 自动编译 C++ DLL 与 `onedir` 便携包，并提取 `CHANGELOG.md` 说明随 tag 发布 Release（附 SHA256 校验）

## 📄 许可

程序源码 [MIT](LICENSE)；内置字体各自遵循其许可，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

<div align="center">
如果它让你的桌面好看了一点，欢迎点个 ⭐ Star
</div>
