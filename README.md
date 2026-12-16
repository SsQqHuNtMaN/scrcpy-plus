<div align="center">

<img src="app/ui/icon.png" alt="scrcpy-plus" width="64" />

# scrcpy-plus

给 [scrcpy](https://github.com/Genymobile/scrcpy)（v3.3.1）加了个图形界面和手动曝光控制，用来拿手机当电脑摄像头。

[![Release](https://img.shields.io/github/v/release/SsQqHuNtMaN/scrcpy-plus?style=flat-square&color=3b82f6)](https://github.com/SsQqHuNtMaN/scrcpy-plus/releases/latest)
[![License](https://img.shields.io/badge/License-Apache--2.0-1f2937?style=flat-square)](LICENSE)

</div>

<p align="center">
  <img src="docs/preview.png" alt="scrcpy-plus" width="880" />
</p>

## 为什么做这个

拿 `scrcpy --video-source=camera` 把安卓手机当摄像头时，光线一暗，手机自动曝光就会偷偷把帧率压到 24fps 甚至更低，而且原版只能纯命令行启动，想换分辨率、调亮度、看多台手机状态都很折腾。

`scrcpy-plus` 只干了两件事：

1. **加了手动/自动曝光开关**：改了几行 `scrcpy-server` 的 Camera2 代码，可以直接关掉自动曝光，手动锁快门、调 ISO、锁帧率。推流过程中拖动 ISO 或切快门是实时生效的，画面不用断。
2. **加了个 GUI**：插上手机自动识别，顺便把这台手机支持哪些镜头、分辨率、帧率拉出来给你点选。同时连多台手机也能分别开、各自记忆配置（存在本地 `presets.json`）。

> 界面通过系统自带 WebView2（`pywebview`）在原生桌面窗口中渲染，不塞 Electron，打包后的便携版约 20MB 出头。

## 怎么用

1. 去 [Releases](https://github.com/SsQqHuNtMaN/scrcpy-plus/releases/latest) 下载 `scrcpy-plus-v1.3.0-win64.zip`，解压。
2. 手机打开 **开发者选项 → USB 调试**，插上数据线，在手机上点「允许」。
3. 双击 `scrcpy-plus.exe` 打开界面，左侧选设备，点 **启动**。

压缩包里已经带了 `scrcpy`、`adb` 和改好的 `scrcpy-server-custom`，不用自己装 Python 或配环境变量。

**命令行用法**（参数与原版 `scrcpy` 完全一致，额外补充了曝光、锁帧和桥接探针参数）：

```powershell
scrcpy-plus.exe -s <序列号> --video-source=camera --camera-id=0 --camera-size=1920x1080 --camera-fps=30 --fps-lock=30 --ae-mode=off --exposure-ns=20000000 --iso=200
```

### Python 低延迟抓帧与多点触控桥接 (`scrcpy_bridge.py`)

除了原有的摄像头推流 GUI，仓库内置的 `app/scrcpy_bridge.py` 可以直接复用 `bin/scrcpy-server-custom`（v3.3.1）+ `ffmpeg`，在 Python 里无窗口拉取设备实时 RGB numpy 帧（`ScrcpyBridge.get_frame()`）并下发 `INJECT_TOUCH_EVENT` 多指触控（`touch_down` / `touch_move` / `touch_up` / `tap`），适合机器人/视觉闭环与自动化脚本对接：

```powershell
python app/scrcpy_plus.py --bridge-probe --max-size 800 --fps 60 --seconds 3 --save-frame frame.png
```

**系统要求**
- 电脑：Windows 10 / 11（需要系统里有 WebView2 Runtime）
- 手机：Android 12 及以上（少数机型厂商限制了第三方 Camera2 的手动曝光接口，如果调 ISO 没反应可以切回自动模式用 `AE_LOCK` 或曝光补偿）

## 源码与构建

<details>
<summary>自己跑源码或重新打包看这里</summary>

从源码直接跑（需要系统 PATH 里有 `scrcpy` 和 `adb`，以及编好的 `scrcpy-server-custom`）：

```powershell
python app/scrcpy_plus.py
```

打便携版 zip（`.build-venv` 里装好 `pyinstaller` 后）：

```powershell
.\scripts\build_release.ps1 -Version v1.0.0
```

服务端改动在 `server-patch/CameraCapture.patch`，基于 `Genymobile/scrcpy` 的 `v3.3.1` 标签。核心思路就是在 `CameraCapture.java` 里每隔 300ms 读一次 `debug.scrcpy.*` 属性，有变化就重新 `setRepeatingRequest`。

</details>

## 协议

基于 [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy)（v3.3.1）修改，按原项目使用 **Apache License 2.0**（见 [LICENSE](LICENSE)）。
