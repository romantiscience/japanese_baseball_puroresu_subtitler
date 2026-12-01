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


if __name__ == "__main__":
    unittest.main()
