# scrcpy-plus

基于 [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy)（v3.3.1）的增强版桌面控制台，为手机摄像头采集提供图形界面，并支持在不中断画面的情况下实时调节曝光、快门与 ISO。

![scrcpy-plus 界面预览](docs/preview.png)

## 相比原版增加了什么

- **多机位管理**：自动轮询识别多台 USB / 无线 ADB 设备，显示在线状态、实时 FPS 与近 60 秒帧率曲线。
- **设备能力自动探测**：连接后自动读取手机支持的摄像头（前/后置）、分辨率列表、帧率及 High Speed 档位。
- **运行中实时调亮度**：对 `scrcpy-server` 做了轻量改造（见 `server-patch/CameraCapture.patch`），拖动 ISO 刻度条、切换快门或调整曝光补偿时无需重启画面，即时生效。
- **按相机档位排列的 ISO 与快门控制**：提供 `50 ~ 12800` 固定刻度吸附与任意整数手动输入，快门支持 `1/30` ~ `1/200` 常用抗频闪档位及纳秒自定义。
- **强制锁帧与无边框窗口**：支持锁定目标 FPS（`CONTROL_AE_TARGET_FPS_RANGE`）、自定义窗口标题与 `--window-borderless`，方便直接给 OBS 等软件采集。
- **按设备记忆配置**：每台手机的参数自动保存至本地 `presets.json`，下次插线即用。

## 快速开始（便携版）

1. 前往 [Releases](../../releases) 下载最新的 `scrcpy-plus-v1.0.0-win64.zip` 并解压到任意目录。
2. 手机开启 **开发者选项 → USB 调试** 并连接电脑（首次连接需在手机上点「允许」）。
3. 双击运行 **`scrcpy-plus.exe`**，在左侧选中设备后点击 **启动**。

> 压缩包已内置 `scrcpy`、`adb` 与定制版 `scrcpy-server-custom`，无需提前安装 Python 或配置环境变量。

## 环境要求

- **电脑端**：Windows 10 / 11（使用系统自带 Microsoft Edge 独立窗口渲染界面）
- **手机端**：Android 12 及以上（`scrcpy --video-source=camera` 的系统要求）

## 工作原理简述

1. 本程序在本地回环端口启动轻量 HTTP 服务，通过 Edge `--app` 模式呈现控制界面，并注入原生多尺寸窗口图标。
2. 定制版 `scrcpy-server` 在 `CameraCapture.java` 中每 `300ms` 检查一次 `debug.scrcpy.*` 系统属性：
   - `debug.scrcpy.fps_lock`：锁定帧率范围
   - `debug.scrcpy.ae_mode` / `exposure_ns` / `iso`：手动曝光、快门（纳秒）与感光度
   - `debug.scrcpy.ae_lock` / `ae_comp`：自动曝光锁定与曝光补偿
3. 检测到属性变化时直接调用 `CameraCaptureSession.setRepeatingRequest` 热更新参数，不中断采集会话。

## 从源码运行与打包

```powershell
# 直接从源码运行（需要提前将 scrcpy / adb 加入 PATH，并放置 scrcpy-server-custom）
python app/scrcpy_plus.py

# 打包便携版 Release（需安装 pyinstaller，并指定包含 scrcpy/adb 的目录）
.\scripts\build_release.ps1 -Version v1.0.0
```

## 开源协议与致谢

- 本项目基于 [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy)（v3.3.1）修改，遵循 **Apache License 2.0** 协议（详见 [LICENSE](LICENSE)）。
