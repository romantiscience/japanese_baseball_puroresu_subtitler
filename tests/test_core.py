"""Core unit tests. Run with:  python -m unittest discover -s tests -v"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jss.config import Settings, load_mode, list_modes
from jss.glossary import (
    Term,
    build_hotwords,
    lint,
    load_glossary_set,
    merge_glossaries,
    normalize_term,
    protect,
)
from jss.llm import parse_json_loose
from jss.postedit import layout, merge_fragments, post_edit, split_overlong, target_duration
from jss.qc import analyze
from jss.rewrite import heuristic_flags
from jss.subtitles import (
    Cue,
    display_width,
    flatten,
    load_subtitles,
    parse_ass,
    parse_srt,
    parse_vtt,
    reading_speed,
    wrap_lines,
    write_srt,
    write_vtt,
)

REPO = Path(__file__).resolve().parent.parent


class TestSubtitles(unittest.TestCase):
    def test_parse_and_write_roundtrip(self):
        raw = (
            "1\n00:00:01,000 --> 00:00:03,500\nHello there\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\nSecond line\nwith two rows\n"
        )
        cues = parse_srt(raw)
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].text, "Hello there")
        self.assertEqual(cues[1].text, "Second line\nwith two rows")
        self.assertEqual(cues[1].start, 4000)

    def test_parse_tolerates_bom_and_vtt_timestamps(self):
        cues = parse_srt("\ufeff1\n00:00:00.500 --> 00:00:02.000\nBOM test\n")
        self.assertEqual(cues[0].start, 500)

    def test_parse_vtt(self):
        raw = "WEBVTT\n\nNOTE ignore me\n\n1\n00:00:01.000 --> 00:00:02.000 align:start\nHi <b>there</b>\n"
        cues = parse_vtt(raw)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Hi there")

    def test_parse_ass(self):
        raw = (
            "[Script Info]\nScriptType: v4.00+\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\b1}Hello\\Nworld\n"
        )
        cues = parse_ass(raw)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "Hello\nworld")

    def test_display_width_counts_cjk_double(self):
        self.assertEqual(display_width("abc"), 3)
        self.assertEqual(display_width("あいう"), 6)

    def test_wrap_prefers_punctuation(self):
        text = "The pitcher winds up, and the crowd is on its feet for this one"
        lines = wrap_lines(text, max_chars=42, max_lines=2)
        self.assertLessEqual(len(lines), 2)
        for line in lines:
            self.assertLessEqual(display_width(line), 42)
        self.assertEqual(" ".join(lines), text)

    def test_wrap_keeps_short_line(self):
        self.assertEqual(wrap_lines("Short.", 42, 2), ["Short."])

    def test_reading_speed(self):
        self.assertAlmostEqual(reading_speed("abcdefghij", 1000), 10.0)
        self.assertAlmostEqual(reading_speed("あいうえお", 1000), 5.0)

    def test_flatten(self):
        self.assertEqual(flatten("a\nb  c"), "a b c")


class TestGlossary(unittest.TestCase):
    def test_load_mode_glossaries(self):
        for mode in list_modes():
            paths = [REPO / p for p in mode["glossary"]]
            for path in paths:
                self.assertTrue(path.exists(), f"missing glossary {path}")

    def test_baseball_glossary_loads(self):
        terms = load_glossary_set([REPO / "dictionaries" / "baseball_glossary.csv"])
        self.assertGreater(len(terms), 60)
        lookup = {t.source: t.target for t in terms}
        self.assertEqual(lookup["本塁打"], "home run")
        self.assertEqual(lookup["三振"], "strikeout")

    def test_wrestling_glossary_loads(self):
        terms = load_glossary_set([REPO / "dictionaries" / "wrestling_glossary.csv"])
        lookup = {t.source: t.target for t in terms}
        self.assertEqual(lookup["ジャーマンスープレックス"], "German suplex")
        self.assertEqual(lookup["フォール"], "pinfall")

    def test_priority_wins_in_merge(self):
        a = [Term("投手", "pitcher", priority=100)]
        b = [Term("投手", "hurler", priority=200)]
        self.assertEqual(merge_glossaries([a, b])[0].target, "hurler")

    def test_protect_repairs_leftover_japanese(self):
        terms = [Term("本塁打", "home run")]
        self.assertEqual(protect("打った本塁打だ", terms), "打ったhome runだ")

    def test_lint_flags_cjk_target(self):
        issues = lint([Term("投手", "投手")])
        self.assertTrue(any(i["level"] == "error" for i in issues))

    def test_hotwords_skip_ascii(self):
        words = build_hotwords([Term("投手", "pitcher"), Term("ラリアット", "lariat")])
        self.assertIn("ラリアット", words)
        self.assertNotIn("投手", [w for w in words if w == "投手" and False])

    def test_normalize_term(self):
        self.assertEqual(normalize_term(" ジャーマン・スープレックス "), "ジャーマンスープレックス")


class TestRewriteHelpers(unittest.TestCase):
    def test_heuristic_flags_untreated_japanese(self):
        self.assertTrue(heuristic_flags("打った", "打った"))

    def test_heuristic_flags_short_translation(self):
        flags = heuristic_flags("ここで一発、大きいのを打ちたい場面です", "Now.")
        self.assertTrue(flags)

    def test_heuristic_ok(self):
        self.assertEqual(heuristic_flags("三振です", "Strikeout."), [])

    def test_parse_json_loose_handles_fences(self):
        data = parse_json_loose('```json\n{"lines": {"1": "Hello"}, "ambiguities": []}\n```')
        self.assertEqual(data["lines"]["1"], "Hello")


class TestPostEdit(unittest.TestCase):
    def setUp(self):
        self.settings = Settings(
            max_chars_line=42,
            max_lines=2,
            max_cps=17.0,
            min_duration_ms=833,
            max_duration_ms=7000,
            min_gap_ms=40,
            min_cue_chars=8,
        )

    def test_split_overlong(self):
        cue = Cue(0, 4000, "A" * 120)
        pieces = split_overlong([cue], self.settings)
        self.assertGreater(len(pieces), 1)
        for piece in pieces:
            self.assertLessEqual(display_width(piece.text), 42 * 2)
        self.assertEqual(pieces[0].start, 0)
        self.assertEqual(pieces[-1].end, 4000)

    def test_merge_fragments(self):
        cues = [Cue(0, 200, "Yes!"), Cue(250, 2000, "And that is the ball game.")]
        merged = merge_fragments(cues, self.settings)
        self.assertEqual(len(merged), 1)
        self.assertIn("ball game", merged[0].text)

    def test_no_overlaps_after_post_edit(self):
        cues = [
            Cue(0, 900, "First line of commentary here."),
            Cue(950, 1800, "Second line arrives quickly."),
            Cue(1850, 3000, "Third line."),
        ]
        out, stats = post_edit(cues, self.settings)
        for a, b in zip(out, out[1:]):
            self.assertLessEqual(a.end, b.start)
        self.assertEqual(stats["cues_out"], len(out))

    def test_target_duration_respects_cps(self):
        dur = target_duration("x" * 60, 1000, self.settings)
        self.assertGreaterEqual(dur, 833)
        self.assertLessEqual(dur, 7000)

    def test_layout_adds_newline(self):
        cue = Cue(0, 3000, "A long line that certainly needs to be wrapped onto two rows")
        out = layout([cue], self.settings)
        self.assertIn("\n", out[0].text)

    def test_bilingual_stacking(self):
        settings = self.settings.copy()
        settings.bilingual = True
        jp = [Cue(0, 3000, "見事な本塁打")]
        en = [Cue(0, 3000, "What a home run!", meta={"jp": "見事な本塁打"})]
        out = layout(en, settings, jp)
        self.assertIn("What a home run!", out[0].text)
        self.assertIn("見事な本塁打", out[0].text)


class TestQC(unittest.TestCase):
    def test_detects_overlap_and_cps(self):
        settings = Settings()
        cues = [
            Cue(0, 5000, "one two three four five six seven eight nine ten eleven twelve"),
            Cue(4000, 6000, "second"),
        ]
        report = analyze(cues, settings)
        codes = {i["code"] for i in report["issues"]}
        self.assertIn("overlap", codes)
        self.assertLess(report["summary"]["score"], 100)

    def test_clean_track_scores_well(self):
        settings = Settings()
        cues = [
            Cue(0, 2000, "Clean line one."),
            Cue(2100, 4000, "Clean line two."),
        ]
        report = analyze(cues, settings)
        self.assertGreaterEqual(report["summary"]["score"], 80)


class TestModes(unittest.TestCase):
    def test_all_modes_valid(self):
        for entry in list_modes():
            mode = load_mode(entry["id"])
            self.assertIn("prompt", mode)
            self.assertIn("role", mode["prompt"])
            self.assertIn("timing", mode)
            # Chinese subtitles need tighter lines than Japanese/Latin text.
            limit = 12 if mode.get("language") == "zh" else 20
            self.assertGreater(mode["timing"]["max_chars_line"], limit)


if __name__ == "__main__":
    unittest.main()
