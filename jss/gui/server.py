"""Local web GUI: a threaded HTTP server exposing the pipeline over JSON.

Deliberately stdlib-only (`http.server`). No Flask, no Gradio, nothing to
break: `python -m jss gui` opens a browser on 127.0.0.1 and that is the whole
install story.

The server binds loopback only. It will happily read any path you point it at
(that is the point — your video lives somewhere on this machine), so do not
expose the port to a network.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from ..asr import ASR_PRESETS, find_crispasr
from ..config import (
    CONFIG_FILE,
    apply_workflow,
    list_workflows,
    WORKFLOWS,
    PROVIDER_PRESETS,
    REPO_ROOT,
    Settings,
    get_secret,
    list_modes,
    load_dotenv,
    load_settings,
    mask,
    provider_config,
    save_settings,
)
from ..glossary import append_terms, lint, load_glossary_set, read_glossary, Term
from ..pipeline import Job, STEPS
from ..proc import LogBus, find_tool, probe, tool_version, VIDEO_EXTS, AUDIO_EXTS
from ..subtitles import (
    Cue,
    load_subtitles,
    ms_to_vtt,
    write_vtt,
)
from ..vision import check_ollama

WEB_DIR = Path(__file__).resolve().parent / "web"
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS
WORKFLOW_IDS = set(WORKFLOWS)
SUB_EXTS = {".srt", ".vtt", ".ass", ".ssa"}


class App:
    """Shared mutable state for one GUI session."""

    def __init__(self) -> None:
        load_dotenv()
        self.settings: Settings = load_settings()
        self.log = LogBus(echo=True)
        self.log.subscribe(self._tee)
        self._tee_buffer: list[str] = []
        self.job: Job | None = None
        self.lock = threading.Lock()
        self.server: ThreadingHTTPServer | None = None
        self.quit = False

    # -- log tee to a file so the terminal keeps a record ----------------
    def _tee(self, record) -> None:
        self._tee_buffer.append(f"{time.strftime('%H:%M:%S')} [{record.level}] {record.text}")
        if len(self._tee_buffer) > 5000:
            del self._tee_buffer[:2500]

    # -- run control ----------------------------------------------------
    def start(self, settings: Settings) -> dict:
        with self.lock:
            if self.job and self.job.is_alive():
                raise RuntimeError("A run is already in progress.")
            self.settings = settings
            save_settings(settings)
            self.job = Job(settings, self.log)
            self.job.start()
            return {"started": True}

    def cancel(self) -> dict:
        if self.job and self.job.is_alive():
            self.job.stop()
            return {"cancelling": True}
        return {"cancelling": False}


APP = App()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _json(body: Any, status: int = 200) -> tuple[int, str, bytes]:
    return status, "application/json", json.dumps(body, ensure_ascii=False).encode("utf-8")


def _err(message: str, status: int = 400) -> tuple[int, str, bytes]:
    return _json({"error": message}, status)


def _safe_path(raw: str) -> Path:
    path = Path(unquote(raw)).expanduser()
    if not path.is_absolute():
        path = (REPO_ROOT / path)
    return path.resolve()


def _media_info(path: Path) -> dict:
    info = {"path": str(path), "name": path.name, "exists": path.exists()}
    if not path.exists():
        return info
    if path.suffix.lower() in MEDIA_EXTS:
        try:
            info.update(probe(path))
        except Exception as exc:  # noqa: BLE001 - GUI must never crash on this
            info["error"] = str(exc)
    return info


def _suggest_port(preferred: int = 7860) -> int:
    import socket

    for port in range(preferred, preferred + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return 0


def _pick_file_windows(kind: str) -> str:
    if kind == "dir":
        script = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
            "$d.Description = 'Choose a folder';"
            "if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }"
        )
    else:
        filters = (
            "Media files|*.mp4;*.mkv;*.mov;*.m4v;*.ts;*.m2ts;*.webm;*.avi;*.wav;*.mp3;*.m4a;*.flac;*.ogg"
            "|Subtitles|*.srt;*.vtt;*.ass"
            "|All files|*.*"
        )
        script = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$f = New-Object System.Windows.Forms.OpenFileDialog;"
            f"$f.Filter = '{filters}';"
            "$f.Title = 'Choose your video or audio file';"
            "if ($f.ShowDialog() -eq 'OK') { $f.FileName }"
        )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            text=True,
            timeout=300,
        )
        return (proc.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _pick_file_tk(kind: str) -> str:
    try:
        import tkinter
        from tkinter import filedialog
    except Exception:
        return ""
    root = tkinter.Tk()
    root.withdraw()
    root.update()
    try:
        if kind == "dir":
            path = filedialog.askdirectory()
        else:
            path = filedialog.askopenfilename(
                title="Choose your video or audio file",
                filetypes=[
                    ("Media", " ".join(f"*{e}" for e in sorted(MEDIA_EXTS))),
                    ("Subtitles", "*.srt *.vtt *.ass"),
                    ("All files", "*.*"),
                ],
            )
    finally:
        root.destroy()
    return path or ""


def pick_path(kind: str) -> str:
    if os.name == "nt":
        picked = _pick_file_windows(kind)
        if picked:
            return picked
    return _pick_file_tk(kind)


def open_in_explorer(path: Path) -> None:
    if os.name == "nt":
        if path.is_dir():
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["explorer", "/select,", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent if path.is_file() else path)])


# ---------------------------------------------------------------------------
# Status / diagnostics
# ---------------------------------------------------------------------------

_CACHE: dict[str, tuple[float, Any]] = {}


def _cached(key: str, ttl: float, fn):
    now = time.time()
    hit = _CACHE.get(key)
    if hit and (now - hit[0]) < ttl:
        return hit[1]
    value = fn()
    _CACHE[key] = (now, value)
    return value


def status_payload() -> dict:
    def build() -> dict:
        ffmpeg = find_tool("ffmpeg")
        crispasr = find_crispasr()
        tools = {
            "python": sys.version.split()[0],
            "ffmpeg": bool(ffmpeg),
            "ffmpeg_path": ffmpeg or "",
            "ffmpeg_version": tool_version("ffmpeg") or "",
            "crispasr": bool(crispasr),
            "crispasr_path": crispasr or "",
            "crispasr_version": (tool_version("crispasr", ["--version"]) or "") if crispasr else "",
        }
        try:
            import faster_whisper  # noqa: F401

            tools["faster_whisper"] = True
        except Exception:
            tools["faster_whisper"] = False

        secrets = {}
        for name in ("deepseek", "deepl", "openai", "openrouter", "gemini"):
            value = get_secret(name)
            secrets[name] = {"set": bool(value), "masked": mask(value)}

        ollama_ok, ollama_msg = (False, "not checked")
        try:
            from ..vision import check_ollama as _ck

            ollama_ok, ollama_msg = _ck(APP.settings.vision_model or "qwen2.5vl:7b")
        except Exception as exc:  # noqa: BLE001
            ollama_msg = str(exc)

        return {
            "tools": tools,
            "secrets": secrets,
            "ollama": {"ok": ollama_ok, "message": ollama_msg},
            "ready": bool(ffmpeg and (crispasr or tools["faster_whisper"])),
        }

    return _cached("status", 4.0, build)


def modes_payload() -> list[dict]:
    modes = []
    for entry in list_modes():
        try:
            from ..config import load_mode

            full = load_mode(entry["id"])
        except Exception:
            full = {}
        modes.append(
            {
                "id": entry["id"],
                "label": entry["label"],
                "language": entry.get("language", "ja"),
                "blurb": entry["blurb"],
                "glossary": entry["glossary"],
                "timing": entry.get("timing", {}),
                "context": full.get("context", ""),
            }
        )
    return modes


def settings_for_ui() -> dict:
    settings = APP.settings
    cfg = provider_config(settings)
    data = settings.to_dict()
    data["_resolved"] = {
        "llm_base_url": cfg["base_url"],
        "llm_model": cfg["model"],
        "llm_key_set": bool(cfg["api_key"]),
        "work_dir": str(settings.resolved_work_dir()) if settings.source else "",
        "out_dir": str(settings.resolved_out_dir()) if settings.source else "",
    }
    return data


# ---------------------------------------------------------------------------
# Request handler
# ---------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    server_version = "JSS/1.0"

    # -- plumbing ------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:  # quieter console
        if "/api/job" in (args[0] if args else ""):
            return
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, content_type: str, body: bytes, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # -- routes --------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        authority = f'127.0.0.1:{self.server.server_port}'
        if self.headers.get('Host') != authority: return self._send(*_err('Local requests only', 403))
        parsed = urlparse(self.path)
        route = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        if route in ('/api/media','/api/file','/api/subs','/api/shot'):
            target = _safe_path(query.get('path',''))
            outputs = {Path(v).resolve() for v in APP.job.state.outputs.values()} if APP.job else set()
            source = APP.job.pipeline.source if APP.job else None
            if route in ('/api/media','/api/shot'):
                if target != source or target.suffix.lower() not in MEDIA_EXTS: return self._send(*_err('Not active media',403))
            elif target not in outputs: return self._send(*_err('Not a run output',403))
        if route == '/api/glossary' and query.get('path') and _safe_path(query['path']).suffix.lower() != '.csv': return self._send(*_err('Expected CSV',400))
        if route in ("/", "/index.html", "/webgui.html"):
            return self._static("index.html")
        if route == "/starthere.html":
            return self._static("starthere.html")
        if route == "/README.md":
            readme = REPO_ROOT / "README.md"
            if not readme.is_file():
                return self._send(*_err("README not found", 404))
            return self._send(HTTPStatus.OK, "text/markdown; charset=utf-8", readme.read_bytes())
        if route.startswith("/static/"):
            return self._static(route[len("/static/") :])

        try:
            if route == "/api/status":
                return self._send(*_json(status_payload()))
            if route == "/api/modes":
                return self._send(*_json(modes_payload()))
            if route == "/api/settings":
                return self._send(*_json(settings_for_ui()))
            if route == "/api/workflows":
                return self._send(*_json({"workflows": list_workflows(), "current": APP.settings.workflow}))
            if route == "/api/setup/paths":
                return self._send(*_json({
                    "project": str(REPO_ROOT),
                    "launcher": str(REPO_ROOT / "Start.cmd"),
                    "python": str(REPO_ROOT / ".venv" / "Scripts" / "python.exe"),
                }))
            if route == "/api/preflight":
                from .setup_checks import checklist
                return self._send(*_json(checklist(APP.settings)))
            if route == "/api/presets":
                return self._send(
                    *_json(
                        {
                            "asr": [
                                {
                                    "id": p.id,
                                    "label": p.label,
                                    "engine": p.engine,
                                    "backend": p.backend,
                                    "model": p.model,
                                    "quality": p.quality,
                                    "speed": p.speed,
                                    "notes": p.notes,
                                }
                                for p in ASR_PRESETS
                            ],
                            "llm": PROVIDER_PRESETS,
                            "steps": [
                                {"id": s.id, "label": s.label, "hint": s.hint} for s in STEPS
                            ],
                        }
                    )
                )
            if route == "/api/job":
                since = int(query.get("since", "0") or 0)
                logs, cursor = APP.log.since(since)
                state = APP.job.state.snapshot() if APP.job else None
                return self._send(*_json({"state": state, "logs": logs, "cursor": cursor}))
            if route == "/api/media":
                return self._media(_safe_path(query.get("path", "")))
            if route == "/api/subs":
                return self._subs(_safe_path(query.get("path", "")))
            if route == "/api/shot":
                return self._shot(_safe_path(query.get("path", "")), float(query.get("t", "0") or 0))
            if route == "/api/file":
                path = _safe_path(query.get("path", ""))
                if not path.exists() or not path.is_file():
                    return self._send(*_err("File not found", 404))
                data = path.read_bytes()
                ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                return self._send(HTTPStatus.OK, ctype, data, {"Content-Disposition": "attachment"})
            if route == "/api/glossary":
                return self._glossary_get(query.get("path", ""))
            return self._send(*_err(f"Unknown route {route}", 404))
        except Exception as exc:  # noqa: BLE001 - surface errors to the UI
            return self._send(*_err(f"{type(exc).__name__}: {exc}", 500))

    def do_POST(self) -> None:  # noqa: N802
        route = urlparse(self.path).path
        authority = f'127.0.0.1:{self.server.server_port}'
        if self.headers.get('Host') != authority or self.headers.get('Origin') not in (None, 'http://'+authority) or self.headers.get_content_type() != 'application/json': return self._send(*_err('Local JSON requests only',403))
        if not 0 < int(self.headers.get('Content-Length') or 0) <= 65536: return self._send(*_err('Invalid request length',400))
        payload = self._body()
        if route.startswith('/api/glossary/') and _safe_path(str(payload.get('path',''))).suffix.lower() != '.csv': return self._send(*_err('Expected CSV',400))
        try:
            if route == "/api/settings":
                APP.settings = Settings.from_dict(payload)
                if APP.settings.workflow in WORKFLOW_IDS and payload.get("apply_workflow"):
                    APP.settings = apply_workflow(APP.settings, APP.settings.workflow)
                save_settings(APP.settings)
                return self._send(*_json({"saved": True, "settings": settings_for_ui()}))
            if route == "/api/workflow":
                workflow_id = str(payload.get("id", ""))
                try:
                    APP.settings = apply_workflow(APP.settings, workflow_id)
                except KeyError as exc:
                    return self._send(*_err(str(exc)))
                save_settings(APP.settings)
                return self._send(*_json({"saved": True, "settings": settings_for_ui()}))
            if route == "/api/preflight":
                from .setup_checks import checklist
                settings = Settings.from_dict(payload) if payload else APP.settings
                return self._send(*_json(checklist(settings, require_source=not payload.get("skip_source"))))
            if route == "/api/setup/key":
                from .setup_checks import set_session_key
                try:
                    set_session_key(str(payload.get("provider", "")), str(payload.get("key", "")))
                except ValueError as exc:
                    return self._send(*_err(str(exc)))
                return self._send(*_json({"saved": True, "note": "Held in memory for this session only; add it to .env for next time."}))
            if route == "/api/run":
                settings = Settings.from_dict(payload.get("settings") or {})
                if not settings.source:
                    return self._send(*_err("Choose a video or audio file first."))
                if not Path(settings.source).exists():
                    return self._send(*_err(f"File not found: {settings.source}"))
                from .setup_checks import checklist
                pre = checklist(settings)
                if not pre["ok"]:
                    missing = [c["label"] + ": " + c["detail"] for c in pre["checks"] if not c["ok"]]
                    return self._send(*_json({"error": "Setup check failed — " + " | ".join(missing), "checks": pre["checks"]}, 412))
                APP.log = APP.log  # keep the same bus
                result = APP.start(settings)
                return self._send(*_json(result))
            if route == "/api/cancel":
                return self._send(*_json(APP.cancel()))
            if route == "/api/browse":
                kind = "dir" if payload.get("kind") == "dir" else "file"
                picked = pick_path(kind)
                return self._send(*_json({"path": picked}))
            if route == "/api/open":
                path = _safe_path(str(payload.get("path", "")))
                if path.exists():
                    open_in_explorer(path)
                    return self._send(*_json({"opened": str(path)}))
                return self._send(*_err("Path does not exist", 404))
            if route == "/api/probe":
                path = _safe_path(str(payload.get("path", "")))
                return self._send(*_json(_media_info(path)))
            if route == "/api/glossary/lint":
                path = _safe_path(str(payload.get("path", "")))
                terms = read_glossary(path) if path.exists() else []
                return self._send(
                    *_json({"path": str(path), "count": len(terms), "issues": lint(terms)})
                )
            if route == "/api/glossary/add":
                path = _safe_path(str(payload.get("path", "")))
                term = Term(
                    str(payload.get("source", "")).strip(),
                    str(payload.get("target", "")).strip(),
                    str(payload.get("notes", "")).strip(),
                )
                if not term.source or not term.target:
                    return self._send(*_err("Both source and target are required."))
                added = append_terms(path, [term])
                return self._send(*_json({"added": added, "path": str(path)}))
            if route == "/api/quit":
                APP.quit = True
                threading.Thread(target=_shutdown, daemon=True).start()
                return self._send(*_json({"stopping": True}))
            return self._send(*_err(f"Unknown route {route}", 404))
        except Exception as exc:  # noqa: BLE001
            return self._send(*_err(f"{type(exc).__name__}: {exc}", 500))

    # -- implementations ----------------------------------------------
    def _static(self, name: str) -> None:
        target = (WEB_DIR / name).resolve()
        if not target.is_relative_to(WEB_DIR.resolve()) or not target.is_file():
            return self._send(*_err("Not found", 404))
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".js":
            ctype = "text/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        return self._send(HTTPStatus.OK, ctype, target.read_bytes())

    def _media(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            return self._send(*_err("Media not found", 404))
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        range_header = self.headers.get("Range")
        start, end = 0, size - 1
        status = HTTPStatus.OK
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if match:
                if match.group(1):
                    start = int(match.group(1))
                if match.group(2):
                    end = min(size - 1, int(match.group(2)))
                status = HTTPStatus.PARTIAL_CONTENT
        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(262_144, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionAbortedError):
                    return
                remaining -= len(chunk)

    def _subs(self, path: Path) -> None:
        if not path.exists():
            return self._send(*_err("Subtitle file not found", 404))
        cues = load_subtitles(path)
        body = ["WEBVTT", ""]
        for i, cue in enumerate(cues, start=1):
            body += [str(i), f"{ms_to_vtt(cue.start)} --> {ms_to_vtt(cue.end)}", cue.text, ""]
        return self._send(HTTPStatus.OK, "text/vtt; charset=utf-8", "\n".join(body).encode("utf-8"))

    def _shot(self, path: Path, seconds: float) -> None:
        from ..proc import extract_frame
        import tempfile

        if not path.exists():
            return self._send(*_err("Media not found", 404))
        tmp = Path(tempfile.gettempdir()) / f"jss_shot_{int(time.time() * 1000)}.jpg"
        extract_frame(path, int(seconds * 1000), tmp, max_width=960)
        if not tmp.exists():
            return self._send(*_err("Could not extract a frame", 500))
        data = tmp.read_bytes()
        try:
            tmp.unlink()
        except OSError:
            pass
        return self._send(HTTPStatus.OK, "image/jpeg", data)

    def _glossary_get(self, raw_path: str) -> None:
        from ..config import load_mode

        if raw_path:
            path = _safe_path(raw_path)
            terms = read_glossary(path)
            return self._send(
                *_json(
                    {
                        "path": str(path),
                        "terms": [
                            {"source": t.source, "target": t.target, "notes": t.notes}
                            for t in terms
                        ],
                        "issues": lint(terms),
                    }
                )
            )
        mode = load_mode(APP.settings.mode)
        paths = [str(REPO_ROOT / p) for p in mode.get("glossary", [])]
        terms = load_glossary_set(paths)
        return self._send(
            *_json(
                {
                    "path": ", ".join(Path(p).name for p in paths),
                    "terms": [
                        {"source": t.source, "target": t.target, "notes": t.notes}
                        for t in terms
                    ],
                    "issues": [],
                }
            )
        )


def _shutdown() -> None:
    time.sleep(0.3)
    if APP.server:
        APP.server.shutdown()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def serve(port: int = 0, open_browser: bool = True, host: str = "127.0.0.1") -> int:
    if not (WEB_DIR / "index.html").exists():
        print(f"error: GUI assets missing at {WEB_DIR}", file=sys.stderr)
        return 1
    chosen = port or _suggest_port(7860)
    httpd = ThreadingHTTPServer((host, chosen), Handler)
    httpd.daemon_threads = True
    APP.server = httpd
    url = f"http://{host}:{chosen}"
    print(f"Start Here  → {url}/starthere.html")
    print(f"Workspace   → {url}/webgui.html")
    print("Press Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url + "/starthere.html")).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        httpd.server_close()
    return 0
