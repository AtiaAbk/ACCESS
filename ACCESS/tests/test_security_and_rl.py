import unittest
from pathlib import Path

from ai.reinforcement import RLAgent
from core.engine import AccessEngine
from core.router import IntentRouter
from memory.database import MemoryDatabase
from tools.system_tools import SystemControl


class SecurityAndRLTests(unittest.TestCase):
    def test_sanitize_app_name_blocks_applescript_injection(self):
        self.assertEqual(SystemControl._sanitize_app_name("Calculator"), "Calculator")
        self.assertIsNone(SystemControl._sanitize_app_name('Calculator" to quit'))
        self.assertIsNone(SystemControl._sanitize_app_name("App; rm -rf /"))
        self.assertIsNone(SystemControl._sanitize_app_name("App`whoami`"))

    def test_protected_path_blocking(self):
        self.assertTrue(AccessEngine._is_protected_path(Path("/etc/passwd")))
        self.assertTrue(AccessEngine._is_protected_path(Path.home() / ".ssh" / "id_rsa"))
        self.assertTrue(AccessEngine._is_protected_path(Path("/tmp/.env")))
        self.assertFalse(AccessEngine._is_protected_path(Path("/tmp/notes.txt")))

    def test_delete_file_requires_confirmation(self):
        engine = AccessEngine()
        engine.memory = MemoryDatabase(":memory:")
        engine.rl = RLAgent(":memory:")

        res = engine.process("delete the file /tmp/nonexistent_access_test.txt")
        self.assertIn("Delete requested", res)
        self.assertEqual(engine.pending_action, "delete_file")

        cancel_res = engine.process("cancel")
        self.assertIn("cancelled", cancel_res.lower())
        self.assertIsNone(engine.pending_action)

    def test_questions_not_hijacked_as_app_commands(self):
        router = IntentRouter()
        self.assertEqual(router.route("how do I open a port in python?").name, "unknown")
        self.assertEqual(router.route("why did chrome close?").name, "unknown")
        self.assertEqual(router.route("open calculator").name, "open_application")

    def test_rl_q_update_and_lessons(self):
        rl = RLAgent(":memory:", alpha=0.5)
        ctx, arm, _ = rl.get_policy_guidance("explain python decorators")
        self.assertEqual(ctx, "technical")

        rl.register_episode("explain python decorators", "some bad answer", ctx, arm)
        reward = rl.observe_turn("no, that's wrong")
        self.assertEqual(reward, -1.0)

        # Positive reward should raise Q-value
        new_q = rl.update_q("casual", "witty_playful", 1.0)
        self.assertGreater(new_q, 0.0)
        self.assertEqual(rl.select_arm("casual"), "witty_playful")

        stats = rl.get_stats()
        self.assertIn("Reinforcement Learning Policy Status", stats)
        self.assertIn("Learned User Corrections: 1", stats)

    def test_exit_always_exits_even_during_shutdown_confirmation(self):
        engine = AccessEngine()
        engine.memory = MemoryDatabase(":memory:")
        engine.rl = RLAgent(":memory:")

        req = engine.process("shutdown")
        self.assertIn("Shutdown requested", req)
        self.assertEqual(engine.pending_action, "shutdown")

        exit_res = engine.process("exit")
        self.assertEqual(exit_res, "Session terminated safely.")
        self.assertFalse(engine.running)
        self.assertIsNone(engine.pending_action)

    def test_max_brightness_routing(self):
        router = IntentRouter()
        self.assertEqual(router.route("increase brighness in max").name, "brightness_max")
        self.assertEqual(router.route("maximum brightness").name, "brightness_max")
        self.assertEqual(router.route("minimum brightness").name, "brightness_min")

    def test_knowledge_store_and_reusable_sdk(self):
        import tempfile
        from ai.knowledge_store import KnowledgeStore
        from access_ai import AccessAI

        with tempfile.TemporaryDirectory() as tmp:
            ks = KnowledgeStore(Path(tmp) / "instructions.json")
            res = ks.handle_command("remember that I prefer concise Python code")
            self.assertIn("permanent knowledge base", res)
            self.assertIn("concise Python code", ks.as_prompt_block())
            self.assertEqual(ks.remove("concise Python"), 1)

        sdk = AccessAI(speak=False)
        self.assertTrue(len(sdk.knowledge()) >= 1)
        self.assertIn("Reinforcement Learning Policy Status", sdk.rl_stats())

    def test_speech_and_typo_auto_correction(self):
        from ai.speech_corrector import correct_input

        self.assertEqual(correct_input("he is injurious"), "introduce yourself")
        self.assertEqual(correct_input("turn off dark mood"), "turn off dark mode")
        self.assertEqual(correct_input("open calculater"), "open calculator")
        self.assertEqual(correct_input("sytem helth"), "system health")

    def test_desktop_control_routing(self):
        router = IntentRouter()
        self.assertEqual(router.route("set volume to 50").name, "set_volume")
        self.assertEqual(router.route("set volume to 50").target, "50")
        self.assertEqual(router.route("open youtube").name, "open_url")
        self.assertEqual(router.route("open downloads").name, "open_folder")
        self.assertEqual(router.route("search google for python").name, "web_search")
        self.assertEqual(router.route("introduce yourself").name, "about")


if __name__ == "__main__":
    unittest.main()
