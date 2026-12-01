"""Timing and layout engine — the step that makes subtitles *readable*.

Rules encoded here (they are the ones broadcasters actually check):

* two lines maximum, and never more than `max_chars_line` per line
* reading speed ceiling (`max_cps`, characters per second)
* minimum on-screen duration, plus a minimum gap between cues
* never let a cue run into the next one
* English needs ~15% more time than Japanese for the same content
* a cue too long for its slot is split at a sentence or clause boundary and
  the time is divided in proportion to the characters on each side
* a fragment too short to read is merged into its neighbour

Everything is deterministic, so re-running produces byte-identical output.
"""

from __future__ import annotations

import math
from typing import Sequence

from .config import Settings
from .subtitles import (
    Cue,
    display_width,
    flatten,
    has_cjk,
    reading_speed,
    wrap_lines,
)


# ---------------------------------------------------------------------------
# Splitting / merging
# ---------------------------------------------------------------------------

_BREAK_HINTS = ("。", "、", "！", "？", ". ", "! ", "? ", ", ", "; ", " — ", " - ")


def _best_split(text: str, target: int) -> int:
    """Index to cut at, preferring punctuation then whitespace near `target`."""
    if not text:
        return 0
    best = -1
    best_delta = 1e9
    for hint in _BREAK_HINTS:
        start = 0
        while True:
            pos = text.find(hint, start)
            if pos == -1:
                break
            cut = pos + len(hint)
            delta = abs(cut - target)
            if delta < best_delta:
                best, best_delta = cut, delta
            start = pos + 1
    if best != -1 and 0 < best < len(text):
        return best
    space = text.rfind(" ", 0, target) if " " in text else -1
    if space > 0:
        return space
    return max(1, min(len(text) - 1, target))


def _split_cue(cue: Cue, settings: Settings, max_pieces: int = 4) -> list[Cue]:
    """Split a cue whose text cannot fit in one cue's worth of lines."""
    limit = settings.max_chars_line * settings.max_lines
    text = flatten(cue.text)
    if display_width(text) <= limit:
        return [cue]

    pieces_text: list[str] = [text]
    while len(pieces_text) < max_pieces and any(
        display_width(p) > limit for p in pieces_text
    ):
        idx = next(i for i, p in enumerate(pieces_text) if display_width(p) > limit)
        chunk = pieces_text[idx]
        target = len(chunk) // 2
        cut = _best_split(chunk, target)
        left, right = chunk[:cut].strip(), chunk[cut:].strip()
        if not left or not right:
            break
        pieces_text[idx : idx + 1] = [left, right]

    if len(pieces_text) == 1:
        return [cue]

    # Allocate time in proportion to characters, keeping the minimum duration.
    total_chars = sum(len(p) for p in pieces_text) or 1
    span = max(1, cue.duration)
    out: list[Cue] = []
    cursor = cue.start
    for i, piece in enumerate(pieces_text):
        share = len(piece) / total_chars
        dur = int(span * share)
        if i == len(pieces_text) - 1:
            end = cue.end
        else:
            dur = max(dur, min(int(settings.min_duration_ms), span))
            end = min(cue.end, cursor + dur)
        out.append(
            Cue(
                start=cursor,
                end=max(cursor + 200, end),
                text=piece,
                index=cue.index,
                source=cue.source,
                meta=dict(cue.meta),
            )
        )
        cursor = out[-1].end
    return out


def split_overlong(cues: Sequence[Cue], settings: Settings) -> list[Cue]:
    out: list[Cue] = []
    for cue in cues:
        out.extend(_split_cue(cue, settings))
    return out


def merge_fragments(cues: Sequence[Cue], settings: Settings) -> list[Cue]:
    """Merge cues that are too short to register with the following cue."""
    if not cues:
        return []
    limit = settings.max_chars_line * settings.max_lines
    out: list[Cue] = []
    i = 0
    while i < len(cues):
        cue = cues[i]
        nxt = cues[i + 1] if i + 1 < len(cues) else None
        too_short = (
            display_width(cue.text) < settings.min_cue_chars
            or cue.duration < settings.min_duration_ms
        )
        can_merge = (
            nxt is not None
            and too_short
            and (nxt.start - cue.end) <= 400
            and display_width(cue.text) + 1 + display_width(nxt.text) <= limit
            and not cue.text.rstrip().endswith(("…", "---"))
        )
        if can_merge:
            merged = flatten(cue.text) + " " + flatten(nxt.text)
            out.append(
                Cue(
                    start=cue.start,
                    end=nxt.end,
                    text=merged.strip(),
                    index=cue.index,
                    source=cue.source,
                    meta={**cue.meta, "merged_from": cue.meta.get("merged_from", 1) + 1},
                )
            )
            i += 2
            continue
        out.append(cue)
        i += 1
    return out


# ---------------------------------------------------------------------------
# Duration model
# ---------------------------------------------------------------------------


def _char_count(text: str) -> int:
    flat = flatten(text)
    return len(flat.replace(" ", "")) if has_cjk(flat) else len(flat)


def target_duration(text: str, original: int, settings: Settings) -> int:
    """How long this cue *should* be visible."""
    chars = _char_count(text)
    read_time = (chars / max(1.0, settings.max_cps)) * 1000.0
    wanted = max(
        settings.min_duration_ms,
        read_time,
        original * max(0.5, settings.extend_factor),
    )
    return int(min(wanted, settings.max_duration_ms))


def retime(cues: Sequence[Cue], settings: Settings) -> list[Cue]:
    """Apply the duration model without ever creating an overlap."""
    out: list[Cue] = []
    for i, cue in enumerate(cues):
        next_start = cues[i + 1].start if i + 1 < len(cues) else None
        wanted_end = cue.start + target_duration(cue.text, cue.duration, settings)
        if next_start is not None:
            hard_ceiling = next_start - settings.min_gap_ms
            if hard_ceiling > cue.start:
                wanted_end = min(wanted_end, hard_ceiling)
            else:
                wanted_end = min(wanted_end, next_start)
        # Never shrink below the minimum when there is room to grow.
        end = max(wanted_end, cue.start + min(settings.min_duration_ms, max(200, cue.duration)))
        if next_start is not None:
            end = min(end, max(cue.start + 200, next_start - settings.min_gap_ms))
        out.append(Cue(cue.start, int(end), cue.text, source=cue.source, meta=dict(cue.meta)))
    return out


def enforce_gaps(cues: Sequence[Cue], settings: Settings) -> list[Cue]:
    """Push cue starts later when the previous cue eats into the gap."""
    out: list[Cue] = []
    prev_end = -10_000
    for cue in cues:
        start = cue.start
        if start < prev_end + settings.min_gap_ms:
            start = prev_end + settings.min_gap_ms
        end = max(start + 200, cue.end)
        out.append(Cue(start, end, cue.text, source=cue.source, meta=dict(cue.meta)))
        prev_end = out[-1].end
    return out


def snap_to_frames(cues: Sequence[Cue], fps: float) -> list[Cue]:
    if fps <= 0:
        return list(cues)
    frame = 1000.0 / fps
    out: list[Cue] = []
    for cue in cues:
        start = int(round(cue.start / frame) * frame)
        end = int(round(cue.end / frame) * frame)
        if end <= start:
            end = start + int(frame)
        out.append(Cue(start, end, cue.text, source=cue.source, meta=dict(cue.meta)))
    return out


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------


def layout(
    cues: Sequence[Cue],
    settings: Settings,
    jp_cues: Sequence[Cue] | None = None,
) -> list[Cue]:
    """Apply line wrapping (and optional bilingual stacking)."""
    out: list[Cue] = []
    jp_map: dict[int, str] = {}
    if jp_cues:
        for cue in jp_cues:
            jp_map[cue.index] = cue.text

    for cue in cues:
        lines = wrap_lines(
            cue.text,
            max_chars=settings.max_chars_line,
            max_lines=settings.max_lines,
        )
        if settings.bilingual:
            jp_text = flatten(
                cue.meta.get("jp", "")
                or cue.meta.get("raw", "")
                or jp_map.get(cue.index, "")
            )
            if jp_text:
                jp_lines = wrap_lines(
                    jp_text,
                    max_chars=settings.max_chars_line,
                    max_lines=1,
                )
                if settings.bilingual_order in ("src_top", "jp_top"):
                    lines = jp_lines + lines
                else:
                    lines = lines + jp_lines
        out.append(
            Cue(
                cue.start,
                cue.end,
                "\n".join(lines),
                index=cue.index,
                source=cue.source,
                meta=dict(cue.meta),
            )
        )
    return out


# ---------------------------------------------------------------------------
# Full pass
# ---------------------------------------------------------------------------


def post_edit(
    cues: Sequence[Cue],
    settings: Settings,
    jp_cues: Sequence[Cue] | None = None,
    fps: float = 0.0,
) -> tuple[list[Cue], dict]:
    """Split → merge → retime → gaps → snap → wrap. Returns cues + stats."""
    if not cues:
        return [], {"cues": 0}

    original_count = len(cues)
    working = split_overlong(cues, settings)
    split_count = len(working)
    working = merge_fragments(working, settings)
    merged_count = len(working)
    working = retime(working, settings)
    working = enforce_gaps(working, settings)
    if settings.snap_frame and settings.snap_frame > 0:
        working = snap_to_frames(working, settings.snap_frame)
    elif fps > 0:
        working = snap_to_frames(working, fps)
    working = layout(working, settings, jp_cues)

    for i, cue in enumerate(working, start=1):
        cue.index = i

    cps_values = [
        reading_speed(cue.text.split("\n")[-1] if settings.bilingual else cue.text, cue.duration)
        for cue in working
        if cue.text.strip()
    ]
    stats = {
        "cues_in": original_count,
        "cues_after_split": split_count,
        "cues_after_merge": merged_count,
        "cues_out": len(working),
        "max_cps": round(max(cps_values), 1) if cps_values else 0.0,
        "avg_cps": round(sum(cps_values) / len(cps_values), 1) if cps_values else 0.0,
        "text": " ".join(flatten(c.text) for c in working),
    }
    return working, stats