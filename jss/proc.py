"""Process / ffmpeg helpers and the log bus shared by CLI and GUI."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

IS_WINDOWS = os.name == "nt"

# Media extensions the pipeline accepts as input.
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".m4v", ".ts", ".m2ts", ".webm", ".avi", ".wmv", ".flv"}
AUDIO_EXTS = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
SUB_EXTS = {".srt", ".vtt", ".ass", ".ssa"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS


class Cancelled(Exception):
    """Raised when the user cancels a run."""


class StepFailed(Exception):
    """Raised when a pipeline step fails; message is user-facing."""


# ---------------------------------------------------------------------------
# Log bus
# ---------------------------------------------------------------------------


@dataclass
class LogRecord:
    ts: float
    level: str
    text: str


class LogBus:
    """Thread-safe log sink that both the console and the GUI read from."""

    def __init__(self, echo: bool = True) -> None:
        self._records: list[LogRecord] = []
        self._lock = threading.Lock()
        self.echo = echo
        self._sinks: list[Callable[[LogRecord], None]] = []

    # -- writing -----------------------------------------------------------
    def add(self, level: str, text: str) -> None:
        rec = LogRecord(time.time(), level, text)
        with self._lock:
            self._records.append(rec)
        if self.echo:
            prefix = {"info": "", "ok": "  ", "warn": "! ", "error": "!! ", "step": "\n== "}[
                level
            ] if level in {"info", "ok", "warn", "error", "step"} else ""
            stream = sys.stderr if level in ("warn", "error") else sys.stdout
            try:
                print(f"{prefix}{text}", file=stream, flush=True)
            except UnicodeEncodeError:
                print(f"{prefix}{text.encode('ascii', 'replace').decode()}", file=stream, flush=True)
        for sink in list(self._sinks):
            try:
                sink(rec)
            except Exception:  # a broken sink must never kill the run
                pass

    def info(self, text: str) -> None:
        self.add("info", text)

    def ok(self, text: str) -> None:
        self.add("ok", text)

    def warn(self, text: str) -> None:
        self.add("warn", text)

    def error(self, text: str) -> None:
        self.add("error", text)

    def step(self, text: str) -> None:
        self.add("step", text)

    # -- reading (GUI polling) --------------------------------------------
    def since(self, cursor: int) -> tuple[list[dict], int]:
        with self._lock:
            chunk = self._records[cursor:]
            payload = [{"ts": r.ts, "level": r.level, "text": r.text} for r in chunk]
            return payload, len(self._records)

    def tail(self, n: int = 400) -> list[str]:
        with self._lock:
            return [r.text for r in self._records[-n:]]

    def subscribe(self, fn: Callable[[LogRecord], None]) -> None:
        self._sinks.append(fn)


# ---------------------------------------------------------------------------
# Environment discovery
# ---------------------------------------------------------------------------


def find_tool(name: str) -> str | None:
    """Locate an executable on PATH (adds .exe on Windows)."""
    found = shutil.which(name)
    if found:
        return found
    if IS_WINDOWS:
        for ext in (".exe", ".cmd", ".bat"):
            found = shutil.which(name + ext)
            if found:
                return found
    return None


def tool_version(name: str, args: Sequence[str] = ("-version",)) -> str | None:
    exe = find_tool(name)
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            creationflags=_no_window(),
        )
        first = (proc.stdout or proc.stderr or "").strip().splitlines()
        return first[0] if first else ""
    except (OSError, subprocess.SubprocessError):
        return None


def _no_window() -> int:
    return 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW


# ---------------------------------------------------------------------------
# Command runner
# ---------------------------------------------------------------------------


def run(
    cmd: Sequence[str],
    log: LogBus | None = None,
    *,
    cwd: str | Path | None = None,
    timeout: float | None = None,
    check: bool = True,
    on_line: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """Run a command, streaming stdout/stderr line-by-line to the log."""
    pretty = " ".join(str(c) for c in cmd)
    if log:
        log.info(f"$ {pretty}")
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    try:
        proc = subprocess.Popen(
            [str(c) for c in cmd],
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=full_env,
            creationflags=_no_window(),
        )
    except FileNotFoundError as exc:
        raise StepFailed(
            f"Executable not found: {cmd[0]}. Install it and make sure it is on PATH."
        ) from exc

    started = time.time()
    lines: list[str] = []

    def pump() -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            if not line:
                continue
            lines.append(line)
            if log:
                log.info(line)
            if on_line:
                try:
                    on_line(line)
                except Exception:
                    pass

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()

    try:
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                _kill(proc)
                raise Cancelled("Cancelled by user.")
            if timeout and (time.time() - started) > timeout:
                _kill(proc)
                raise StepFailed(f"Timed out after {timeout:.0f}s: {pretty}")
            time.sleep(0.1)
    finally:
        reader.join(timeout=5)

    if check and proc.returncode != 0:
        tail = "\n".join(lines[-12:])
        raise StepFailed(f"Command failed (exit {proc.returncode}): {pretty}\n{tail}")
    return subprocess.CompletedProcess(cmd, proc.returncode, "\n".join(lines), "")


def _kill(proc: subprocess.Popen) -> None:
    try:
        if IS_WINDOWS:
            proc.kill()
        else:
            proc.terminate()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# ffmpeg / ffprobe
# ---------------------------------------------------------------------------


def require_ffmpeg() -> tuple[str, str]:
    ffmpeg = find_tool("ffmpeg")
    ffprobe = find_tool("ffprobe")
    if not ffmpeg or not ffprobe:
        raise StepFailed(
            "ffmpeg/ffprobe not found on PATH.\n"
            "Windows:  winget install Gyan.FFmpeg    (then reopen your terminal)\n"
            "macOS:    brew install ffmpeg\n"
            "Linux:    sudo apt install ffmpeg"
        )
    return ffmpeg, ffprobe


def probe(path: str | Path) -> dict:
    """Return {duration_ms, width, height, fps, has_audio, has_video, title}."""
    _, ffprobe = require_ffmpeg()
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_no_window(),
    )
    if proc.returncode != 0:
        raise StepFailed(
            f"ffprobe could not read {Path(path).name}: {proc.stderr.strip()[:300]}"
        )
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams", [])
    fmt = data.get("format", {})
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(fmt.get("duration") or (video or {}).get("duration") or 0)
    fps = 0.0
    if video and video.get("avg_frame_rate") not in (None, "0/0"):
        num, _, den = str(video["avg_frame_rate"]).partition("/")
        try:
            fps = float(num) / float(den or 1)
        except (ValueError, ZeroDivisionError):
            fps = 0.0
    return {
        "duration_ms": int(round(duration * 1000)),
        "width": int(video.get("width", 0)) if video else 0,
        "height": int(video.get("height", 0)) if video else 0,
        "fps": round(fps, 3),
        "has_audio": audio is not None,
        "has_video": video is not None,
        "title": fmt.get("tags", {}).get("title", ""),
        "format": fmt.get("format_name", ""),
    }


def extract_audio(
    src: str | Path,
    dst: str | Path,
    *,
    sample_rate: int = 16000,
    mono: bool = True,
    log: LogBus | None = None,
    cancel: threading.Event | None = None,
) -> Path:
    ffmpeg, _ = require_ffmpeg()
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-y",
        "-i", str(src),
        "-vn",
        "-ar", str(sample_rate),
        "-ac", "1" if mono else "2",
        "-c:a", "pcm_s16le",
        "-af", "aresample=async=1:first_pts=0",  # keep timing locked to video
        str(dst),
    ]
    run(cmd, log, cancel=cancel, timeout=60 * 60)
    if not dst.exists() or dst.stat().st_size < 1024:
        raise StepFailed(f"Audio extraction produced no usable file: {dst}")
    return dst


def extract_frame(
    video: str | Path,
    ts_ms: int,
    dst: str | Path,
    *,
    max_width: int = 1280,
    log: LogBus | None = None,
) -> Path:
    """Grab a single JPEG frame at `ts_ms`. Accurate (decodes from the keyframe)."""
    ffmpeg, _ = require_ffmpeg()
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    seconds = max(0.0, ts_ms / 1000.0)
    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-y",
        "-ss", f"{seconds:.3f}",
        "-i", str(video),
        "-frames:v", "1",
        "-vf", f"scale='min({max_width},iw)':-2",
        "-q:v", "3",
        str(dst),
    ]
    run(cmd, log, check=False)
    return dst


def burn_preview(
    video: str | Path,
    srt: str | Path,
    dst: str | Path,
    *,
    log: LogBus | None = None,
    cancel: threading.Event | None = None,
    height: int = 480,
) -> Path:
    """Render a short burned-in preview clip (first 120 s) for quick QA."""
    ffmpeg, _ = require_ffmpeg()
    srt_escaped = str(srt).replace("\\", "/").replace(":", "\\:")
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-y",
        "-t", "120",
        "-i", str(video),
        "-vf", f"scale=-2:{height},subtitles='{srt_escaped}'",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
        "-c:a", "aac", "-b:a", "96k",
        str(dst),
    ]
    run(cmd, log, cancel=cancel, check=False)
    return dst
