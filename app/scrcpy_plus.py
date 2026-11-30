"""scrcpy-plus 控制台：本地 HTTP 后端 + Edge App 窗口前端（零第三方运行依赖）。"""
import ctypes
import ctypes.wintypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

FROZEN = getattr(sys, "frozen", False)
BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent

UI_DIR = BUNDLE_DIR / "ui"
UI_FILE = UI_DIR / "index.html"
ICON_FILE = UI_DIR / "icon.png"
ICO_FILE = UI_DIR / "icon.ico"

BIN_DIR = BUNDLE_DIR / "bin"
PRESETS_PATH = APP_DIR / "presets.json"
PROFILE_DIR = APP_DIR / ".ui-profile"

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BOOL_KEYS = {"high_speed", "borderless", "ae_lock"}

DEFAULT_PRESET = {
    "camera_id": "0",
    "size": "1920x1080",
    "fps": "30",
    "fps_lock": "30",
    "bit_rate": "6M",
    "high_speed": False,
    "borderless": False,
    "audio": "none",
    "ae_mode": "off",
    "exposure_ns": "20000000",
    "iso": "200",
    "ae_lock": False,
    "ae_comp": "",
    "window_title": "Phone-Cam",
}


def find_server_path() -> Path:
    for candidate in (
        BIN_DIR / "scrcpy-server-custom",
        APP_DIR / "scrcpy-server-custom",
        Path(r"D:\Tools\scrcpy-custom\scrcpy-server-custom"),
    ):
        if candidate.exists():
            return candidate
    return BIN_DIR / "scrcpy-server-custom"


def find_adb() -> str:
    bundled = BIN_DIR / "adb.exe"
    if bundled.exists():
        return str(bundled)
    return shutil.which("adb") or "adb"


def find_scrcpy() -> str:
    bundled = BIN_DIR / "scrcpy.exe"
    if bundled.exists():
        return str(bundled)
    p = shutil.which("scrcpy")
    if p and "chocolatey" in p.lower() and "\\bin\\" in p.lower():
        real = Path(p).parent.parent / "lib" / "scrcpy" / "tools" / "scrcpy.exe"
        if real.exists():
            return str(real)
    choco_real = Path(r"C:\ProgramData\chocolatey\lib\scrcpy\tools\scrcpy.exe")
    if choco_real.exists():
        return str(choco_real)
    return p or "scrcpy"


def build_subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    srv = find_server_path()
    if srv.exists():
        env["SCRCPY_SERVER_PATH"] = str(srv)
    if BIN_DIR.exists():
        env["PATH"] = str(BIN_DIR) + os.pathsep + env.get("PATH", "")
    return env


def parse_adb_devices(output: str) -> list[dict]:
    devices = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = ""
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1]
                break
        display_name = model if model else serial
        devices.append({
            "serial": serial,
            "state": state,
            "model": model,
            "display_name": display_name,
        })
    return devices


def parse_camera_list(output: str) -> list[dict]:
    cameras: list[dict] = []
    current: dict | None = None
    in_high_speed = False
    cam_header_re = re.compile(r"--camera-id=(\S+)\s+\(([^,]+),\s*(\d+x\d+),\s*fps=\[([^\]]*)\]\)")
    size_line_re = re.compile(r"^-\s+(\d+x\d+)(?:\s+\(fps=\[([^\]]*)\]\))?$")

    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        header_match = cam_header_re.search(line)
        if header_match:
            fps_items = [x.strip() for x in header_match.group(4).split(",") if x.strip()]
            current = {
                "id": header_match.group(1),
                "facing": header_match.group(2).strip(),
                "default_size": header_match.group(3),
                "fps_list": fps_items,
                "sizes": [],
                "high_speed": [],
            }
            cameras.append(current)
            in_high_speed = False
            continue
        if current is None:
            continue
        if line.startswith("High speed capture"):
            in_high_speed = True
            continue
        size_match = size_line_re.match(line)
        if size_match:
            size_str = size_match.group(1)
            hs_fps_raw = size_match.group(2)
            if in_high_speed:
                hs_fps = [x.strip() for x in hs_fps_raw.split(",") if x.strip()] if hs_fps_raw else []
                current["high_speed"].append({"size": size_str, "fps": hs_fps})
            else:
                current["sizes"].append(size_str)
    return cameras


def parse_fps_line(line: str) -> int | None:
    match = re.search(r"\bINFO:\s*(\d+)\s*fps\b", line)
    return int(match.group(1)) if match else None


def run(args, timeout=10, env=None):
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        timeout=timeout,
        env=env,
    )


class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.devices: list[dict] = []
        self.cameras: dict[str, list] = {}
        self.probing: set[str] = set()
        self.procs: dict[str, subprocess.Popen] = {}
        self.fps: dict[str, int] = {}
        self.hist: dict[str, deque] = {}
        self.logs: deque = deque(maxlen=800)
        self.log_id = 0
        self.presets = self._load()
        self.last_seen = time.time()
        self.seen = False
        self.clients = 0
        self.bye_at = None

    def _load(self):
        try:
            return json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save(self):
        try:
            PRESETS_PATH.write_text(json.dumps(self.presets, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            self.log(f"[警告] 保存预设失败: {exc}")

    def log(self, msg):
        with self.lock:
            for line in str(msg).splitlines() or [""]:
                self.log_id += 1
                self.logs.append((self.log_id, time.strftime("%H:%M:%S"), line))

    def preset_for(self, dev):
        p = dict(DEFAULT_PRESET)
        p["window_title"] = f"Cam-{dev['model'] or dev['serial'][-4:]}"
        p.update(self.presets.get(dev["serial"], {}))
        p["fps_lock"] = str(p.get("fps_lock") or "0")
        return p

    def running(self, serial):
        p = self.procs.get(serial)
        return bool(p and p.poll() is None)


ST = State()


def normalize(cfg: dict) -> dict:
    out = {}
    for k, default in DEFAULT_PRESET.items():
        v = cfg.get(k, default)
        out[k] = bool(v) if k in BOOL_KEYS else ("" if v is None else str(v).strip())
    out["fps_lock"] = out["fps_lock"] or "0"
    return out


def save_preset(serial, cfg):
    with ST.lock:
        ST.presets[serial] = cfg
    ST.save()


def prop_command(cfg: dict) -> str:
    manual = cfg["ae_mode"] == "off"
    comp = cfg["ae_comp"]
    pairs = [
        ("fps_lock", cfg["fps_lock"] if cfg["fps_lock"] != "0" else ""),
        ("ae_mode", "off" if manual else ""),
        ("exposure_ns", cfg["exposure_ns"] if manual else ""),
        ("iso", cfg["iso"] if manual else ""),
        ("ae_lock", "1" if (not manual and cfg["ae_lock"]) else ""),
        ("ae_comp", comp if (not manual and comp not in ("", "0")) else ""),
    ]
    return "; ".join(f"setprop debug.scrcpy.{k} {v if v else chr(39) * 2}" for k, v in pairs)


def set_props(serial, cfg):
    try:
        run([find_adb(), "-s", serial, "shell", prop_command(cfg)], timeout=8)
    except Exception as exc:
        ST.log(f"[错误] 下发参数失败 {serial}: {exc}")


_prop_pending: dict[str, dict] = {}
_prop_busy: set[str] = set()


def push_props(serial, cfg):
    with ST.lock:
        _prop_pending[serial] = cfg
        if serial in _prop_busy:
            return
        _prop_busy.add(serial)

    def worker():
        while True:
            with ST.lock:
                c = _prop_pending.pop(serial, None)
                if c is None:
                    _prop_busy.discard(serial)
                    return
            set_props(serial, c)

    threading.Thread(target=worker, daemon=True).start()


def probe(serial):
    with ST.lock:
        if serial in ST.probing:
            return
        ST.probing.add(serial)

    def worker():
        try:
            res = run([find_scrcpy(), "-s", serial, "--list-camera-sizes"], timeout=25, env=build_subprocess_env())
            cams = parse_camera_list((res.stdout or "") + "\n" + (res.stderr or ""))
            if cams:
                with ST.lock:
                    ST.cameras[serial] = cams
                desc = "，".join(f"#{c['id']} {c['facing']} {len(c['sizes'])}档分辨率" for c in cams)
                ST.log(f"[能力] {serial}: {desc}")
            else:
                ST.log(f"[能力] {serial} 未读取到摄像头列表（需要 Android 12+）")
        except Exception as exc:
            ST.log(f"[错误] 读取摄像头能力失败 {serial}: {exc}")
        finally:
            with ST.lock:
                ST.probing.discard(serial)

    threading.Thread(target=worker, daemon=True).start()


def device_loop():
    adb_exe = find_adb()
    while True:
        try:
            devs = parse_adb_devices(run([adb_exe, "devices", "-l"], timeout=8).stdout)
            with ST.lock:
                old = {d["serial"]: d["state"] for d in ST.devices}
                ST.devices = devs
            new = {d["serial"]: d for d in devs}
            for s, d in new.items():
                if old.get(s) != d["state"]:
                    ST.log(f"[设备] {d['display_name']} ({s}) -> {d['state']}")
                if d["state"] == "device" and s not in ST.cameras and not ST.running(s):
                    probe(s)
            for s in old:
                if s not in new:
                    ST.log(f"[设备] {s} 已断开")
        except Exception as exc:
            ST.log(f"[错误] adb devices: {exc}")
        time.sleep(2)


def reader(serial, proc):
    for raw in proc.stdout:
        line = raw.rstrip()
        fps = parse_fps_line(line)
        if fps is not None:
            with ST.lock:
                ST.fps[serial] = fps
                ST.hist.setdefault(serial, deque(maxlen=60)).append(fps)
            if "skipped" not in line:
                continue
        ST.log(f"[{serial[-4:]}] {line}")
    code = proc.wait()
    with ST.lock:
        ST.fps.pop(serial, None)
    ST.log(f"[退出] {serial} 已停止 (exit={code})")


def start(serial, cfg):
    if ST.running(serial):
        return False, "该设备已在运行"
    if not find_server_path().exists():
        return False, "缺少 scrcpy-server-custom"
    cfg = normalize(cfg)
    save_preset(serial, cfg)
    set_props(serial, cfg)
    cmd = [
        find_scrcpy(), "-s", serial,
        "--video-source=camera",
        f"--camera-id={cfg['camera_id']}",
        f"--camera-size={cfg['size']}",
        f"--camera-fps={cfg['fps']}",
        f"--video-bit-rate={cfg['bit_rate']}",
        f"--window-title={cfg['window_title'] or 'Phone-Cam'}",
        "--print-fps",
    ]
    audio_mode = cfg.get("audio", "none")
    if audio_mode == "mic":
        cmd.append("--audio-source=mic")
    elif audio_mode == "output":
        cmd.append("--audio-source=output")
    else:
        cmd.append("--no-audio")
    if cfg["high_speed"]:
        cmd.append("--camera-high-speed")
    if cfg["borderless"]:
        cmd.append("--window-borderless")
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=build_subprocess_env(),
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:
        return False, f"启动失败: {exc}"
    with ST.lock:
        ST.procs[serial] = proc
        ST.fps.pop(serial, None)
        ST.hist[serial] = deque(maxlen=60)
    ST.log(f"[启动] {' '.join(cmd)}")
    threading.Thread(target=reader, args=(serial, proc), daemon=True).start()
    return True, ""


def stop(serial):
    with ST.lock:
        proc = ST.procs.pop(serial, None)
        ST.fps.pop(serial, None)
    if proc and proc.poll() is None:
        try:
            run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], timeout=5)
        except Exception:
            pass
        if proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=3)
        except Exception:
            pass


def stop_all():
    for s in list(ST.procs):
        stop(s)


def state_payload(since: int) -> dict:
    with ST.lock:
        devs = []
        for d in ST.devices:
            s = d["serial"]
            devs.append({
                "serial": s,
                "name": d["display_name"],
                "model": d["model"],
                "state": d["state"],
                "running": ST.running(s),
                "fps": ST.fps.get(s),
                "hist": list(ST.hist.get(s, [])),
                "preset": ST.preset_for(d),
                "cameras": ST.cameras.get(s),
                "probing": s in ST.probing,
            })
        logs = [{"id": i, "t": t, "m": m} for (i, t, m) in ST.logs if i > since][-300:]
        return {"devices": devs, "logs": logs, "log_id": ST.log_id, "server_ok": find_server_path().exists()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            body = UI_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/favicon.ico" and ICO_FILE.exists():
            body = ICO_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/x-icon")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/icon.png" and ICON_FILE.exists():
            body = ICON_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            with ST.lock:
                ST.clients += 1
                ST.seen = True
                ST.bye_at = None
            try:
                while True:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    time.sleep(5)
            except Exception:
                pass
            finally:
                with ST.lock:
                    ST.clients = max(0, ST.clients - 1)
            return
        if u.path == "/api/state":
            try:
                since = int(parse_qs(u.query).get("since", ["0"])[0] or 0)
            except ValueError:
                since = 0
            ST.last_seen = time.time()
            ST.seen = True
            self._json(state_payload(since))
            return
        self.send_error(404)

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json({"ok": False, "msg": "bad request"}, 400)
        path = urlparse(self.path).path
        serial = data.get("serial")
        cfg = data.get("cfg") or {}

        if path == "/api/start":
            ok, msg = start(serial, cfg)
            return self._json({"ok": ok, "msg": msg})
        if path == "/api/restart":
            stop(serial)
            time.sleep(0.6)
            ok, msg = start(serial, cfg)
            return self._json({"ok": ok, "msg": msg})
        if path == "/api/stop":
            stop_all() if data.get("all") else stop(serial)
            return self._json({"ok": True})
        if path == "/api/props":
            c = normalize(cfg)
            save_preset(serial, c)
            if ST.running(serial):
                push_props(serial, c)
            return self._json({"ok": True})
        if path == "/api/preset":
            save_preset(serial, normalize(cfg))
            return self._json({"ok": True})
        if path == "/api/probe":
            with ST.lock:
                ST.cameras.pop(serial, None)
            probe(serial)
            return self._json({"ok": True})
        if path == "/api/bye":
            with ST.lock:
                ST.bye_at = time.time()
            return self._json({"ok": True})
        self._json({"ok": False, "msg": "unknown"}, 404)


def find_edge():
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return shutil.which("msedge")


def apply_window_icon(ico_path: Path):
    if sys.platform != "win32" or not ico_path.exists():
        return
    user32 = ctypes.windll.user32
    cx_big = user32.GetSystemMetrics(11)
    cx_sm = user32.GetSystemMetrics(49)
    h_big = user32.LoadImageW(None, str(ico_path), 1, cx_big, cx_big, 0x10)
    h_sm = user32.LoadImageW(None, str(ico_path), 1, cx_sm, cx_sm, 0x10)
    if not (h_big or h_sm):
        return

    found = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

    def _cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value.startswith("scrcpy-plus"):
                    found.append(hwnd)
        return True

    cb = EnumProc(_cb)
    applied_at = None
    for _ in range(50):
        found.clear()
        user32.EnumWindows(cb, 0)
        if found:
            for hwnd in found:
                if h_big:
                    user32.SendMessageW(hwnd, 0x0080, 1, h_big)
                if h_sm:
                    user32.SendMessageW(hwnd, 0x0080, 0, h_sm)
                try:
                    dark = ctypes.c_int(1)
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark)
                    )
                except Exception:
                    pass
            if applied_at is None:
                applied_at = time.time()
            elif time.time() - applied_at > 2.0:
                break
        time.sleep(0.25)


def run_edge_fallback(url: str):
    edge = find_edge()
    win = None
    if edge:
        win = subprocess.Popen(
            [
                edge,
                f"--app={url}",
                f"--user-data-dir={PROFILE_DIR}",
                "--window-size=1320,860",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-component-update",
                "--disable-background-networking",
                "--disable-sync",
                "--disable-extensions",
                "--disable-default-apps",
                "--no-pings",
                "--disk-cache-size=1048576",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-features=Translate,msEdgeSidebarV2,OptimizationGuideModelDownloading,OptimizationHints",
            ],
            creationflags=CREATE_NO_WINDOW,
        )
        threading.Thread(target=apply_window_icon, args=(ICO_FILE,), daemon=True).start()
    else:
        webbrowser.open(url)

    started = time.time()
    while True:
        time.sleep(1.5)
        with ST.lock:
            clients = ST.clients
            bye_at = ST.bye_at
            seen = ST.seen
            idle = time.time() - ST.last_seen
        if clients > 0:
            continue
        if bye_at is not None and (time.time() - bye_at) > 2.0:
            break
        if win is not None and win.poll() is not None and idle > 15:
            break
        if seen and idle > 120:
            break
        if not seen and time.time() - started > 90:
            break


def main():
    ST.log("[启动] scrcpy-plus 控制台已就绪")
    threading.Thread(target=device_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"

    used_webview = False
    try:
        import webview

        w = webview.create_window(
            "scrcpy-plus",
            url,
            width=1320,
            height=860,
            min_size=(900, 620),
            background_color="#111317",
        )

        def _on_shown():
            threading.Thread(target=apply_window_icon, args=(ICO_FILE,), daemon=True).start()

        def _on_closed():
            stop_all()
            os._exit(0)

        w.events.shown += _on_shown
        w.events.closed += _on_closed
        used_webview = True
        webview.start(gui="edgechromium")
    except Exception as exc:
        prefix = "WebView2 启动失败" if used_webview else "pywebview 不可用"
        ST.log(f"[窗口] {prefix}，回退浏览器模式: {exc}")
        run_edge_fallback(url)

    stop_all()
    os._exit(0)


if __name__ == "__main__":
    main()
