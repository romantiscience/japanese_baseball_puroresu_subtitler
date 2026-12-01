"""Pipeline orchestration with resumable steps and a shared progress state.

Every step writes exactly one primary artefact into the project work folder and
records a fingerprint of the settings that produced it. Re-running after a
crash or a tweak resumes from the last step whose fingerprint still matches,
which matters when a single show costs 20 minutes of GPU time.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from . import asr as asr_mod
from . import postedit, qc, rewrite, translate, vision
from .config import (
    DICTIONARIES_DIR,
    REPO_ROOT,
    Settings,
    load_mode,
)
from .glossary import Term, build_hotwords, load_glossary_set
from .proc import Cancelled, LogBus, StepFailed, extract_audio, probe, require_ffmpeg
from .subtitles import Cue, load_subtitles, write_srt, write_vtt, write_ass


@dataclass
class StepInfo:
    id: str
    label: str
    hint: str


STEPS: list[StepInfo] = [
    StepInfo("audio", "Extract audio", "ffmpeg → 16 kHz mono WAV, timing locked to the video"),
    StepInfo("asr", "Transcribe Japanese", "CrispASR ReazonSpeech/Haas-ja, or your own .srt"),
    StepInfo("mt", "Machine translate", "DeepL or LLM draft pass with your glossary"),
    StepInfo("rewrite", "Localise & flag", "Bilingual LLM rewrite + ambiguity log"),
    StepInfo("postedit", "Time & wrap", "CPS-aware timing, line balancing, gap repair"),
    StepInfo("vision", "Vision check", "Frames at flagged lines, Qwen-VL decides"),
    StepInfo("qc", "Quality report", "Overlaps, CPS, leftover Japanese, health score"),
    StepInfo("export", "Export", "SRT + VTT + ASS + preview player data"),
]

STEP_IDS = [s.id for s in STEPS]


# ---------------------------------------------------------------------------
# Run state (polled by the GUI)
# ---------------------------------------------------------------------------


@dataclass
class RunState:
    running: bool = False
    cancelled: bool = False
    finished: bool = False
    failed: bool = False
    step: str = ""
    step_index: int = 0
    step_total: int = len(STEPS)
    step_percent: int = 0
    message: str = ""
    started_at: float = 0.0
    ended_at: float = 0.0
    error: str = ""
    outputs: dict[str, str] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)

    def snapshot(self) -> dict:
        return {
            "running": self.running,
            "cancelled": self.cancelled,
            "finished": self.finished,
            "failed": self.failed,
            "step": self.step,
            "step_index": self.step_index,
            "step_total": self.step_total,
            "step_percent": self.step_percent,
            "message": self.message,
            "elapsed": round((self.ended_at or time.time()) - self.started_at, 1)
            if self.started_at
            else 0,
            "error": self.error,
            "outputs": dict(self.outputs),
            "stats": dict(self.stats),
            "steps": list(self.steps),
        }


# ---------------------------------------------------------------------------
# Manifest / fingerprints
# ---------------------------------------------------------------------------


class Manifest:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.data = {}

    def get(self, step: str) -> str:
        return str(self.data.get(step, {}).get("fingerprint", ""))

    def set(self, step: str, fingerprint: str, artifacts: dict[str, str]) -> None:
        self.data[step] = {
            "fingerprint": fingerprint,
            "artifacts": artifacts,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")


def fingerprint(*parts: Any) -> str:
    h = hashlib.sha256()
    for part in parts:
        if isinstance(part, (dict, list, tuple)):
            payload = json.dumps(part, sort_keys=True, ensure_ascii=False, default=str)
        else:
            payload = str(part)
        h.update(payload.encode("utf-8", "replace"))
        h.update(b"\x1e")
    return h.hexdigest()[:24]


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        log: LogBus,
        cancel: threading.Event | None = None,
        on_step: Callable[[str, int, int], None] | None = None,
        on_progress: Callable[[int], None] | None = None,
    ) -> None:
        self.settings = settings
        self.log = log
        self.cancel = cancel or threading.Event()
        self.on_step = on_step
        self.on_progress = on_progress
        self.state = RunState()

        self.source = settings.resolved_source()
        self.mode = load_mode(settings.mode)
        self.work = settings.resolved_work_dir()
        self.out_dir = settings.resolved_out_dir()
        self.stem = settings.resolved_stem()
        self.manifest = Manifest(self.work / "manifest.json")
        self.terms: list[Term] = []
        self.media: dict[str, Any] = {}

    # -- helpers -----------------------------------------------------------
    def _tick(self, step: str) -> None:
        idx = STEP_IDS.index(step) + 1 if step in STEP_IDS else 0
        self.state.step = step
        self.state.step_index = idx
        self.state.step_percent = 0
        if self.on_step:
            self.on_step(step, idx, len(STEPS))

    def _percent(self, value: int) -> None:
        self.state.step_percent = max(0, min(100, int(value)))
        if self.on_progress:
            self.on_progress(self.state.step_percent)

    def _check_cancel(self) -> None:
        if self.cancel.is_set():
            raise Cancelled("Cancelled by user.")

    def _skip(self, step: str, fp: str, artifacts: Sequence[str]) -> bool:
        if self.settings.force:
            return False
        if self.manifest.get(step) != fp:
            return False
        return all((self.work / a).exists() for a in artifacts)

    def _record(self, step: str, fp: str, artifacts: dict[str, Path]) -> None:
        self.manifest.set(step, fp, {k: str(v) for k, v in artifacts.items()})

    # -- glossary ----------------------------------------------------------
    def _load_terms(self) -> list[Term]:
        paths: list[str] = []
        for entry in self.mode.get("glossary", []):
            path = REPO_ROOT / entry
            if path.exists():
                paths.append(str(path))
        for extra in self.settings.glossary_files:
            if extra and Path(extra).exists():
                paths.append(extra)
        # A per-project glossary next to the video wins (highest priority).
        local = self.source.parent / "glossary.csv"
        if local.exists():
            paths.append(str(local))
        terms = load_glossary_set(paths)
        self.log.info(
            f"Glossary: {len(terms)} terms from "
            + (", ".join(Path(p).name for p in paths) if paths else "nothing")
        )
        return terms

    # -- steps -------------------------------------------------------------
    def run(self) -> dict:
        self.state.running = True
        self.state.started_at = time.time()
        self.state.steps = [
            {"id": s.id, "label": s.label, "hint": s.hint, "status": "pending"} for s in STEPS
        ]
        try:
            if self.source.suffix.lower() in {".srt", ".vtt", ".ass", ".ssa"}:
                self.settings.asr_engine = "existing-srt"
            self.work.mkdir(parents=True, exist_ok=True)
            self.out_dir.mkdir(parents=True, exist_ok=True)

            enabled = set(self.settings.steps or STEP_IDS)
            self.terms = self._load_terms()

            enabled &= set(STEP_IDS)
            is_subtitle_source = self.source.suffix.lower() in {".srt", ".vtt", ".ass", ".ssa"}
            if is_subtitle_source:
                # Nothing to extract or watch: we already have the Japanese text.
                enabled -= {"audio", "vision"}
            status = {s.id: "pending" for s in STEPS}
            for step in STEPS:
                if step.id not in enabled:
                    status[step.id] = "skipped"

            # ---- media probe + audio ------------------------------------
            self._tick("audio")
            if is_subtitle_source:
                jp_probe = load_subtitles(self.source)
                self.media = {
                    "duration_ms": max((c.end for c in jp_probe), default=0),
                    "has_video": False,
                    "has_audio": False,
                    "fps": 0.0,
                    "subtitle_source": True,
                }
                self.log.ok(f"Subtitle source: {self.source.name} ({len(jp_probe)} cues)")
            else:
                self.media = self._probe_media()
            self.state.stats["media"] = self.media
            if "audio" in enabled:
                audio_path = self._step_audio()
                status["audio"] = "done"

            # ---- ASR ----------------------------------------------------
            jp_cues: list[Cue] = []
            if "asr" in enabled:
                self._tick("asr")
                jp_cues = self._step_asr(audio_path if "audio" in enabled else None)
                status["asr"] = "done"

            # ---- MT -----------------------------------------------------
            raw_cues: list[Cue] = []
            if "mt" in enabled:
                self._tick("mt")
                raw_cues = self._step_mt(jp_cues)
                status["mt"] = "done"
            if not raw_cues:
                raw_cues = [Cue(c.start, c.end, "", source="mt") for c in jp_cues]

            # ---- rewrite ------------------------------------------------
            ambiguities: list[dict] = []
            polished: list[Cue] = list(raw_cues)
            if "rewrite" in enabled:
                self._tick("rewrite")
                polished, ambiguities = self._step_rewrite(jp_cues, raw_cues)
                status["rewrite"] = "done"

            # Investigate against the original cue numbers, before layout.
            final = list(polished)
            # ---- vision -------------------------------------------------
            if "vision" in enabled and self.settings.vision_provider not in ("off", ""):
                self._tick("vision")
                final = self._step_vision(final, ambiguities)
                status["vision"] = "done"
            elif "vision" in enabled:
                status["vision"] = "skipped"
                self.log.info("Vision pass disabled — skipping.")

            japanese_only = enabled <= {"audio", "asr", "export"}
            if not japanese_only and enabled & {"export", "postedit", "qc"}:
                missing = [i for i, (jp, en) in enumerate(zip(jp_cues, final), 1)
                           if translate.is_translatable(jp.text) and not en.text.strip()]
                if missing or len(final) != len(jp_cues) or not final:
                    raise StepFailed(f"Incomplete English translation; check translation settings (missing lines: {missing[:10]}).")
            if "postedit" in enabled:
                self._tick("postedit")
                final, ambiguities = self._step_postedit(final, jp_cues, ambiguities)
                status["postedit"] = "done"

            # ---- qc -----------------------------------------------------
            if "qc" in enabled and final:
                self._tick("qc")
                self._step_qc(final, jp_cues)
                status["qc"] = "done"

            # ---- export -------------------------------------------------
            if "export" in enabled and final:
                self._tick("export")
                if japanese_only:
                    path = write_srt(jp_cues, self.out_dir / f"{self.stem}.ja.srt")
                    self.state.outputs = {"japanese_srt": str(path)}
                else:
                    self._step_export(final, jp_cues, ambiguities)
                status["export"] = "done"

            for entry in self.state.steps:
                entry["status"] = status.get(entry["id"], "pending")

            self.state.finished = True
            self.log.ok(f"Done in {time.time() - self.state.started_at:.0f}s")
            return self.state.snapshot()

        except Cancelled:
            self.state.cancelled = True
            self.state.error = "Cancelled."
            self.log.warn("Run cancelled.")
            return self.state.snapshot()
        except StepFailed as exc:
            self.state.failed = True
            self.state.error = str(exc)
            self.log.error(str(exc))
            return self.state.snapshot()
        except Exception as exc:  # noqa: BLE001 - never lose the trace
            self.state.failed = True
            self.state.error = f"{type(exc).__name__}: {exc}"
            self.log.error(self.state.error)
            self.log.error(traceback.format_exc()[-4000:])
            return self.state.snapshot()
        finally:
            self.state.running = False
            self.state.ended_at = time.time()

    # -- individual steps --------------------------------------------------
    def _probe_media(self) -> dict:
        require_ffmpeg()
        info = probe(self.source)
        if not info["has_audio"] and self.source.suffix.lower() not in {".srt", ".vtt", ".ass"}:
            raise StepFailed(
                f"{self.source.name} has no audio stream. Pick a file with sound "
                "(a video track alone cannot be transcribed)."
            )
        self.log.ok(
            f"Source: {self.source.name} — "
            f"{info['duration_ms'] / 1000 / 60:.1f} min, "
            f"{info['width']}x{info['height']} @ {info['fps']} fps"
        )
        if not info["has_video"]:
            self.log.warn("No video stream: the vision pass will be skipped.")
        return info

    def _source_key(self) -> tuple[str, int, int]:
        stat = self.source.stat()
        return str(self.source.resolve()), stat.st_size, stat.st_mtime_ns

    def _step_audio(self) -> Path:
        src = self.source
        audio = self.work / "audio.wav"
        fp = fingerprint("audio", self._source_key())
        if self._skip("audio", fp, ["audio.wav"]):
            self.log.info("Audio already extracted — reusing.")
            self._record("audio", fp, {"audio": audio})
            return audio
        self.log.step("Extracting audio")
        extract_audio(src, audio, sample_rate=16000, mono=True, log=self.log, cancel=self.cancel)
        size_mb = audio.stat().st_size / 1e6
        self.log.ok(f"Audio ready: {size_mb:.1f} MB WAV @ 16 kHz mono")
        self._record("audio", fp, {"audio": audio})
        return audio

    def _step_asr(self, audio: Path | None) -> list[Cue]:
        preset = asr_mod.resolve_preset(self.settings)
        if preset.engine == "existing-srt":
            self.log.step("Reading your Japanese subtitles")
        else:
            if audio is None:
                audio = self.work / "audio.wav"
            if not audio.exists():
                raise StepFailed("Audio file missing; cannot transcribe.")
            self.log.step(f"Transcribing Japanese ({preset.label})")

        hotwords = build_hotwords(self.terms, self.settings.hotwords)
        if hotwords:
            self.log.info(f"ASR bias terms: {len(hotwords)}")
        fp = fingerprint(
            "asr",
            preset.engine,
            preset.backend,
            self.settings.asr_model,
            hotwords,
            self.settings.diarize,
            self.settings.asr_extra_args,
            self._source_key(),
            self.settings.max_chars_line,
        )
        cache_file = self.work / "asr_ja.srt"
        if self._skip("asr", fp, ["asr_ja.srt"]) and preset.engine != "existing-srt":
            cues = load_subtitles(cache_file)
            cues = asr_mod.sanitize_cues(cues, max_chars=self.settings.max_chars_line)
            self.log.info(f"Reusing {len(cues)} recognised cues.")
            self._record("asr", fp, {"jp_srt": cache_file})
        else:
            cues, raw = asr_mod.transcribe(
                self.settings,
                audio or self.work / "audio.wav",
                self.work,
                hotwords,
                self.log,
                self.cancel,
            )
            self._record("asr", fp, {"jp_srt": raw})
        self.state.stats["jp_cues"] = len(cues)
        if not cues:
            raise StepFailed(
                "No Japanese speech was recognised. Listen to the extracted audio — "
                "if the source is music-only or a non-Japanese broadcast, ASR cannot help."
            )
        return cues

    def _step_mt(self, jp_cues: Sequence[Cue]) -> list[Cue]:
        provider = (self.settings.mt_provider or "none").lower()
        self.log.step(f"Machine translation ({provider})")
        fp = fingerprint(
            "mt",
            provider,
            self._source_key(), self.settings.llm_provider, self.settings.llm_model, self.settings.llm_base_url,
            hash_glossary(self.terms),
            [(c.start, c.end, c.text) for c in jp_cues],
        )
        cached = self.work / "en_raw.srt"
        if self._skip("mt", fp, ["en_raw.srt"]) and provider != "none":
            cues = load_subtitles(cached)
            if len(cues) == len(jp_cues):
                self.log.info(f"Reusing {len(cues)} draft lines.")
                self._record("mt", fp, {"en_raw": cached})
                return cues

        cues, stats = translate.translate_cues(
            jp_cues,
            self.settings,
            self.terms,
            self.log,
            self.work,
            cancel=self.cancel,
            progress=lambda done, total: self._percent(100 * done / max(1, total)),
        )
        self.state.stats["mt"] = stats
        write_srt(cues, cached)
        self._record("mt", fp, {"en_raw": cached})
        return cues

    def _step_rewrite(
        self, jp_cues: Sequence[Cue], raw_cues: Sequence[Cue]
    ) -> tuple[list[Cue], list[dict]]:
        self.log.step("Localising with the bilingual LLM pass")
        fp = fingerprint(
            "rewrite",
            self.settings.llm_provider,
            self.settings.llm_model or "default",
            self.settings.llm_temperature,
            self.settings.llm_chunk_lines,
            self.mode, self._source_key(), self.settings.llm_base_url,
            self.settings.llm_context_lines, self.settings.max_chars_line, self.settings.max_lines,
            [(c.start, c.end, c.text) for c in jp_cues],
            [c.text for c in raw_cues],
            hash_glossary(self.terms),
        )
        cached = self.work / "en_polished.srt"
        amb_file = self.work / "ambiguous_terms.json"
        if self._skip("rewrite", fp, ["en_polished.srt"]):
            cues = load_subtitles(cached)
            if len(cues) == len(jp_cues):
                self.log.info(f"Reusing {len(cues)} localised lines.")
                amb = rewrite.load_ambiguities(amb_file)
                self._record("rewrite", fp, {"en_polished": cached, "ambiguities": amb_file})
                return cues, amb

        cues, ambiguities, stats = rewrite.rewrite_cues(
            jp_cues,
            raw_cues,
            self.settings,
            self.mode,
            self.terms,
            self.log,
            cancel=self.cancel,
            progress=lambda done, total: self._percent(100 * done / max(1, total)),
        )
        self.state.stats["rewrite"] = stats
        write_srt(cues, cached)
        rewrite.save_ambiguities(amb_file, ambiguities)
        self._record("rewrite", fp, {"en_polished": cached, "ambiguities": amb_file})
        return cues, [a.to_dict() for a in ambiguities]

    def _step_postedit(
        self,
        polished: Sequence[Cue],
        jp_cues: Sequence[Cue],
        ambiguities: list[dict],
    ) -> tuple[list[Cue], list[dict]]:
        self.log.step("Applying timing and line layout")
        fp = fingerprint(
            "postedit",
            self.settings.max_chars_line,
            self.settings.max_lines,
            self.settings.max_cps,
            self.settings.min_duration_ms,
            self.settings.max_duration_ms,
            self.settings.min_gap_ms,
            self.settings.extend_factor,
            self.settings.bilingual,
            self.settings.bilingual_order,
            len(polished),
        )
        from dataclasses import replace

        english = replace(self.settings, bilingual=False)
        aligned = [replace(c, index=i, meta={**c.meta, "jp": jp.text})
                   for i, (c, jp) in enumerate(zip(polished, jp_cues), 1)]
        if self.media.get("subtitle_source"):
            cues = postedit.layout(aligned, english)
            stats = {"cues_in": len(aligned), "cues_out": len(cues)}
        else:
            cues, stats = postedit.post_edit(aligned, english, fps=float(self.media.get("fps") or 0.0))
        self.state.stats["postedit"] = {
            k: v for k, v in stats.items() if k != "text"
        }
        # Post-edit can change cue indices; re-anchor ambiguities by timestamp.
        write_srt(cues, self.work / "en_final.srt")
        self._record("postedit", fp, {"en_final": self.work / "en_final.srt"})
        if "avg_cps" in stats:
            self.log.ok(
                f"{stats['cues_in']} → {stats['cues_out']} cues "
                f"(avg {stats['avg_cps']} CPS, max {stats['max_cps']})"
            )
        return cues, ambiguities

    def _step_vision(self, cues: Sequence[Cue], ambiguities: list[dict]) -> list[Cue]:
        if not self.media.get("has_video"):
            self.log.warn("No video stream — vision pass skipped.")
            return list(cues)
        if not ambiguities:
            self.log.info("Nothing flagged — vision pass skipped.")
            return list(cues)
        self.log.step(f"Checking {min(len(ambiguities), self.settings.vision_max_checks)} flagged line(s) on video")
        report = vision.investigate(
            self.source,
            ambiguities,
            cues,
            self.settings,
            self.mode,
            self.log,
            self.work,
            cancel=self.cancel,
            progress=lambda done, total: self._percent(100 * done / max(1, total)),
        )
        self.state.stats["vision"] = {"checked": len(report)}
        self.log.info("Vision suggestions are available for human review.")
        return list(cues)

    def _step_qc(self, cues: Sequence[Cue], jp_cues: Sequence[Cue]) -> dict:
        self.log.step("Running quality checks")
        report = qc.analyze(
            cues,
            self.settings,
            jp_cues=jp_cues,
            media_duration_ms=int(self.media.get("duration_ms") or 0),
        )
        (self.work / "qc_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        md = qc.render_markdown(report, self.settings, f"Quality report — {self.source.name}")
        (self.work / "qc_report.md").write_text(md, encoding="utf-8")
        summary = report["summary"]
        self.state.stats["qc"] = summary
        level = self.log.warn if summary["errors"] else self.log.ok
        level(
            f"QC: {summary['errors']} errors, {summary['warnings']} warnings, "
            f"score {summary['score']}/100"
        )
        return report

    def _step_export(
        self, cues: Sequence[Cue], jp_cues: Sequence[Cue], ambiguities: list[dict]
    ) -> None:
        self.log.step("Exporting subtitles")
        base = self.out_dir / self.stem
        outputs: dict[str, Path] = {}

        srt = write_srt(cues, base.with_suffix(".en.srt"))
        outputs["english_srt"] = srt
        outputs["english_vtt"] = write_vtt(cues, base.with_suffix(".en.vtt"))
        outputs["english_ass"] = write_ass(cues, base.with_suffix(".en.ass"))
        if jp_cues:
            outputs["japanese_srt"] = write_srt(jp_cues, base.with_suffix(".ja.srt"))

        if self.settings.bilingual:
            bilingual = [
                Cue(
                    c.start,
                    c.end,
                    c.text,
                    source=c.source,
                    meta=dict(c.meta),
                )
                for c in cues
            ]
            outputs["bilingual_srt"] = write_srt(bilingual, base.with_suffix(".bilingual.srt"))

        # Copy the review artefacts next to the video so they are easy to find.
        for name, src in (
            ("quality_report", self.work / "qc_report.md"),
            ("ambiguities", self.work / "ambiguous_terms.json"),
            ("vision_report", self.work / "vision_report.json"),
        ):
            if src.exists():
                dest = base.parent / f"{self.stem}.{src.name}"
                try:
                    dest.write_bytes(src.read_bytes())
                    outputs[name] = dest
                except OSError:
                    pass

        self.state.outputs = {
            key: str(path) for key, path in outputs.items() if Path(path).exists()
        }
        self.log.ok(f"Wrote {len(self.state.outputs)} file(s) to {self.out_dir}")


def hash_glossary(terms: Sequence[Term]) -> str:
    payload = "|".join(f"{t.source}={t.target}" for t in terms)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Background job wrapper for the GUI
# ---------------------------------------------------------------------------


class Job:
    """A pipeline run in a worker thread, pollable from the web UI."""

    def __init__(self, settings: Settings, log: LogBus) -> None:
        self.settings = settings
        self.log = log
        self.cancel = threading.Event()
        self.pipeline = Pipeline(settings, log, self.cancel)
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.pipeline.run, daemon=True, name="jss-pipeline")
        self.thread.start()

    def stop(self) -> None:
        self.cancel.set()

    @property
    def state(self) -> RunState:
        return self.pipeline.state

    def is_alive(self) -> bool:
        return bool(self.thread and self.thread.is_alive())