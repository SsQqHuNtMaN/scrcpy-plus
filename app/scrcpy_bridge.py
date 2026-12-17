"""Low-latency Python screen capture and multi-touch injection bridge over scrcpy-server v3.3.1."""
from __future__ import annotations

import argparse
import os
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

ACTION_DOWN = 0
ACTION_UP = 1
ACTION_MOVE = 2

TYPE_INJECT_TOUCH_EVENT = 2
BUTTON_PRIMARY = 1

DEFAULT_SERVER_VERSION = "3.3.1"
REMOTE_SERVER_PATH = "/data/local/tmp/scrcpy-server.jar"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def find_adb() -> str:
    bundled = _base_dir() / "bin" / "adb.exe"
    if bundled.exists():
        return str(bundled)
    return shutil.which("adb") or "adb"


def find_server() -> tuple[Path, str]:
    base = _base_dir()
    for candidate in (
        base / "bin" / "scrcpy-server-v5",
        base / "scrcpy-server-v5",
    ):
        if candidate.exists():
            return candidate, "5.0.1"

    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        winget_root = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if winget_root.exists():
            matches = sorted(winget_root.glob("Genymobile.scrcpy*/**/scrcpy-server*"), reverse=True)
            for m in matches:
                if m.is_file():
                    ver_match = re.search(r"v(\d+\.\d+(?:\.\d+)?)", m.parent.name)
                    ver = ver_match.group(1) if ver_match else "5.0.1"
                    return m, ver

    for candidate in (
        base / "bin" / "scrcpy-server-custom",
        base / "scrcpy-server-custom",
        base / "bin" / "scrcpy-server",
    ):
        if candidate.exists():
            return candidate, DEFAULT_SERVER_VERSION
    return base / "bin" / "scrcpy-server-custom", DEFAULT_SERVER_VERSION


def find_ffmpeg() -> str:
    bundled = _base_dir() / "bin" / "ffmpeg.exe"
    if bundled.exists():
        return str(bundled)
    return shutil.which("ffmpeg") or "ffmpeg"


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError(f"Socket closed while reading {n} bytes (got {len(buf)})")
        buf.extend(chunk)
    return bytes(buf)


def _read_exact_stream(stream, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


class ScrcpyBridge:
    """Streams live RGB frames via scrcpy-server + ffmpeg and injects multi-touch events."""

    def __init__(
        self,
        serial: str | None = None,
        max_size: int = 800,
        fps: int = 60,
        bit_rate: int = 8_000_000,
        out_width: int | None = None,
        out_height: int | None = None,
        control: bool = True,
        server_path: str | Path | None = None,
        server_version: str | None = None,
    ) -> None:
        self.serial = serial
        self.max_size = int(max_size)
        self.fps = int(fps)
        self.bit_rate = int(bit_rate)
        self.out_width = int(out_width) if out_width else None
        self.out_height = int(out_height) if out_height else None
        self.control = control

        detected_path, detected_version = find_server()
        self.server_path = Path(server_path) if server_path else detected_path
        self.server_version = server_version or detected_version

        self.adb = find_adb()
        self.ffmpeg = find_ffmpeg()

        self.scid: str | None = None
        self.port: int | None = None
        self.device_name: str = ""
        self.codec_id: bytes = b""
        self.width: int = 0
        self.height: int = 0
        self.frame_width: int = 0
        self.frame_height: int = 0

        self._server_proc: subprocess.Popen | None = None
        self._ffmpeg_proc: subprocess.Popen | None = None
        self._video_sock: socket.socket | None = None
        self._control_sock: socket.socket | None = None
        self._ctrl_lock = threading.Lock()
        self._frame_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []

        self._latest_frame: np.ndarray | None = None
        self._frame_count: int = 0
        self._last_frame_ts: float = 0.0
        self._server_stderr_tail: list[str] = []

    def _adb_cmd(self, *args: str) -> list[str]:
        cmd = [self.adb]
        if self.serial:
            cmd.extend(["-s", self.serial])
        cmd.extend(args)
        return cmd

    def start(self, timeout: float = 8.0) -> None:
        if not self.server_path.exists():
            raise FileNotFoundError(f"scrcpy server not found: {self.server_path}")

        subprocess.run(
            self._adb_cmd("push", str(self.server_path), REMOTE_SERVER_PATH),
            check=True,
            capture_output=True,
            text=True,
            creationflags=CREATE_NO_WINDOW,
        )

        scid_int = random.randint(1, 0x7FFFFFFE)
        self.scid = f"{scid_int:08x}"
        self.port = _pick_free_port()

        subprocess.run(
            self._adb_cmd("forward", f"tcp:{self.port}", f"localabstract:scrcpy_{self.scid}"),
            check=True,
            capture_output=True,
            text=True,
            creationflags=CREATE_NO_WINDOW,
        )

        extra_opts = "send_codec_meta=true " if self.server_version.startswith("3.") else ""
        server_args = (
            f"CLASSPATH={REMOTE_SERVER_PATH} app_process / com.genymobile.scrcpy.Server "
            f"{self.server_version} "
            f"scid={self.scid} "
            f"tunnel_forward=true "
            f"audio=false "
            f"control={'true' if self.control else 'false'} "
            f"video_codec=h264 "
            f"max_size={self.max_size} "
            f"max_fps={self.fps} "
            f"video_bit_rate={self.bit_rate} "
            f"send_dummy_byte=true "
            f"send_device_meta=true "
            f"{extra_opts}"
            f"send_frame_meta=false"
        )
        self._server_proc = subprocess.Popen(
            self._adb_cmd("shell", server_args),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
        )
        t_log = threading.Thread(target=self._drain_server_output, daemon=True)
        t_log.start()
        self._threads.append(t_log)

        deadline = time.monotonic() + timeout
        last_err: Exception | None = None
        video_sock: socket.socket | None = None
        while time.monotonic() < deadline:
            if self._server_proc.poll() is not None:
                tail = "\n".join(self._server_stderr_tail[-10:])
                raise RuntimeError(f"scrcpy-server exited early ({self._server_proc.returncode}):\n{tail}")
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1.0)
            try:
                s.connect(("127.0.0.1", self.port))
                dummy = s.recv(1)
                if len(dummy) == 1:
                    video_sock = s
                    break
                s.close()
            except OSError as exc:
                last_err = exc
                s.close()
                time.sleep(0.05)

        if video_sock is None:
            tail = "\n".join(self._server_stderr_tail[-10:])
            self.close()
            raise TimeoutError(f"Timed out waiting for scrcpy-server socket: {last_err}\n{tail}")

        video_sock.settimeout(5.0)
        self._video_sock = video_sock

        if self.control:
            ctrl_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            ctrl_sock.settimeout(2.0)
            ctrl_sock.connect(("127.0.0.1", self.port))
            ctrl_sock.settimeout(None)
            ctrl_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._control_sock = ctrl_sock

        raw_name = _recv_exact(video_sock, 64)
        self.device_name = raw_name.split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        codec_meta = _recv_exact(video_sock, 12)
        self.codec_id, f1, f2 = struct.unpack(">4sII", codec_meta)
        if f1 >= 0x10000:  # scrcpy 5.x prepends 4-byte flags (e.g. 0x80000000)
            (self.height,) = struct.unpack(">I", _recv_exact(video_sock, 4))
            self.width = f2
        else:
            self.width, self.height = f1, f2
        video_sock.settimeout(None)

        self.frame_width = self.out_width or self.width
        self.frame_height = self.out_height or self.height

        ffmpeg_cmd = [
            self.ffmpeg,
            "-loglevel",
            "error",
            "-flags",
            "low_delay",
            "-probesize",
            "131072",
            "-analyzeduration",
            "0",
            "-f",
            "h264",
            "-i",
            "pipe:0",
        ]
        if self.out_width and self.out_height and (self.out_width != self.width or self.out_height != self.height):
            ffmpeg_cmd.extend(["-vf", f"scale={self.out_width}:{self.out_height}"])
        ffmpeg_cmd.extend(["-flush_packets", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])

        self._ffmpeg_proc = subprocess.Popen(
            ffmpeg_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            creationflags=CREATE_NO_WINDOW,
        )

        self._stop_event.clear()
        t_feed = threading.Thread(target=self._feed_ffmpeg, daemon=True)
        t_read = threading.Thread(target=self._read_frames, daemon=True)
        t_feed.start()
        t_read.start()
        self._threads.extend([t_feed, t_read])

    def _drain_server_output(self) -> None:
        proc = self._server_proc
        if not proc or not proc.stdout:
            return
        try:
            for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line:
                    self._server_stderr_tail.append(line)
                    if len(self._server_stderr_tail) > 50:
                        self._server_stderr_tail.pop(0)
        except Exception:
            pass

    def _feed_ffmpeg(self) -> None:
        sock = self._video_sock
        ff = self._ffmpeg_proc
        if not sock or not ff or not ff.stdin:
            return
        try:
            while not self._stop_event.is_set():
                chunk = sock.recv(65536)
                if not chunk:
                    break
                ff.stdin.write(chunk)
        except Exception:
            pass
        finally:
            try:
                ff.stdin.close()
            except Exception:
                pass

    def _read_frames(self) -> None:
        ff = self._ffmpeg_proc
        if not ff or not ff.stdout:
            return
        frame_bytes = self.frame_width * self.frame_height * 3
        try:
            while not self._stop_event.is_set():
                raw = _read_exact_stream(ff.stdout, frame_bytes)
                if raw is None:
                    break
                arr = np.frombuffer(raw, dtype=np.uint8).reshape((self.frame_height, self.frame_width, 3)).copy()
                now = time.perf_counter()
                with self._frame_lock:
                    self._latest_frame = arr
                    self._frame_count += 1
                    self._last_frame_ts = now
        except Exception:
            pass

    def get_frame(self) -> tuple[np.ndarray | None, int, float]:
        with self._frame_lock:
            frame = None if self._latest_frame is None else self._latest_frame.copy()
            return frame, self._frame_count, self._last_frame_ts

    def wait_for_frame(self, timeout: float = 3.0) -> np.ndarray | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame, count, _ = self.get_frame()
            if frame is not None and count > 0:
                return frame
            time.sleep(0.01)
        return None

    def inject_touch(
        self,
        action: int,
        pointer_id: int,
        x: int,
        y: int,
        pressure: float = 1.0,
        buttons: int = BUTTON_PRIMARY,
    ) -> None:
        if not self._control_sock:
            raise RuntimeError("Control socket is not connected")
        x_clamped = max(0, min(self.width - 1, int(x)))
        y_clamped = max(0, min(self.height - 1, int(y)))
        if action == ACTION_UP:
            pressure_u16 = 0
            action_button = BUTTON_PRIMARY
            buttons_mask = 0
        else:
            pressure_u16 = min(0xFFFF, max(0, int(pressure * 0xFFFF)))
            action_button = BUTTON_PRIMARY if action == ACTION_DOWN else 0
            buttons_mask = buttons
        payload = struct.pack(
            ">BBqiiHHHII",
            TYPE_INJECT_TOUCH_EVENT,
            action,
            int(pointer_id),
            x_clamped,
            y_clamped,
            self.width,
            self.height,
            pressure_u16,
            action_button,
            buttons_mask,
        )
        with self._ctrl_lock:
            self._control_sock.sendall(payload)

    def touch_down(self, pointer_id: int, x: int, y: int) -> None:
        self.inject_touch(ACTION_DOWN, pointer_id, x, y, pressure=1.0, buttons=BUTTON_PRIMARY)

    def touch_move(self, pointer_id: int, x: int, y: int) -> None:
        self.inject_touch(ACTION_MOVE, pointer_id, x, y, pressure=1.0, buttons=BUTTON_PRIMARY)

    def touch_up(self, pointer_id: int, x: int, y: int) -> None:
        self.inject_touch(ACTION_UP, pointer_id, x, y, pressure=0.0, buttons=0)

    def tap(self, x: int, y: int, pointer_id: int = 1, hold_ms: float = 40.0) -> None:
        self.touch_down(pointer_id, x, y)
        time.sleep(max(0.005, hold_ms / 1000.0))
        self.touch_up(pointer_id, x, y)

    def close(self) -> None:
        self._stop_event.set()
        for sock in (self._control_sock, self._video_sock):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
                try:
                    sock.close()
                except Exception:
                    pass
        self._control_sock = None
        self._video_sock = None

        if self._ffmpeg_proc is not None:
            try:
                self._ffmpeg_proc.terminate()
                self._ffmpeg_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._ffmpeg_proc.kill()
                except Exception:
                    pass
            self._ffmpeg_proc = None

        if self._server_proc is not None:
            try:
                self._server_proc.terminate()
                self._server_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._server_proc.kill()
                except Exception:
                    pass
            self._server_proc = None

        if self.port is not None:
            try:
                subprocess.run(
                    self._adb_cmd("forward", "--remove", f"tcp:{self.port}"),
                    capture_output=True,
                    creationflags=CREATE_NO_WINDOW,
                )
            except Exception:
                pass
            self.port = None

    def __enter__(self) -> "ScrcpyBridge":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _parse_wh(text: str) -> tuple[int, int]:
    w_s, h_s = text.lower().split("x", 1)
    return int(w_s), int(h_s)


def _save_png(rgb: np.ndarray, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    Image.fromarray(rgb).save(out_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="scrcpy-plus low-latency RGB capture & touch bridge probe")
    parser.add_argument("-s", "--serial", default=None, help="ADB device serial")
    parser.add_argument("--max-size", type=int, default=800, help="Max video dimension on device")
    parser.add_argument("--fps", type=int, default=60, help="Target max FPS")
    parser.add_argument("--seconds", type=float, default=3.0, help="Capture duration in seconds")
    parser.add_argument("--out-size", default=None, help="Optional output RGB resize WxH (e.g. 800x500)")
    parser.add_argument("--save-frame", default=None, help="Path to save the latest RGB frame as PNG")
    parser.add_argument("--test-tap", default=None, help="Optional X,Y coordinate to test single tap")
    parser.add_argument("--server-path", default=None, help="Optional explicit scrcpy-server path")
    parser.add_argument("--server-version", default=None, help="Optional scrcpy-server version string")
    args = parser.parse_args(argv)

    out_w, out_h = _parse_wh(args.out_size) if args.out_size else (None, None)
    bridge = ScrcpyBridge(
        serial=args.serial,
        max_size=args.max_size,
        fps=args.fps,
        out_width=out_w,
        out_height=out_h,
        server_path=args.server_path,
        server_version=args.server_version,
    )

    t0 = time.perf_counter()
    try:
        bridge.start()
        first = bridge.wait_for_frame(timeout=3.0)
        t_first = time.perf_counter() - t0
        if first is None:
            print(f"[FAIL] Connected to {bridge.device_name!r} ({bridge.width}x{bridge.height}) but received 0 frames in 3s.")
            return 1

        if args.test_tap:
            tx, ty = (int(v) for v in args.test_tap.split(",", 1))
            bridge.tap(tx, ty)
            print(f"[TOUCH] Injected tap at ({tx}, {ty})")

        t_sample_start = time.perf_counter()
        _, start_cnt, _ = bridge.get_frame()
        time.sleep(max(0.2, args.seconds))
        latest, end_cnt, _ = bridge.get_frame()
        elapsed = time.perf_counter() - t_sample_start
        delta_frames = end_cnt - start_cnt
        eff_fps = delta_frames / elapsed if elapsed > 0 else 0.0

        print(
            f"[OK] device={bridge.device_name!r} stream={bridge.width}x{bridge.height} "
            f"rgb={bridge.frame_width}x{bridge.frame_height} first_frame={t_first * 1000:.1f}ms "
            f"frames={delta_frames}/{elapsed:.2f}s ({eff_fps:.1f} fps)"
        )

        if args.save_frame and latest is not None:
            out_path = Path(args.save_frame)
            _save_png(latest, out_path)
            print(f"[SAVED] {out_path} ({out_path.stat().st_size} bytes)")
        return 0
    finally:
        bridge.close()


if __name__ == "__main__":
    raise SystemExit(main())
