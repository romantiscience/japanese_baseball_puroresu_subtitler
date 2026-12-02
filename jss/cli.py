"""Command line interface: `python -m jss <command>`."""

from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

from .config import (
    CONFIG_FILE,
    PROVIDER_PRESETS,
    apply_workflow,
    list_workflows,
    Settings,
    get_secret,
    list_modes,
    load_dotenv,
    load_mode,
    load_settings,
    provider_config,
    save_settings,
)
from .glossary import append_terms, lint, load_glossary_set, read_glossary, Term
from .pipeline import STEPS, Pipeline
from .proc import LogBus, StepFailed, find_tool, probe, tool_version
from .subtitles import load_subtitles, write_srt


def _bool(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on", "y")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jss",
        description="Chinese/Japanese Sports English Subtitler — sport video in Japanese or Chinese to timed English subtitles.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Run the full pipeline on a video or audio file")
    run.add_argument("source", nargs="?", help="video/audio file (or a Japanese .srt)")
    run.add_argument("--mode", choices=[m["id"] for m in list_modes()], help="sport mode")
    run.add_argument(
        "--workflow",
        choices=[w["id"] for w in list_workflows()],
        help="pipeline recipe; see README or the Start Here page",
    )
    run.add_argument("--out", help="output directory (default: next to the source)")
    run.add_argument("--work", help="work directory (default: work/<name>)")
    run.add_argument("--asr-engine", choices=["crispasr", "faster-whisper", "existing-srt"])
    run.add_argument("--asr-backend", help="crispasr backend, e.g. reazonspeech / haas / whisper")
    run.add_argument("--asr-model", help="model name or path (default: auto)")
    run.add_argument("--mt", choices=["deepl", "llm", "none"], help="machine translation provider")
    run.add_argument("--llm-provider", choices=list(PROVIDER_PRESETS), help="LLM provider")
    run.add_argument("--llm-model", help="LLM model id")
    run.add_argument("--vision", choices=["ollama", "openai", "off"], help="vision provider")
    run.add_argument("--vision-model", help="vision model id, e.g. qwen2.5vl:7b")
    run.add_argument(
        "--language",
        choices=["ja", "zh"],
        help="source language; default follows the sport mode",
    )
    run.add_argument(
        "--cleanup",
        type=_bool,
        nargs="?",
        const=True,
        help="clean the source transcript before translating (keeps the raw text)",
    )
    run.add_argument(
        "--bilingual",
        type=_bool,
        nargs="?",
        const=True,
        help="stack the source language over English in one file",
    )
    run.add_argument("--steps", help="comma separated step ids to run (default: all)")
    run.add_argument("--force", action="store_true", help="ignore cached artefacts")
    run.add_argument("--max-chars", type=int, help="max characters per subtitle line")
    run.add_argument("--cps", type=float, help="max reading speed, characters per second")
    run.add_argument("--quiet", action="store_true", help="less console output")

    gui = sub.add_parser("gui", help="Start the local web GUI")
    gui.add_argument("--port", type=int, default=0, help="port (default: 7860, or a free one)")
    gui.add_argument("--no-browser", action="store_true", help="do not open a browser")

    doc = sub.add_parser("doctor", help="Check that everything the pipeline needs is installed")

    gl = sub.add_parser("glossary", help="Glossary utilities")
    gl_sub = gl.add_subparsers(dest="glossary_command", required=True)
    gl_lint = gl_sub.add_parser("lint", help="Validate a glossary CSV")
    gl_lint.add_argument("path")
    gl_show = gl_sub.add_parser("show", help="Print a merged glossary for a mode")
    gl_show.add_argument("--mode", default="baseball")
    gl_show.add_argument("--extra", action="append", default=[])
    gl_add = gl_sub.add_parser("add", help="Append a term to a glossary")
    gl_add.add_argument("path")
    gl_add.add_argument("source")
    gl_add.add_argument("target")
    gl_add.add_argument("--notes", default="")

    sub_parser = sub.add_parser("inspect", help="Probe a media file and show its streams")
    sub_parser.add_argument("source")

    sub.add_parser("steps", help="List pipeline step ids")
    return parser


def cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings()
    if args.workflow:
        settings = apply_workflow(settings, args.workflow)
    if args.source:
        settings.source = args.source
    if args.mode:
        settings.mode = args.mode
    if args.out:
        settings.out_dir = args.out
    if args.work:
        settings.work_dir = args.work
    if args.asr_engine:
        settings.asr_engine = args.asr_engine
    if args.asr_backend:
        settings.asr_backend = args.asr_backend
    if args.asr_model:
        settings.asr_model = args.asr_model
    if args.mt:
        settings.mt_provider = args.mt
    if args.llm_provider:
        settings.llm_provider = args.llm_provider
    if args.llm_model:
        settings.llm_model = args.llm_model
    if args.vision:
        settings.vision_provider = args.vision
    if args.vision_model:
        settings.vision_model = args.vision_model
    if args.bilingual is not None:
        settings.bilingual = args.bilingual
    if args.language:
        settings.asr_language = args.language
    if args.cleanup is not None:
        settings.cleanup_pass = args.cleanup
    if args.max_chars:
        settings.max_chars_line = args.max_chars
    if args.cps:
        settings.max_cps = args.cps
    if args.force:
        settings.force = True
    if args.steps:
        settings.steps = [s.strip() for s in args.steps.split(",") if s.strip()]
    if not settings.bilingual and False:
        pass

    if not settings.source:
        print("error: give me a video/audio file (or pass --source)", file=sys.stderr)
        return 2

    log = LogBus(echo=not args.quiet)
    log.info(f"Mode: {settings.mode}   Provider: {settings.llm_provider}")
    pipeline = Pipeline(settings, log, threading.Event())
    state = pipeline.run()
    save_settings(settings)
    if state.get("failed"):
        return 1
    if state.get("cancelled"):
        return 130
    for key, path in state.get("outputs", {}).items():
        print(f"  {key:18s} {path}")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui.server import serve

    return serve(port=args.port, open_browser=not args.no_browser)


def cmd_doctor(_args: argparse.Namespace) -> int:
    print("Chinese/Japanese Sports English Subtitler — environment check\n")
    ok = True
    checks: list[tuple[str, bool, str]] = []

    py_ok = sys.version_info >= (3, 10)
    checks.append(("Python ≥ 3.10", py_ok, sys.version.split()[0]))
    ok &= py_ok

    ffmpeg = find_tool("ffmpeg")
    ffprobe = find_tool("ffprobe")
    checks.append(("ffmpeg", bool(ffmpeg), ffmpeg or "not found — winget install Gyan.FFmpeg"))
    checks.append(("ffprobe", bool(ffprobe), ffprobe or "not found (ships with ffmpeg)"))
    ok &= bool(ffmpeg and ffprobe)

    try:
        import requests  # noqa: F401

        checks.append(("requests", True, "installed"))
    except ImportError:
        checks.append(("requests", False, "pip install requests"))
        ok = False

    from .asr import find_crispasr

    crispasr = find_crispasr()
    checks.append(
        (
            "CrispASR",
            bool(crispasr),
            crispasr
            or "not found — github.com/CrispStrobe/CrispASR/releases (or use faster-whisper)",
        )
    )

    try:
        import faster_whisper  # noqa: F401

        fw = True
        fw_msg = "installed"
    except ImportError:
        fw = False
        fw_msg = "not installed (optional: pip install faster-whisper)"
    checks.append(("faster-whisper", fw or bool(crispasr), fw_msg))

    for provider in ("deepseek", "deepl", "openai"):
        preset = PROVIDER_PRESETS.get(provider, {})
        env = preset.get("env", "")
        key = get_secret(provider) if env else ""
        if not key and env:
            key = get_secret(env)
        checks.append((f"{preset.get('label', provider)} key", bool(key), "set" if key else f"{env} missing"))

    # Ollama is optional
    try:
        import requests

        resp = requests.get("http://localhost:11434/api/tags", timeout=2)
        models = [m.get("name") for m in resp.json().get("models", [])]
        checks.append(("Ollama", True, f"{len(models)} model(s): " + ", ".join(models[:4])))
    except Exception:
        checks.append(("Ollama (optional)", True, "not running — vision pass will be skipped"))

    for name, passed, detail in checks:
        mark = "ok " if passed else "MISSING"
        print(f"[{mark:8s}] {name:24s} {detail}")
    print()
    if ok:
        print("Core requirements satisfied. Next:  python -m jss gui")
    else:
        print("Fix the MISSING items above, then re-run:  python -m jss doctor")
    return 0 if ok else 1


def cmd_glossary(args: argparse.Namespace) -> int:
    if args.glossary_command == "lint":
        terms = read_glossary(args.path)
        issues = lint(terms)
        print(f"{len(terms)} terms, {len(issues)} issue(s)")
        for issue in issues:
            print(f"  [{issue['level']}] {issue['source']}: {issue['message']}")
        return 0 if not any(i["level"] == "error" for i in issues) else 1
    if args.glossary_command == "show":
        mode = load_mode(args.mode)
        from .config import REPO_ROOT

        paths = [str(REPO_ROOT / p) for p in mode.get("glossary", [])] + list(args.extra)
        terms = load_glossary_set(paths)
        print(f"{len(terms)} merged terms for mode {args.mode}")
        for term in terms:
            print(f"  {term.source}\t{term.target}")
        return 0
    if args.glossary_command == "add":
        added = append_terms(args.path, [Term(args.source, args.target, args.notes)])
        print(f"added {added} term(s) to {args.path}")
        return 0
    return 2


def cmd_inspect(args: argparse.Namespace) -> int:
    path = Path(args.source)
    if path.suffix.lower() in {".srt", ".vtt", ".ass", ".ssa"}:
        cues = load_subtitles(path)
        print(f"{path.name}: {len(cues)} cues")
        for cue in cues[:5]:
            print(f"  {cue.start}-{cue.end} {cue.text[:60]!r}")
        return 0
    info = probe(path)
    print(json.dumps(info, indent=2))
    return 0


def cmd_steps(_args: argparse.Namespace) -> int:
    for step in STEPS:
        print(f"{step.id:12s} {step.label:22s} {step.hint}")
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    handlers = {
        "run": cmd_run,
        "gui": cmd_gui,
        "doctor": cmd_doctor,
        "glossary": cmd_glossary,
        "inspect": cmd_inspect,
        "steps": cmd_steps,
    }
    try:
        return handlers[args.command](args)
    except StepFailed as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ncancelled", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())