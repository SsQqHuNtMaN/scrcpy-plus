<div align="center">

<img src="app/ui/icon.png" alt="scrcpy-plus" width="76" />

# scrcpy-plus

基于 [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy)（v3.3.1）的图形控制台与 Camera2 实时调参增强版

[![Release](https://img.shields.io/github/v/release/SsQqHuNtMaN/scrcpy-plus?style=flat-square&color=3b82f6)](https://github.com/SsQqHuNtMaN/scrcpy-plus/releases/latest)
[![Platform](https://img.shields.io/badge/Windows-10%20%2F%2011-1f2937?style=flat-square)](https://github.com/SsQqHuNtMaN/scrcpy-plus/releases/latest)
[![Android](https://img.shields.io/badge/Android-12%2B-1f2937?style=flat-square)](#快速开始)
[![License](https://img.shields.io/badge/License-Apache--2.0-1f2937?style=flat-square)](LICENSE)

[下载便携版](https://github.com/SsQqHuNtMaN/scrcpy-plus/releases/latest) · [功能对比](#功能对比) · [快速开始](#快速开始) · [工作原理](#工作原理) · [从源码构建](#从源码构建)

</div>

<p align="center">
  <img src="docs/preview.png" alt="scrcpy-plus 界面预览" width="900" />
</p>

---

## 功能对比

把 Android 手机当作电脑高画质摄像头时，原版 `scrcpy` 仅支持基础命令行启动，暗光下会自动降帧且无法固定快门或 ISO。`scrcpy-plus` 在保留原版低延迟的基础上，增加了桌面控制界面与不中断画面的参数热更新能力：

| 特性 | 原版 `scrcpy` | `scrcpy-plus` |
| --- | --- | --- |
| 交互方式 | 纯命令行参数 | 多机位桌面控制台，自动检测设备与镜头能力 |
| 曝光与 ISO | 仅自动曝光，不支持手动调节 | 手动/自动切换，支持 `1/30`～`1/200` 快门与 `50～12800` ISO |
| 运行中调亮度 | 不支持 | **实时热更新**，拖动滑块或改参数不断流、不黑屏 |
| 帧率控制 | 依赖设备自动曝光分配 | 支持 `CONTROL_AE_TARGET_FPS_RANGE` 强制锁帧 + 60 秒帧率曲线 |
| 窗口与配置 | 每次手动输入参数 | 支持无边框模式、自定义标题，按设备自动保存 `presets.json` |
| 部署方式 | 需配置 PATH / 命令脚本 | 开箱即用便携包，内置 `scrcpy`、`adb` 与定制版服务端 |

---

## 快速开始

1. 前往 [Releases](https://github.com/SsQqHuNtMaN/scrcpy-plus/releases/latest) 下载 `scrcpy-plus-v1.0.0-win64.zip` 并解压到任意目录。
2. 在手机 **开发者选项** 中开启 **USB 调试**，用数据线连接电脑并在手机端点击允许。
3. 双击运行 **`scrcpy-plus.exe`**，在左侧列表选中设备后点击 **启动**。

> [!NOTE]
> - 电脑端需 **Windows 10 / 11**（界面基于系统内置 Microsoft Edge 独立窗口渲染，无需额外安装运行库）。
> - 手机端需 **Android 12 及以上**（Camera 采集接口的最低系统要求）。

---

## 工作原理

`scrcpy-plus` 由轻量本地控制台与改造后的 `scrcpy-server` 两部分组成：

1. **控制台（`app/scrcpy_plus.py`）**：启动本地回环服务并拉起独立应用窗口，自动轮询 `adb devices`、探测 `--list-camera-sizes` 能力，并将参数变更防抖后写入手机端临时属性。
2. **服务端热更新（`server-patch/CameraCapture.patch`）**：在原版 `CameraCapture.java` 中每 `300ms` 检查一次 `debug.scrcpy.*` 属性签名，检测到变化即重建 `CaptureRequest` 并调用 `setRepeatingRequest` 刷新，实现不断流调参。

<details>
<summary>展开查看支持的系统属性（debug.scrcpy.*）</summary>

| 属性名 | 示例值 | 对应 Camera2 参数 |
| --- | --- | --- |
| `debug.scrcpy.fps_lock` | `30` | `CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE` |
| `debug.scrcpy.ae_mode` | `off` | `CaptureRequest.CONTROL_AE_MODE` |
| `debug.scrcpy.exposure_ns` | `20000000` | `CaptureRequest.SENSOR_EXPOSURE_TIME`（纳秒） |
| `debug.scrcpy.iso` | `200` | `CaptureRequest.SENSOR_SENSITIVITY` |
| `debug.scrcpy.ae_lock` | `1` | `CaptureRequest.CONTROL_AE_LOCK` |
| `debug.scrcpy.ae_comp` | `-2` | `CaptureRequest.CONTROL_AE_EXPOSURE_COMPENSATION` |

</details>

---

## 从源码构建

<details>
<summary>展开查看源码运行与便携包构建步骤</summary>

**直接从源码运行**（需提前将 `scrcpy`、`adb` 加入 `PATH`，并将定制版 `scrcpy-server-custom` 放在仓库根目录）：

```powershell
python app/scrcpy_plus.py
```

**构建便携版压缩包**（需预先准备 `.build-venv` 并安装 `pyinstaller`）：

```powershell
.\scripts\build_release.ps1 -Version v1.0.0
```

如需自行编译定制版 `scrcpy-server`，可将 `server-patch/CameraCapture.patch` 应用到 [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy) 的 `v3.3.1` 标签源码后执行 `.\gradlew.bat :server:assembleRelease`。

</details>

---

## 协议与致谢

本项目基于 [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy)（v3.3.1）构建，遵循 **Apache License 2.0** 开源协议，详见 [LICENSE](LICENSE)。
