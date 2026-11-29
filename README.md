<div align="center">

<img src="assets/aurora.png" width="96" alt="Aurora Desktop Logo"/>

# Aurora Desktop · 极光桌面

**Windows 11 桌面美学套件：毛玻璃收纳 · 灵动岛媒体胶囊 · 液态玻璃天气 · 任务栏鼠标电量 · 双引擎秒搜 · 艺术时钟 · 全透明任务栏**

[![Platform](https://img.shields.io/badge/Platform-Windows%2011-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Release](https://img.shields.io/github/v/release/ciinob/AuroraDesktop?color=2dd4bf&label=Release)](https://github.com/ciinob/AuroraDesktop/releases)
[![Built with](https://img.shields.io/badge/Built%20with-PySide6%20%2B%20C%2B%2B-a855f7)](https://github.com/ciinob/AuroraDesktop)

中文 | **[English](README.en.md)** | **[更新日志](CHANGELOG.md)**

单文件、免安装、开机自启、极致低内存占用。双击 `AuroraDesktop.exe`，桌面即刻焕然一新。

</div>

---

## ✨ 它是什么

Aurora Desktop 是一套专为深色壁纸深度定制的桌面增强套件：把你凌乱的桌面图标收进一排**极光毛玻璃胶囊卡片**，用 **Spotlight 应用搜索 + 原生 NTFS 全盘秒搜**随时直达任何应用或文件，桌面常驻**灵动岛媒体胶囊**、**液态玻璃天气卡**与**高定艺术时钟**，任务栏右侧挂载**无线鼠标电量**，再配一条**真正全透明、能看见壁纸的任务栏**。

没有臃肿的框架，没有常驻内存泄漏——一个 exe，静默后台仅约 **~12 MB 工作集 / ~76 MB 专用内存**，全部搞定。

## 📸 效果图

![Aurora Desktop 全景：极光胶囊收纳 + 媒体播放胶囊 + 艺术时钟 + 全透明任务栏](docs/images/hero-desktop.jpg)

![极光胶囊卡片：AI 悬浮栏 + 自动分组收纳](docs/images/capsule-cards.png)

![竖版全景：AI 栏 / 研发 / 娱乐 / 网络工具四组胶囊](docs/images/capsule-full.jpg)

## 🚀 六大核心能力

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
- **📂 文件夹实时映射胶囊（Folder Portal）**：直接将 `Downloads`、近期截图或工作目录映射为桌面胶囊，新文件毫秒级自动浮现，支持直接从胶囊拖出文件发微信/上传网页
- **✨ 一键隐藏系统原生桌面图标 + 动态回收站**：无损隐藏杂乱的原桌面图标（退出自动还原）；内置此电脑、动态空/满状态回收站（右键一键清空）
- **图标自由拖拽排序 & 自定义图标**：跨胶囊拖放实时显示极光发光插入指示线，支持为任意条目替换 PNG / ICO / EXE 图标并自适应提取品牌色光晕
- 4 套极光色温 × 3 档玻璃通透度，主控台一键切换

### 🎵 灵动岛极光媒体播放胶囊（Windows SMTC）
- 自动识别 **网易云音乐 / Apple Music / Spotify / QQ 音乐 / Edge / Chrome / Firefox / Bilibili** 等正在播放的媒体，优先锁定音乐播放器
- **专辑封面自适应极光背光**：实时提取封面主色调渲染极光氛围背光与边框光晕，搭配高对比度清晰排版与底部进度细条
- **灵动岛展开播放器**：单击胶囊即可弹性展开完整控制面板，支持**可拖拽进度条与实时时间戳**（无时间线播放器自动呈现极光动态波形）、纯原生 Core Audio **系统音量调节与一键静音**
- **悬停切歌 & 滚轮切源**：常态显示极光动态音律条，鼠标悬停平滑淡入上一首 / 播放暂停 / 下一首控制按钮；多音源同时开启时支持滚轮或右键一键切换

### 🌤 液态玻璃天气小组件 & 🖱️ 任务栏鼠标电量
- **Apple 液态玻璃天气卡片**：中国气象局直连（免代理秒出）与 Open-Meteo 双源互补，提供实时温度、今日高低温、日落标记与未来 6 小时逐时预报，支持城市搜索与离线缓存
- **Windows 11 任务栏鼠标电量指示器**：原生停靠于系统托盘左侧，自动读取 **Logitech G HUB** 与 **Windows 蓝牙 PnP** 无线鼠标电量与充电状态，随浅色/深色任务栏自动反色并在全屏游戏/视频时自动隐藏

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

### 🪟 全透明动态任务栏引擎 · 🎛️ 全新主控台 & 极致低内存
自绘 C++ 原生引擎（`AuroraTaskbarTAP.dll`，XAML `BackgroundFill` + Win32 `ACCENT_ENABLE_TRANSPARENTGRADIENT` 双管齐下），桌面空闲时任务栏真正"消失"；**支持窗口最大化时自动切换深色毛玻璃**，兼顾通透壁纸美学与白底窗口可读性——彻底告别 TranslucentTB 的黑边冲突。内置显示器热插拔 / 断电冷却保护，切屏后自动重建毛玻璃表面并将外接屏上的组件拉回可见屏幕。

全新重构的 **6 页签极光桌面主控台**（常规与性能 / 桌面组件 / 胶囊分组 / 图标自定义 / 全局热键 / 外观与任务栏）配备 **2×2 可视化极光渐变色卡**、**分段胶囊选择器**、**实时内存监控与一键释放按钮**；关闭主控台窗口后自动销毁界面对象并裁剪 Windows Working Set，配合层级化托盘菜单与有界缓存机制，长期静默运行仅占极少系统资源：

![极光桌面主控台：可视化色卡与分段控制](docs/images/settings-center.png)

## 📦 安装与使用

1. 前往 [**Releases**](https://github.com/ciinob/AuroraDesktop/releases) 下载 `AuroraDesktop.exe`
2. 双击 `AuroraDesktop.exe` 即可打开 **极光桌面主控台**（同时挂载桌面胶囊、媒体/天气组件、时钟与全透明任务栏）：
   - **常规与性能**：接管原生桌面图标、开机静默自启、多套布局预设、**实时内存占用查看与一键释放内存**
   - **桌面组件**：按需开关媒体胶囊、天气卡（含城市搜索切换）、速记便签、鼠标电量及 8 款高定艺术时钟
   - **胶囊分组**：新建/重命名/删除分组、切换「折叠卡片 ↔ 横向胶囊栏 ↔ 实时文件夹映射」形态、上下排序
   - **图标自定义**：为任意应用/文件夹替换 PNG / ICO / EXE 图标，实时预览自适应流光色晕
   - **全局热键**：可视化按键录制（带热键冲突检测）
   - **外观与任务栏**：2×2 可视化主题色卡、毛玻璃通透度分段开关与全透明任务栏模式
3. 关闭主控台窗口后界面对象即刻销毁释放内存，程序在桌面与托盘静默低功耗运行；**再次双击 exe、左键单击托盘图标、点左上角 AI 栏齿轮按钮，或按 `Alt + ,`** 均可随时唤出主控台。托盘右键提供分组清晰的「桌面组件」「外观与任务栏」子菜单及「🧹 释放后台内存」。

> 系统要求：Windows 11（24H2 已验证）
>
> 便携版将 `config.json`、`Groups/`、`memo.txt` 放在 exe 同目录；装在只读目录（如 Program Files）时自动改用 `%APPDATA%\AuroraDesktop`。托盘菜单「🔄 检查更新」可一键查看新版本。

## 🛠️ 从源码运行

```bash
pip install -r requirements.txt          # PySide6 / pywin32 / pyinstaller / Pillow / winrt-*
python src/main.py                       # 或运行 scripts\dev_run.bat 一键调试
python -m unittest discover -s tests -v  # 运行全部 31 项单元与无头渲染测试
scripts\rebuild_exe.bat                  # PyInstaller 重新打包并热替换 exe
```

## 🧱 技术栈

- **UI 层**：Python 3.13 + PySide6（自绘毛玻璃、QPainterPath 文字光晕、高刷新动画、可视化色卡与分段控件）
- **原生层**：C++ XAML 任务栏引擎 + Win32 API（`FSCTL_ENUM_USN_DATA` 全盘索引、Core Audio 音量控制、置底、点击穿透、全局热键、Working Set 裁剪），`src/native/CMakeLists.txt` 可从源码重建 DLL
- **字体排版**：Outfit / Cormorant Garamond / Playfair Display / Great Vibes / Ruthligos / 华文行楷，全部随包内置
- **持续集成**：GitHub Actions 自动编译 DLL 与单文件 exe，并提取 `CHANGELOG.md` 说明随 tag 发布 Release（附 SHA256 校验）

## 📄 许可

程序源码 [MIT](LICENSE)；内置字体各自遵循其许可，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

<div align="center">
如果它让你的桌面好看了一点，欢迎点个 ⭐ Star
</div>
