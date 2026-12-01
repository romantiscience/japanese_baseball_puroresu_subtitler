"""Subtitle model, SRT/VTT/ASS reading and writing, and text-layout helpers.

Deliberately dependency-free: the whole pipeline only needs `requests` on top of
the standard library, so nothing here can break on a pysubs2 version bump.

Time is always stored as integer milliseconds.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

_TS_RE = re.compile(
    r"(?P<h>\d{1,3}):(?P<m>\d{1,2}):(?P<s>\d{1,2})[,.](?P<f>\d{1,3})"
)
_TS_SHORT_RE = re.compile(r"(?P<m>\d{1,3}):(?P<s>\d{1,2})[,.](?P<f>\d{1,3})")


def ms_to_srt(ms: int) -> str:
    ms = max(0, int(round(ms)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def ms_to_vtt(ms: int) -> str:
    return ms_to_srt(ms).replace(",", ".")


def ms_to_ass(ms: int) -> str:
    """ASS uses centiseconds: H:MM:SS.cc"""
    ms = max(0, int(round(ms)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:d}:{m:02d}:{s:02d}.{milli // 10:02d}"


def parse_ts(value: str) -> int:
    """Parse '00:01:02,500' (SRT), '00:01.500' (VTT) or '0:01:02.50' (ASS)."""
    value = value.strip()
    m = _TS_RE.search(value)
    if m:
        frac = m.group("f")
        frac = int(frac.ljust(3, "0")[:3])
        return (
            int(m.group("h")) * 3_600_000
            + int(m.group("m")) * 60_000
            + int(m.group("s")) * 1000
            + frac
        )
    m = _TS_SHORT_RE.search(value)
    if m:
        frac = int(m.group("f").ljust(3, "0")[:3])
        return int(m.group("m")) * 60_000 + int(m.group("s")) * 1000 + frac
    raise ValueError(f"Not a timestamp: {value!r}")


def fmt_duration(ms: int) -> str:
    """Human duration: 1h02m03s / 4m12s / 8.4s"""
    ms = max(0, int(ms))
    if ms >= 3_600_000:
        h, rem = divmod(ms, 3_600_000)
        m, rem = divmod(rem, 60_000)
        return f"{h}h{m:02d}m{rem // 1000:02d}s"
    if ms >= 60_000:
        m, rem = divmod(ms, 60_000)
        return f"{m}m{rem // 1000:02d}s"
    return f"{ms / 1000:.1f}s"


# ---------------------------------------------------------------------------
# Cue model
# ---------------------------------------------------------------------------


@dataclass
class Cue:
    """One subtitle event."""

    start: int
    end: int
    text: str
    index: int = 0
    #: provenance for auditing, e.g. "asr" / "deepl" / "llm" / "vision"
    source: str = ""
    #: free-form per-cue metadata (confidence, speaker, ambiguity notes ...)
    meta: dict = field(default_factory=dict)

    @property
    def duration(self) -> int:
        return max(0, self.end - self.start)

    def clean(self) -> "Cue":
        self.text = normalize_whitespace(self.text)
        return self

    def to_srt_block(self, index: int | None = None) -> str:
        head = f"{index if index is not None else self.index}"
        body = self.text.strip()
        return f"{head}\n{ms_to_srt(self.start)} --> {ms_to_srt(self.end)}\n{body}\n"


class SubtitleError(Exception):
    pass


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _strip_bom(raw: str) -> str:
    return raw.lstrip("\ufeff")


def parse_srt(raw: str) -> list[Cue]:
    """Very tolerant SRT parser (BOM, CRLF, missing indices, stray blank lines)."""
    text = _strip_bom(raw).replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n", text)
    cues: list[Cue] = []
    for block in blocks:
        lines = [ln for ln in block.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        # Locate the timestamp line (usually line 0 or 1).
        ts_at = None
        for i, ln in enumerate(lines[:3]):
            if "-->" in ln:
                ts_at = i
                break
        if ts_at is None:
            continue
        try:
            left, right = lines[ts_at].split("-->", 1)
            start = parse_ts(left)
            end = parse_ts(right)
        except ValueError:
            continue
        body = "\n".join(lines[ts_at + 1 :]).strip()
        cues.append(Cue(start=start, end=end, text=body))
    for i, cue in enumerate(cues, start=1):
        cue.index = i
    return cues


def parse_vtt(raw: str) -> list[Cue]:
    text = _strip_bom(raw).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"^WEBVTT.*?$", "", text, count=1, flags=re.MULTILINE)
    text = re.sub(r"^NOTE.*?$(?:\n(?![0-9]|$).*)*", "", text, flags=re.MULTILINE)
    # VTT cue settings ("align:start position:0%") are dropped.
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text):
        lines = [ln for ln in block.split("\n") if ln.strip() != ""]
        if not lines:
            continue
        ts_at = None
        for i, ln in enumerate(lines[:3]):
            if "-->" in ln:
                ts_at = i
                break
        if ts_at is None:
            continue
        try:
            left, right = lines[ts_at].split("-->", 1)
            right = right.strip().split(" ")[0]
            start = parse_ts(left)
            end = parse_ts(right)
        except ValueError:
            continue
        body = "\n".join(lines[ts_at + 1 :]).strip()
        body = re.sub(r"<[^>]+>", "", body)  # strip inline tags
        cues.append(Cue(start=start, end=end, text=body))
    for i, cue in enumerate(cues, start=1):
        cue.index = i
    return cues


def parse_ass(raw: str) -> list[Cue]:
    """Minimal ASS/SSA reader: pulls Dialogue lines, keeps plain text only."""
    cues: list[Cue] = []
    in_events = False
    fields: list[str] = []
    for line in _strip_bom(raw).replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if stripped.lower().startswith("[events]"):
            in_events = True
            continue
        if stripped.startswith("[") and in_events:
            in_events = False
        if not in_events:
            continue
        if stripped.lower().startswith("format:"):
            fields = [f.strip().lower() for f in stripped.split(":", 1)[1].split(",")]
            continue
        if not stripped.lower().startswith("dialogue:"):
            continue
        payload = stripped.split(":", 1)[1]
        parts = payload.split(",", max(0, len(fields) - 1)) if fields else []
        if len(parts) < 10:
            continue
        row = dict(zip(fields, parts))
        try:
            start = parse_ts(row.get("start", ""))
            end = parse_ts(row.get("end", ""))
        except ValueError:
            continue
        body = row.get("text", "")
        body = body.replace("\\N", "\n").replace("\\n", "\n")
        body = re.sub(r"\{[^}]*\}", "", body)
        cues.append(Cue(start=start, end=end, text=body.strip()))
    for i, cue in enumerate(cues, start=1):
        cue.index = i
    return cues


def load_subtitles(path: str | Path) -> list[Cue]:
    p = Path(path)
    raw = p.read_text(encoding="utf-8-sig", errors="replace")
    suffix = p.suffix.lower()
    if suffix == ".vtt":
        return parse_vtt(raw)
    if suffix in (".ass", ".ssa"):
        return parse_ass(raw)
    return parse_srt(raw)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

_ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,3,1,2,60,60,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def write_srt(cues: Sequence[Cue], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(c.to_srt_block(i) for i, c in enumerate(cues, start=1))
    p.write_text(body, encoding="utf-8", newline="\r\n")
    return p


def write_vtt(cues: Sequence[Cue], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = ["WEBVTT", ""]
    for i, c in enumerate(cues, start=1):
        lines.append(str(i))
        lines.append(f"{ms_to_vtt(c.start)} --> {ms_to_vtt(c.end)}")
        lines.append(c.text.strip())
        lines.append("")
    p.write_text("\n".join(lines), encoding="utf-8", newline="\r\n")
    return p


def write_ass(cues: Sequence[Cue], path: str | Path, font: str = "Arial") -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    out = [_ASS_HEADER.replace("Arial", font)]
    for c in cues:
        text = c.text.replace("\n", "\\N")
        out.append(
            f"Dialogue: 0,{ms_to_ass(c.start)},{ms_to_ass(c.end)},Default,,0,0,0,,{text}"
        )
    p.write_text("\n".join(out) + "\n", encoding="utf-8-sig", newline="\r\n")
    return p


def save_subtitles(cues: Sequence[Cue], path: str | Path) -> Path:
    suffix = Path(path).suffix.lower()
    if suffix == ".vtt":
        return write_vtt(cues, path)
    if suffix in (".ass", ".ssa"):
        return write_ass(cues, path)
    return write_srt(cues, path)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def normalize_whitespace(text: str) -> str:
    """Collapse runs of spaces, trim each line, drop empty lines."""
    lines = [re.sub(r"[ \t\u3000]+", " ", ln).strip() for ln in text.split("\n")]
    lines = [ln for ln in lines if ln]
    return "\n".join(lines)


def flatten(text: str) -> str:
    """Join multi-line cue text into one line (safe for MT / LLM prompts)."""
    joined = " ".join(part.strip() for part in text.split("\n") if part.strip())
    return re.sub(r"[ \t\u3000]{2,}", " ", joined).strip()


def display_width(text: str) -> int:
    """Column width: CJK/fullwidth characters count as 2."""
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_KATAKANA_RE = re.compile(r"[\u30a0-\u30ff]")


def has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def has_kana(text: str) -> bool:
    return bool(_KANA_RE.search(text))


def cjk_ratio(text: str) -> float:
    if not text:
        return 0.0
    return len(_CJK_RE.findall(text)) / len(text)


def katakana_ratio(text: str) -> float:
    if not text:
        return 0.0
    return len(_KATAKANA_RE.findall(text)) / len(text)


#: Break candidates, best first. Each entry is (regex, keep_separator_on_left).
_BREAK_PATTERNS = [
    (re.compile(r"(?<=[.!?…])\s+"), True),
    (re.compile(r"(?<=[,;:])\s+"), True),
    (re.compile(r"(?<=[—–-])\s+"), True),
    (
        re.compile(
            r"\s+(?=(?:and|but|or|so|because|while|when|if|as|then|"
            r"which|that|who|with|without|from|into|over|after|before)\b)",
            re.IGNORECASE,
        ),
        False,
    ),
    (
        re.compile(
            r"\s+(?=(?:of|in|on|at|to|for|by|off|up|out|down|through)\b)",
            re.IGNORECASE,
        ),
        False,
    ),
]


def _split_at(text: str, pos: int) -> tuple[str, str]:
    return text[:pos].strip(), text[pos:].strip()


def wrap_lines(
    text: str,
    max_chars: int = 42,
    max_lines: int = 2,
    balance: bool = True,
) -> list[str]:
    """Wrap one cue into at most `max_lines` display lines.

    Strategy: prefer semantic break points (sentence punctuation, then clauses,
    then prepositions), score every candidate by how balanced and how close to
    the limit the halves end up, and pick the best. Falls back to a hard break
    at the nearest space to the middle.
    """
    text = flatten(text)
    if not text:
        return []
    if display_width(text) <= max_chars:
        return [text]

    best: tuple[float, list[str]] | None = None

    def consider(parts: Sequence[str]) -> None:
        nonlocal best
        if any(display_width(p) > max_chars for p in parts):
            return
        widths = [display_width(p) for p in parts]
        # Prefer balanced lines, slightly prefer filling the first line.
        spread = max(widths) - min(widths)
        score = spread + (0.0 if len(parts) <= max_lines else 100.0)
        if best is None or score < best[0]:
            best = (score, list(parts))

    for pattern, _keep in _BREAK_PATTERNS:
        for m in pattern.finditer(text):
            pos = m.start() if not m.group(0) else m.end()
            left, right = _split_at(text, pos)
            if not left or not right:
                continue
            pieces = [left]
            if display_width(right) > max_chars:
                pieces.extend(wrap_lines(right, max_chars, max_lines, balance))
            else:
                pieces.append(right)
            if len(pieces) <= max_lines:
                consider(pieces)

    # Hard fallback: split near the middle on a space.
    words = text.split(" ")
    if len(words) > 1:
        target = len(text) / 2
        acc = 0
        best_pos = None
        best_delta = 1e9
        for w in words[:-1]:
            acc += len(w) + 1
            delta = abs(acc - target)
            if delta < best_delta and acc <= max_chars * max_lines:
                best_delta = delta
                best_pos = acc
        if best_pos:
            left, right = _split_at(text, best_pos)
            if left and right and display_width(left) <= max_chars:
                consider([left, right])

    if best is not None:
        return best[1]
    # Nothing fit: hard chop into max_lines balanced chunks.
    total = len(text)
    chunk = max(1, -(-total // max_lines))
    return [text[i : i + chunk].strip() for i in range(0, total, chunk)][:max_lines]


def reading_speed(text: str, duration_ms: int) -> float:
    """Characters per second (CPS). CJK counts as 1 char per glyph."""
    if duration_ms <= 0:
        return 999.0
    chars = len(flatten(text).replace(" ", "")) if has_cjk(text) else len(flatten(text))
    return chars / (duration_ms / 1000.0)


def merge_text(parts: Iterable[str]) -> str:
    """Join cue fragments with a space unless one side is CJK."""
    out = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if not out:
            out = part
        elif has_cjk(out[-1:]) or has_cjk(part[:1]):
            out += part
        else:
            out += " " + part
    return out


def ellipsis_join(text: str) -> str:
    """Collapse a trailing '…'/'...' plus following lowercase word."""
    return re.sub(r"[.…]{2,}\s+", "… ", text).strip()
