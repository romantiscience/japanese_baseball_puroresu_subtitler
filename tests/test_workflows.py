import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jss.config import Settings, WORKFLOWS, apply_workflow, list_workflows
from jss.asr import ASR_PRESETS, resolve_preset


class TestWorkflows(unittest.TestCase):
    def test_every_workflow_applies(self):
        for wf_id in WORKFLOWS:
            s = apply_workflow(Settings(), wf_id)
            self.assertEqual(s.workflow, wf_id)
            self.assertIn(s.mt_provider, ("deepl", "llm", "none"))

    def test_recommended_workflow_defaults_to_kotoba(self):
        s = apply_workflow(Settings(), "kotoba_deepseek")
        self.assertEqual(s.asr_engine, "faster-whisper")
        self.assertIn("kotoba-whisper", s.asr_model)
        self.assertEqual(s.mt_provider, "none")
        self.assertEqual(s.llm_provider, "deepseek")
        self.assertEqual(resolve_preset(s).id, "kotoba-whisper")

    def test_deepl_only_drops_rewrite_step(self):
        s = apply_workflow(Settings(), "kotoba_deepl_only")
        self.assertNotIn("rewrite", s.steps)
        self.assertEqual(s.vision_provider, "off")

    def test_list_workflows_is_json_ready(self):
        records = list_workflows()
        self.assertEqual(len(records), len(WORKFLOWS))
        for rec in records:
            self.assertTrue(rec["label"] and rec["summary"] and rec["drawbacks"])

    def test_kotoba_preset_is_first(self):
        self.assertEqual(ASR_PRESETS[0].id, "kotoba-whisper")


class TestChineseModes(unittest.TestCase):
    def test_chinese_modes_are_chinese(self):
        from jss.config import load_mode

        for mode_id in ("football_zh", "basketball_zh"):
            mode = load_mode(mode_id)
            self.assertEqual(mode["language"], "zh")
            self.assertLessEqual(mode["timing"]["max_chars_line"], 20)

    def test_workflow_switches_off_japanese_only_model(self):
        base = Settings(mode="football_zh")
        tuned = apply_workflow(base, "kotoba_deepseek")
        self.assertNotIn("kotoba", tuned.asr_model.lower())
        self.assertLessEqual(tuned.max_chars_line, 18)

        japanese = apply_workflow(Settings(mode="baseball"), "kotoba_deepseek")
        self.assertIn("kotoba", japanese.asr_model.lower())

    def test_language_resolution(self):
        from jss.asr import resolve_language

        self.assertEqual(resolve_language(Settings(mode="football_zh")), "ja")  # mode not known here
        self.assertEqual(resolve_language(Settings(asr_language="zh")), "zh")
        from jss.config import load_mode

        self.assertEqual(resolve_language(Settings(), load_mode("basketball_zh")), "zh")

    def test_cleanup_workflow_sets_steps(self):
        wf = apply_workflow(Settings(), "cleanup_only")
        self.assertTrue(wf.cleanup_pass)
        self.assertIn("cleanup", wf.steps)
        self.assertNotIn("rewrite", wf.steps)


class TestCleanupPrompt(unittest.TestCase):
    def test_prompt_forbids_translation(self):
        from jss.cleanup import build_system_prompt
        from jss.config import load_mode

        prompt = build_system_prompt(load_mode("football_zh"), "zh", [])
        self.assertIn("Chinese", prompt)
        self.assertIn("Do not translate", prompt)


if __name__ == "__main__":
    unittest.main()
