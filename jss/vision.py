"""Vision investigation: settle the flagged lines by looking at the video.

The bilingual pass can only reason about text. When a line hinges on something
physical — which move landed, who took the bump, whether the ball left the
park, whether the shot beat the keeper — a frame answers it in one call.

Default model is **Qwen2.5-VL** (`qwen2.5vl:7b` on Ollama): it reads Japanese
signage and understands sports action far better than the LLaVA-era models that
this pipeline used to ship with.
"""

from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any, Sequence

import requests

from .config import Settings, get_secret, provider_config
from .llm import LLMClient, LLMError, parse_json_loose
from .proc import Cancelled, LogBus, StepFailed, extract_frame
from .subtitles import Cue, flatten

VISION_JSON_SCHEMA_HINT = (
    '{"identified": "<what is happening in the frame, one sentence>", '
    '"corrected_translation": "<the English subtitle line, or null if the current one is already right>", '
    '"confidence": 0.0, '
    '"explanation": "<why the visual decides it>"}'
)


def _b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _ollama_host() -> str:
    host = (os.environ.get("OLLAMA_HOST") or "http://localhost:11434").strip()
    host = host.rstrip("/")
    if host.endswith("/v1"):
        host = host[: -len("/v1")]
    if not host.startswith("http"):
        host = "http://" + host
    return host


def check_ollama(model: str) -> tuple[bool, str]:
    """Return (ok, message). Cheap enough to call from the GUI status panel."""
    try:
        resp = requests.get(f"{_ollama_host()}/api/tags", timeout=3)
    except requests.RequestException:
        return False, (
            "Ollama is not reachable. Install it from https://ollama.com/download, "
            "then run: ollama pull qwen2.5vl:7b"
        )
    if resp.status_code != 200:
        return False, f"Ollama answered HTTP {resp.status_code}."
    try:
        tags = [m.get("name", "") for m in resp.json().get("models", [])]
    except ValueError:
        tags = []
    base = model.split(":")[0]
    if tags and not any(t == model or t.split(":")[0] == base for t in tags):
        have = ", ".join(tags[:6]) or "none"
        return False, (
            f"Model '{model}' is not pulled. Run: ollama pull {model}\n"
            f"Installed: {have}"
        )
    return True, f"Ollama ready ({model})."


class VisionClient:
    def __init__(self, settings: Settings, log: LogBus) -> None:
        self.settings = settings
        self.log = log
        self.provider = (settings.vision_provider or "off").lower()
        self.model = settings.vision_model or "qwen2.5vl:7b"

    # -- provider dispatch -------------------------------------------------
    def describe(self, prompt: str, images: Sequence[Path]) -> dict:
        if self.provider == "ollama":
            return self._ollama(prompt, images)
        if self.provider in ("openai", "openrouter", "deepseek", "gemini", "custom"):
            return self._openai_compat(prompt, images)
        raise StepFailed(
            "Vision pass is enabled but no vision provider is configured "
            "(set it to Ollama locally or to an OpenAI-compatible vision model)."
        )

    def _ollama(self, prompt: str, images: Sequence[Path]) -> dict:
        payload = {
            "model": self.model,
            "prompt": prompt,
            "images": [_b64(p) for p in images],
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.1, "num_predict": 400},
        }
        try:
            resp = requests.post(
                f"{_ollama_host()}/api/generate",
                json=payload,
                timeout=300,
            )
        except requests.RequestException as exc:
            raise StepFailed(f"Ollama request failed: {exc}") from exc
        if resp.status_code == 404:
            raise StepFailed(f"Ollama model '{self.model}' not found. Run: ollama pull {self.model}")
        if resp.status_code != 200:
            raise StepFailed(f"Ollama HTTP {resp.status_code}: {resp.text[:200]}")
        body = resp.json().get("response", "")
        return parse_json_loose(body) if body.strip() else {}

    def _openai_compat(self, prompt: str, images: Sequence[Path]) -> dict:
        cfg = provider_config(self.settings)
        client = LLMClient(
            base_url=cfg["base_url"],
            model=cfg["model"],
            api_key=cfg["api_key"],
            on_retry=lambda m: self.log.warn(m),
        )
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for image in images:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{_b64(image)}", "detail": "auto"},
                }
            )
        result = client.chat(
            [
                {"role": "system", "content": "You are a sports video analyst and subtitle editor. Answer with JSON only."},
                {"role": "user", "content": content},
            ],
            temperature=0.1,
            json_mode=True,
        )
        return parse_json_loose(result.text)


def _build_prompt(
    mode: dict[str, Any],
    jp: str,
    current_en: str,
    reason: str,
    candidates: Sequence[str],
    cue_time: str,
) -> str:
    hints = mode.get("vision", {}).get("hints", [])
    parts = [
        "You are a professional sports analyst and Japanese-to-English subtitle editor.",
        "",
        f"Video timestamp: {cue_time}",
        f"Japanese commentary (source of truth): {jp}",
        f"Current English subtitle: {current_en or '(none yet)'}",
        f"Why this line was flagged: {reason or 'needs visual confirmation'}",
    ]
    if candidates:
        parts.append("Candidate readings: " + " / ".join(candidates))
    parts.append("")
    parts.append("Look at the attached frames from this exact moment and decide what is actually happening.")
    if hints:
        parts.append("What to look for:")
        parts.extend(f"- {h}" for h in hints)
    parts.append("")
    parts.append(
        "Rules: if the current English is already accurate, set corrected_translation to null. "
        "Never guess a name you cannot read or infer. Keep the corrected line short enough for "
        "a two-line subtitle (under 84 characters)."
    )
    parts.append("")
    parts.append("Answer with JSON only, matching this shape:")
    parts.append(VISION_JSON_SCHEMA_HINT)
    return "\n".join(parts)


def _fmt_time(ms: int) -> str:
    h, rem = divmod(max(0, ms), 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{milli:03d}"


def investigate(
    video: Path,
    ambiguities: Sequence[dict],
    cues: Sequence[Cue],
    settings: Settings,
    mode: dict[str, Any],
    log: LogBus,
    work_dir: Path,
    cancel=None,
    progress=None,
) -> list[dict]:
    client = VisionClient(settings, log)
    if client.provider == "ollama":
        ok, msg = check_ollama(client.model)
        if not ok:
            raise StepFailed(msg)

    frames_dir = work_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    by_index = {c.index: c for c in cues}

    todo = [a for a in ambiguities if not a.get("resolved")][: max(1, settings.vision_max_checks)]
    if not todo:
        log.ok("No flagged lines to investigate.")
        return []

    log.info(f"Investigating {len(todo)} flagged line(s) with {client.provider}/{client.model}")
    report: list[dict] = []

    for n, item in enumerate(todo, start=1):
        if cancel is not None and cancel.is_set():
            raise Cancelled("Cancelled by user.")
        index = int(item.get("index") or 0)
        ts = int(item.get("timestamp_ms") or (by_index.get(index).start if by_index.get(index) else 0))
        cue = by_index.get(index)
        jp = item.get("jp") or (cue.meta.get("jp", "") if cue else "")
        current_en = flatten(cue.text) if cue else str(item.get("en_current") or "")

        # Two frames: the cue start and slightly later, to catch the follow-through.
        span = (cue.duration if cue else 1200) or 1200
        offsets = [min(200, max(0, span // 3)), min(800, max(300, span - 100))]
        frame_paths: list[Path] = []
        for k, off in enumerate(offsets):
            frame = frames_dir / f"line{index:05d}_{k}.jpg"
            if not frame.exists():
                extract_frame(video, ts + off, frame, log=None)
            if frame.exists() and frame.stat().st_size > 0:
                frame_paths.append(frame)
        if not frame_paths:
            log.warn(f"Line {index}: could not extract a frame, skipping.")
            continue

        prompt = _build_prompt(
            mode,
            jp,
            current_en,
            str(item.get("reason", "")),
            item.get("candidates") or [],
            _fmt_time(ts),
        )
        log.info(f"[{n}/{len(todo)}] line {index} @ {_fmt_time(ts)} — {jp[:40]}")
        try:
            answer = client.describe(prompt, frame_paths)
        except (StepFailed, LLMError) as exc:
            log.warn(f"Line {index}: vision call failed ({exc})")
            answer = {}

        corrected = answer.get("corrected_translation")
        if isinstance(corrected, str) and corrected.strip().lower() in ("null", "none", ""):
            corrected = None
        try:
            confidence = float(answer.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0

        entry = {
            "index": index,
            "timestamp_ms": ts,
            "timestamp": _fmt_time(ts),
            "jp": jp,
            "current_en": current_en,
            "identified": str(answer.get("identified", "")),
            "corrected_en": str(corrected).strip() if corrected else "",
            "confidence": round(max(0.0, min(1.0, confidence)), 2),
            "explanation": str(answer.get("explanation", "")),
            "frames": [str(p.name) for p in frame_paths],
            "source": item.get("detected_by", "llm"),
        }
        report.append(entry)
        if entry["corrected_en"]:
            log.ok(f"    → {entry['corrected_en']}  (confidence {entry['confidence']:.2f})")
        else:
            log.ok("    → current line confirmed correct")
        if progress:
            progress(n, len(todo))

    out = work_dir / "vision_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    log.ok(f"Vision report written to {out.name} ({len(report)} entries)")
    return report


# ---------------------------------------------------------------------------
# Applying corrections
# ---------------------------------------------------------------------------


def apply_corrections(
    cues: Sequence[Cue],
    report: Sequence[dict],
    *,
    min_confidence: float = 0.6,
    only_uncertain: bool = True,
) -> tuple[list[Cue], int, list[dict]]:
    """Write confirmed corrections back into the subtitle track."""
    by_index = {}
    skipped = []
    for entry in report:
        corrected = (entry.get("corrected_en") or "").strip()
        if not corrected:
            continue
        if float(entry.get("confidence") or 0) < min_confidence:
            skipped.append({"index": entry.get("index"), "reason": "low confidence"})
            continue
        if only_uncertain and not entry.get("identified"):
            skipped.append({"index": entry.get("index"), "reason": "no visual identification"})
            continue
        by_index[int(entry.get("index") or 0)] = corrected

    applied = 0
    out: list[Cue] = []
    for cue in cues:
        new_text = by_index.get(cue.index)
        if new_text and new_text != flatten(cue.text):
            meta = dict(cue.meta)
            meta["vision_corrected"] = True
            meta["previous_en"] = flatten(cue.text)
            out.append(Cue(cue.start, cue.end, new_text, "vision", meta))
            applied += 1
        else:
            out.append(cue)
    return out, applied, skipped


def parse_time_to_ms(value: str) -> int:
    """Parse '1:23.4' or '00:01:23,400' typed into the GUI."""
    value = value.strip()
    if not value:
        raise ValueError("empty time")
    m = re.match(r"^(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?$", value)
    if not m:
        m2 = re.match(r"^(\d+)(?:\.(\d+))?$", value)
        if not m2:
            raise ValueError(f"Cannot parse time {value!r}")
        secs = float(value)
        return int(secs * 1000)
    h = int(m.group(1) or 0)
    mi = int(m.group(2))
    s = int(m.group(3))
    frac = m.group(4) or "0"
    ms = int(frac.ljust(3, "0")[:3])
    return ((h * 60 + mi) * 60 + s) * 1000 + ms