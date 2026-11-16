# Digimon Super Xros Wars Recomp

**用静态重编译把 NDS 游戏《数码宝贝物语 超级合体战争 红》（デジモンストーリー スーパークロスウォーズ レッド）原生移植到 Windows PC。它不是模拟器。ROM 需要你自己提供，游戏会在第一次启动时在你的电脑上构建出来。**

[English](README.md) | [日本語](README.ja.md) | 简体中文

![在 Windows 上原生运行的开场画面、3D 战斗和地图](media/banner.png)

《数码宝贝物语 超级合体战争 红》（Bandai Namco Games，2011 年，仅在日本发售）是一款 NDS 战棋 RPG。本项目把游戏的 ARM9/ARM7 机器码预先翻译成 C 代码，再编译成普通的 Windows 程序。原版游戏逻辑以原生代码运行，并支持窗口化、手柄、高分辨率 3D、即时存档和设置菜单。

> **非官方粉丝项目**，与 Bandai Namco、东映动画、任天堂均无关。本仓库和发布包里不含任何受版权保护的游戏数据，请使用你自己合法持有的游戏。启动器生成的 `rom\` 和 `game\` 文件夹里含有游戏内容，请不要分享。

## 在 Windows 上游玩

1. 从 [Releases](../../releases) 下载 `DigimonSuperXrosWarsRecomp-win64-<版本>.zip`。
2. 把**整个**文件夹解压到你有写权限的位置（例如 `文档\Games`），不要放进 `Program Files`。
3. 运行 **`Digimon Super Xros Wars Recomp.exe`**，然后选择你的 ROM。
4. 第一次启动会校验 ROM 并构建游戏，有进度条，**几分钟**就能完成；之后每次都是秒开。

构建需要的东西全部放在 zip 的 `kit\` 里：Python、clang/LLVM（llvm-mingw）、CMake、Ninja、SDL3 和框架源码。不需要另外安装任何东西，也不会联网下载。**也不需要 DS 的 BIOS 或固件 dump**，游戏用开源的 FreeBIOS 启动。

## 安卓版（实验性）

Windows 包可以在你的电脑上**为你自己的手机或平板生成 APK**。先正常完成一次首次启动，再运行 `Build Android APK.cmd`。第一次会从官方渠道下载 Java、Gradle 和 Android SDK/NDK（约 3 GB，需要同意 Android SDK 许可协议，用时 10–20 分钟）。把生成的 `android\DigimonSuperXrosWarsRecomp.apk` 和 ROM 一起拷到设备上安装，打开应用后按提示选择 ROM。APK 里含有游戏内容，所以我们不提供现成的下载，也请不要分享（需要 Android 9 以上、64 位 ARM）。

## 支持的 ROM

| 项目 | 值 |
| --- | --- |
| 游戏 | 数码宝贝物语 超级合体战争 红（日版） |
| 游戏代码 | `TLTJ`，revision 0 |
| 大小 | 67,108,864 字节（64 MiB） |
| SHA-1 | `aee7dadd31becf0b33c5ac857a2c13978cb16bec` |

暂不支持《蓝》（`TLUJ`）和汉化版、英化版。

## 功能

- 主 ARM9/ARM7 程序以 x86-64 原生代码运行
- 设置菜单（`Esc`）：窗口、无边框和全屏，1–4 倍窗口缩放，整数缩放，1–4 倍 3D 内部分辨率，像素滤镜，DS 色彩模式，LCD 网格，垂直同步，音量
- 12 个即时存档位：`Shift+F1`…`F12` 存档，`F1`…`F12` 读档
- 按住 `Tab` 快进
- 键盘和手柄都可以改键；鼠标在下屏模拟触摸
- 游戏内存档与原机格式相同（64 KiB EEPROM）

## 按键

| 键盘 | DS | | 键盘 | DS |
| --- | --- | --- | --- | --- |
| `Z` | A | | `Q` | L |
| `X` | B | | `W` | R |
| `A` | Y | | `Enter` | Start |
| `S` | X | | `Backspace` | Select |
| 方向键 | 十字键 | | 鼠标（下屏） | 触摸 |

## 进度

**可玩（抢先体验）。** 下面这些已经在 Windows 上实际玩过并核对：启动、开场动画、标题画面、序章（地图、剧情对话、最初几场战斗含 3D 战斗画面、战斗结算）、在游戏内终端存档、重启后选「つづきからはじめる」继续游戏。

还没有验证的：后续章节和完整通关、触摸精度、与其他模拟器的存档互通、Linux/macOS 版本（安卓版为实验性）、Wi-Fi、麦克风。遇到问题请到 [Issues](../../issues) 反馈。

## 常见问题

**这是模拟器吗？** 不是。游戏代码会在运行前被翻译成原生代码，只有 CPU 以外的硬件（画面、声音、计时器等）是模拟实现的。

**需要 BIOS 吗？** 不需要。游戏用内置的 FreeBIOS 启动；测试中它的画面输出和真机 BIOS 逐像素一致。

**有中文或英文版吗？** 目前还没有，只支持日版 `TLTJ`。

**存档在哪里？** 在 `save\SXW.sav`，是标准的 64 KiB EEPROM 存档。

## 许可

本仓库代码采用 [MIT](LICENSE) 许可。随包附带的框架主要采用 PolyForm Noncommercial 1.0.0，所以整个移植**仅限非商业用途**。详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。“Digimon / 数码宝贝”是万代和东映动画的商标。
