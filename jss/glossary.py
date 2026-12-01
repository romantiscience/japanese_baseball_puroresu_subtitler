"""Glossary handling: loading, merging, linting, biasing and learning.

A glossary file is a CSV with a header row. Only `source` and `target` are
required; extra columns are optional:

    source,target,notes,priority

* `source`   Japanese term as it appears in the ASR output
* `target`   the English you want the subtitle to say
* `notes`    free text for humans (and for the LLM prompt, if short)
* `priority` integer; higher wins when two files disagree (default 100)

The pipeline uses the glossary in three places:
  1. ASR hotword biasing (Japanese terms fed to the recogniser).
  2. Machine-translation glossary (DeepL) or prompt injection (LLM).
  3. Post-translation repair (fixes terms the engine still mangled).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .subtitles import has_cjk, has_kana, katakana_ratio

SOURCE_ALIASES = {"source", "jp", "ja", "japanese", "src", "term", "原文"}
TARGET_ALIASES = {"target", "en", "english", "tgt", "translation", "訳", "英語"}
NOTE_ALIASES = {"notes", "note", "comment", "comment_jp", "memo", "備考"}
PRIORITY_ALIASES = {"priority", "weight", "rank"}


@dataclass
class Term:
    source: str
    target: str
    notes: str = ""
    priority: int = 100
    origin: str = ""

    def key(self) -> str:
        return normalize_term(self.source)

    def as_row(self) -> list[str]:
        return [self.source, self.target, self.notes, str(self.priority)]


def normalize_term(term: str) -> str:
    term = term.strip().lower()
    term = re.sub(r"[\s\u3000・\-_.,、。「」]", "", term)
    return term


def _pick(header: Sequence[str], aliases: set[str]) -> int | None:
    for i, name in enumerate(header):
        if name.strip().lower() in aliases:
            return i
    return None


def read_glossary(path: str | Path) -> list[Term]:
    p = Path(path)
    if not p.exists():
        return []
    raw = p.read_text(encoding="utf-8-sig", errors="replace")
    if not raw.strip():
        return []
    # Sniff the delimiter: glossary files are sometimes tab or semicolon separated.
    sample = raw[:2000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(raw), dialect))
    if not rows:
        return []

    header = rows[0]
    src_i = _pick(header, SOURCE_ALIASES)
    tgt_i = _pick(header, TARGET_ALIASES)
    has_header = src_i is not None and tgt_i is not None
    if not has_header:
        # Headerless file: assume source,target[,notes]
        src_i, tgt_i = 0, 1
        note_i, pri_i = (2 if len(header) > 2 else None), None
        data_rows = rows
    else:
        note_i = _pick(header, NOTE_ALIASES)
        pri_i = _pick(header, PRIORITY_ALIASES)
        data_rows = rows[1:]

    out: list[Term] = []
    for row in data_rows:
        if len(row) <= max(src_i, tgt_i):
            continue
        source = row[src_i].strip()
        target = row[tgt_i].strip()
        if not source or not target or source.startswith("#"):
            continue
        notes = row[note_i].strip() if note_i is not None and len(row) > note_i else ""
        try:
            priority = int(row[pri_i]) if pri_i is not None and len(row) > pri_i else 100
        except ValueError:
            priority = 100
        out.append(Term(source, target, notes, priority, origin=p.name))
    return out


def merge_glossaries(lists: Iterable[Sequence[Term]]) -> list[Term]:
    """Merge by normalised source; higher priority wins, then longer source."""
    merged: dict[str, Term] = {}
    for group in lists:
        for term in group:
            key = term.key()
            if not key:
                continue
            prev = merged.get(key)
            if prev is None:
                merged[key] = term
                continue
            if term.priority > prev.priority:
                merged[key] = term
            elif term.priority == prev.priority and len(term.source) > len(prev.source):
                merged[key] = term
    return sorted(merged.values(), key=lambda t: -len(t.source))


def load_glossary_set(paths: Iterable[str | Path]) -> list[Term]:
    groups = []
    for path in paths:
        if not path:
            continue
        groups.append(read_glossary(path))
    return merge_glossaries(groups)


# ---------------------------------------------------------------------------
# Matching / repair
# ---------------------------------------------------------------------------


def find_matches(text: str, terms: Sequence[Term]) -> list[Term]:
    low = text.lower()
    hits = []
    for term in terms:
        if term.source and term.source.lower() in low:
            hits.append(term)
    return hits


def protect(text: str, terms: Sequence[Term]) -> str:
    """Repair English output: replace leftover Japanese with the glossary term."""
    out = text
    for term in sorted(terms, key=lambda t: -len(t.source)):
        if term.source and term.source in out:
            out = out.replace(term.source, term.target)
    return out


def build_hotwords(
    terms: Sequence[Term],
    extra: str = "",
    limit: int = 180,
) -> list[str]:
    """Japanese-side terms for ASR biasing (proper nouns and katakana first)."""
    scored: list[tuple[float, str]] = []
    for term in terms:
        src = term.source.strip()
        if not src or not has_cjk(src):
            continue
        if len(src) > 14:
            continue
        score = 0.0
        if has_kana(src):
            score += 2.0  # foreign wrestler / player names are the big win
        score += katakana_ratio(src) * 3.0
        if len(src) >= 3:
            score += 0.5
        scored.append((score, src))
    scored.sort(key=lambda x: (-x[0], x[1]))
    words = [w for _, w in scored[:limit]]
    if extra:
        words.extend([w.strip() for w in re.split(r"[,;\n]", extra) if w.strip()])
    # de-dup, keep order
    seen, ordered = set(), []
    for w in words:
        if w not in seen:
            seen.add(w)
            ordered.append(w)
    return ordered


def prompt_block(terms: Sequence[Term], limit: int = 90) -> str:
    """Compact 'JP = EN' lines for LLM prompt injection."""
    lines = []
    for term in terms[:limit]:
        note = f"  ({term.notes})" if term.notes else ""
        lines.append(f"- {term.source} = {term.target}{note}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def lint(terms: Sequence[Term]) -> list[dict]:
    """Return a list of {level, source, message} issues."""
    issues: list[dict] = []
    seen: dict[str, Term] = {}
    targets_by_key: dict[str, set[str]] = {}
    for term in terms:
        key = term.key()
        if not key:
            issues.append({"level": "error", "source": term.source, "message": "Empty source term."})
            continue
        if key in seen and seen[key].target.lower() != term.target.lower():
            issues.append(
                {
                    "level": "warn",
                    "source": term.source,
                    "message": f"Conflicting targets: '{seen[key].target}' vs '{term.target}'.",
                }
            )
        seen.setdefault(key, term)
        targets_by_key.setdefault(key, set()).add(term.target.strip().lower())
        if has_cjk(term.target):
            issues.append(
                {
                    "level": "error",
                    "source": term.source,
                    "message": f"Target still contains Japanese: '{term.target}'.",
                }
            )
        if not term.target.strip():
            issues.append({"level": "error", "source": term.source, "message": "Empty target."})
        if len(term.target) > 60:
            issues.append(
                {
                    "level": "info",
                    "source": term.source,
                    "message": "Long target — may blow the line-length budget.",
                }
            )
    for key, targets in targets_by_key.items():
        if len(targets) > 1:
            issues.append(
                {
                    "level": "warn",
                    "source": key,
                    "message": "Same term normalises to several targets.",
                }
            )
    return issues


def append_terms(path: str | Path, terms: Sequence[Term]) -> int:
    """Append new terms to a CSV, creating it with a header if missing."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    existing = {t.key() for t in read_glossary(p)}
    new = [t for t in terms if t.key() and t.key() not in existing]
    if not new:
        return 0
    write_header = not p.exists() or p.stat().st_size == 0
    with p.open("a", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        if write_header:
            writer.writerow(["source", "target", "notes", "priority"])
        for term in new:
            writer.writerow(term.as_row())
    return len(new)


def write_glossary(path: str | Path, terms: Sequence[Term]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["source", "target", "notes", "priority"])
    for term in terms:
        writer.writerow(term.as_row())
    p.write_text(buf.getvalue(), encoding="utf-8")
    return p