import unittest
from unittest.mock import patch

from ai.llm_brain import LLMBrain
from core.command_router import CommandRouter
from core.engine import AccessEngine
from core.state_manager import AssistantMode, AssistantState, StateManager
from memory.database import MemoryDatabase
from ai.reinforcement import RLAgent
from tools.desktop_tools import DesktopToolbox
from voice.tts_engine import TTSEngine
from voice.wake_listener import WakeWordListener


class ArchitectureV2Tests(unittest.TestCase):
    def test_wake_word_only_and_with_command(self):
        listener = WakeWordListener()
        self.assertEqual(listener.parse_wake_utterance("Access"), (True, ""))
        self.assertEqual(listener.parse_wake_utterance("Hey Access"), (True, ""))
        self.assertEqual(listener.parse_wake_utterance("অ্যাক্সেস"), (True, ""))
        self.assertEqual(
            listener.parse_wake_utterance("Access, open Chrome"),
            (True, "open Chrome"),
        )

    def test_mid_sentence_access_does_not_wake(self):
        listener = WakeWordListener()
        self.assertEqual(listener.parse_wake_utterance("give me access to this file"), (False, ""))
        self.assertEqual(listener.parse_wake_utterance("access denied"), (False, ""))
        self.assertEqual(listener.parse_wake_utterance("we need access to the server"), (False, ""))

    def test_mode_switching_voice_and_text(self):
        engine = AccessEngine()
        engine.memory = MemoryDatabase(":memory:")
        engine.rl = RLAgent(":memory:")

        self.assertEqual(engine.state_manager.mode, AssistantMode.VOICE)

        res_text = engine.process("OK Access bye", from_voice=True)
        self.assertIn("Bye Boss", res_text)
        self.assertEqual(engine.state_manager.mode, AssistantMode.TEXT)
        self.assertTrue(engine.running)

        res_bangla = engine.process("ওকে অ্যাক্সেস বাই", from_voice=True)
        self.assertIn("Bye Boss", res_bangla)

        res_voice = engine.process("activate voice", from_voice=False)
        self.assertIn("Voice is back", res_voice)
        self.assertEqual(engine.state_manager.mode, AssistantMode.VOICE)

    def test_quit_commands_voice_and_text(self):
        for phrase, is_voice in [
            ("Access quit the program", True),
            ("তুমি প্রোগ্রামটা বন্ধ করো", True),
            ("quit", False),
            ("exit", False),
        ]:
            engine = AccessEngine()
            engine.memory = MemoryDatabase(":memory:")
            engine.rl = RLAgent(":memory:")
            res = engine.process(phrase, from_voice=is_voice)
            self.assertIn("shutting down", res.lower())
            self.assertFalse(engine.running)
            self.assertTrue(engine.state_manager.shutdown_event.is_set())

    def test_barge_in_state_machine(self):
        sm = StateManager()
        gen1 = sm.start_turn()
        sm.set_state(AssistantState.SPEAKING)
        self.assertFalse(sm.is_interrupted(gen1))

        gen2 = sm.request_barge_in()
        self.assertNotEqual(gen1, gen2)
        self.assertTrue(sm.is_interrupted(gen1))
        self.assertEqual(sm.state, AssistantState.LISTENING)
        self.assertTrue(sm.awake)

    def test_llm_brain_json_retry_and_validation(self):
        brain = LLMBrain()
        with patch.object(brain.local_llm, "is_available", return_value=True):
            with patch.object(
                brain,
                "_call_ollama_chat",
                side_effect=[
                    "not valid json at all",
                    '{"tool": "set_volume", "args": {"level": 40}}',
                ],
            ):
                parsed = brain.plan_tool_or_reply("ভলিউম ৪০ করো")
                self.assertEqual(parsed, {"tool": "set_volume", "args": {"level": 40}})

        # Unknown tool must be rejected by validator
        self.assertIsNone(brain._validate_tool_obj({"tool": "hack_nasa", "args": {}}))

    def test_tts_acknowledgment_and_echo_guard(self):
        sm = StateManager()
        tts = TTSEngine(sm)
        self.assertIn("Yes Boss?", tts.acknowledgments)
        tts.current_spoken_text = "Your access level is ready, Boss."
        tts.last_spoke_at = 9999999999.0
        self.assertTrue(tts.is_self_echo("access level is ready boss"))
        self.assertFalse(tts.is_self_echo("open calculator"))


if __name__ == "__main__":
    unittest.main()
