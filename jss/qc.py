"""Quality control: measure the output the way a broadcaster would.

Every issue is timestamped so the reviewer can jump straight to it. The report
is written as Markdown next to the subtitles and summarised in the GUI.
"""

from __future__ import annotations

from collections import Counter
from typing import Sequence

from .config import Settings
from .subtitles import Cue, display_width, flatten, has_cjk, reading_speed

SEVERITY_ORDER = {"error": 0, "warn": 1, "info": 2}


def analyze(
    cues: Sequence[Cue],
    settings: Settings,
    *,
    jp_cues: Sequence[Cue] | None = None,
    media_duration_ms: int = 0,
) -> dict:
    issues: list[dict] = []
    jp_by_index = {c.index: c.text for c in (jp_cues or [])}

    def add(level: str, code: str, cue: Cue, message: str) -> None:
        issues.append(
            {
                "level": level,
                "code": code,
                "index": cue.index,
                "start_ms": cue.start,
                "message": message,
                "text": flatten(cue.text),
            }
        )

    prev: Cue | None = None
    for cue in cues:
        text = flatten(cue.text)
        en_text = text
        if settings.bilingual and "\n" in cue.text:
            parts = cue.text.split("\n")
            en_text = parts[-1] if settings.bilingual_order == "jp_top" else parts[0]

        if not en_text.strip():
            add("error", "empty", cue, "Empty subtitle text.")
        if has_cjk(en_text):
            add("error", "untranslated", cue, "English line still contains Japanese characters.")

        lines = cue.text.split("\n")
        if len(lines) > settings.max_lines + (1 if settings.bilingual else 0):
            add("warn", "too_many_lines", cue, f"{len(lines)} display lines.")
        for line in lines:
            if display_width(line) > settings.max_chars_line:
                add(
                    "warn",
                    "line_too_long",
                    cue,
                    f"Line is {display_width(line)} chars (limit {settings.max_chars_line}).",
                )

        cps = reading_speed(en_text, cue.duration)
        if cps > settings.max_cps * 1.15:
            add("warn", "cps", cue, f"Reading speed {cps:.1f} CPS exceeds {settings.max_cps:.0f}.")
        if cue.duration < settings.min_duration_ms * 0.7:
            add("info", "too_short", cue, f"Only {cue.duration} ms on screen.")
        if cue.duration > settings.max_duration_ms * 1.3:
            add("info", "too_long", cue, f"{cue.duration} ms on screen.")

        if prev is not None:
            if cue.start < prev.end:
                add("error", "overlap", cue, f"Overlaps previous cue by {prev.end - cue.start} ms.")
            elif cue.start - prev.end < settings.min_gap_ms:
                add("info", "tight_gap", cue, f"Gap to previous cue is {cue.start - prev.end} ms.")
        prev = cue

        jp = jp_by_index.get(cue.index, "")
        if jp and flatten(cue.text).strip() == flatten(jp).strip() and has_cjk(jp):
            add("error", "not_translated", cue, "Output equals the Japanese source.")

        if media_duration_ms and cue.end > media_duration_ms + 1000:
            add("warn", "beyond_media", cue, "Cue ends after the media ends.")

    # Repeated-line detection (a common ASR hallucination loop).
    texts = [flatten(c.text) for c in cues if c.text.strip()]
    for text, count in Counter(texts).items():
        if count >= 4 and len(text) > 12:
            first = next(c for c in cues if flatten(c.text) == text)
            add("warn", "repeated", first, f'The line "{text[:40]}…" appears {count} times.')

    counts = Counter(i["level"] for i in issues)
    total_chars = sum(len(flatten(c.text)) for c in cues)
    total_time = sum(c.duration for c in cues) / 1000.0
    cps_values = [reading_speed(c.text, c.duration) for c in cues if c.text.strip()]

    summary = {
        "cues": len(cues),
        "duration_ms": max((c.end for c in cues), default=0),
        "cps_avg": round(sum(cps_values) / len(cps_values), 1) if cps_values else 0.0,
        "cps_max": round(max(cps_values), 1) if cps_values else 0.0,
        "chars": total_chars,
        "speech_seconds": round(total_time, 1),
        "errors": counts.get("error", 0),
        "warnings": counts.get("warn", 0),
        "infos": counts.get("info", 0),
        "score": _score(cues, issues, settings),
    }
    issues.sort(key=lambda i: (SEVERITY_ORDER.get(i["level"], 3), i["start_ms"]))
    return {"summary": summary, "issues": issues}


def _score(cues: Sequence[Cue], issues: Sequence[dict], settings: Settings) -> int:
    """A crude 0-100 health score, useful as a single number in the GUI."""
    if not cues:
        return 0
    per_cue = {"error": 8.0, "warn": 3.0, "info": 0.4}
    penalty = sum(per_cue.get(i["level"], 0) for i in issues)
    baseline = max(20.0, len(cues) * 0.9)
    return int(max(0, min(100, round(100 - (penalty / baseline) * 100))))


def render_markdown(report: dict, settings: Settings, title: str = "Quality report") -> str:
    s = report["summary"]
    lines = [
        f"# {title}",
        "",
        f"- **Cues:** {s['cues']}",
        f"- **Covered duration:** {s['duration_ms'] / 1000:.1f}s",
        f"- **Reading speed:** avg {s['cps_avg']} CPS / max {s['cps_max']} CPS "
        f"(limit {settings.max_cps})",
        f"- **Characters:** {s['chars']}",
        f"- **Health score:** {s['score']}/100",
        f"- **Issues:** {s['errors']} errors, {s['warnings']} warnings, {s['infos']} notes",
        "",
        "## Issues",
        "",
    ]
    if not report["issues"]:
        lines.append("Nothing to fix. Ship it.")
    else:
        lines.append("| level | # | time | code | detail |")
        lines.append("|---|---|---|---|---|")
        for issue in report["issues"][:400]:
            ms = issue["start_ms"]
            h, rem = divmod(ms, 3_600_000)
            m, rem = divmod(rem, 60_000)
            sec, milli = divmod(rem, 1000)
            stamp = f"{h:02d}:{m:02d}:{sec:02d}.{milli:03d}"
            detail = issue["message"].replace("|", "\\|")
            lines.append(
                f"| {issue['level']} | {issue['index']} | {stamp} | `{issue['code']}` | {detail} |"
            )
        if len(report["issues"]) > 400:
            lines.append("")
            lines.append(f"… {len(report['issues']) - 400} more issues omitted.")
    lines.append("")
    return "\n".join(lines)