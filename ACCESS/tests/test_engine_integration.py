import unittest
from unittest.mock import patch
from core.engine import AccessEngine
from memory.database import MemoryDatabase


class EngineIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = AccessEngine()
        cls.engine.memory = MemoryDatabase(":memory:")

    def test_status_command(self):
        res = self.engine.process("status")
        self.assertIn("ACCESS STATUS", res)
        self.assertIn("ONLINE", res)

    def test_help_command(self):
        res = self.engine.process("help")
        self.assertIn("ACCESS Command Reference", res)
        self.assertIn("General Commands", res)

    def test_system_health_and_metrics(self):
        health = self.engine.process("system health")
        self.assertIn("System Health & Performance Monitor", health)
        self.assertIn("CPU Load", health)
        self.assertIn("Memory", health)

        cpu = self.engine.process("cpu")
        self.assertIn("CPU Utilization", cpu)

        battery = self.engine.process("battery")
        self.assertTrue("Battery" in battery or "Desktop" in battery)

    def test_demo_command(self):
        res = self.engine.process("demo")
        self.assertIn("ACCESS Live Demonstration Showcase", res)
        self.assertIn("Architectural Pillars", res)

    def test_date_and_time(self):
        time_res = self.engine.process("what time is it")
        self.assertIn("It's ", time_res)

        date_res = self.engine.process("what is today's date")
        self.assertIn("Today is ", date_res)

        day_res = self.engine.process("what day is today")
        self.assertIn("Today is ", day_res)

    def test_safe_math(self):
        res = self.engine.process("calculate 25 * 40")
        self.assertEqual(res, "25 * 40 = 1,000")

        res = self.engine.process("what is 100 / 4")
        self.assertEqual(res, "100 / 4 = 25")

        res = self.engine.process("solve 2 ^ 8")
        self.assertEqual(res, "2 ^ 8 = 256")

    def test_smart_home_commands(self):
        toggle_res = self.engine.process("turn on living room light")
        self.assertIn("Living Room Light", toggle_res)

        temp_res = self.engine.process("set thermostat to 21")
        self.assertIn("21°C", temp_res)

        home_status = self.engine.process("smart home")
        self.assertIn("ACCESS Smart Home & Security Operating System", home_status)

    def test_reminder_command(self):
        res = self.engine.process("remind me in 10 minutes to test audio")
        self.assertIn("Reminder", res)
        self.assertIn("test audio", res)

        list_res = self.engine.process("show reminders")
        self.assertIn("test audio", list_res)

    def test_conversational_fallback(self):
        with patch.object(self.engine.local_llm, "is_available", return_value=False):
            res = self.engine.process("hello")
            self.assertTrue(any(w in res.lower() for w in ["hello", "greetings", "hi", "companion", "assist"]))

            joke = self.engine.process("tell me a joke")
            self.assertTrue(len(joke) > 10)

            about = self.engine.process("who are you")
            self.assertIn("ACCESS", about)

            jarvis = self.engine.process("are you like tony stark jarvis")
            self.assertTrue(len(jarvis) > 15)

            banglish = self.engine.process("kemon acho")
            self.assertTrue(len(banglish) > 10)

    def test_local_llm_model_autodetect(self):
        from ai.local_llm import LocalLLM

        llm = LocalLLM(model="nonexistent:1b")
        picked = llm._resolve_model(["mistral:7b", "qwen3.5:2b"])
        self.assertEqual(picked, "qwen3.5:2b")

    def test_dark_mode_off_and_no_false_shutdown(self):
        from core.router import IntentRouter

        router = IntentRouter()
        intent = router.route("turn off the dark mode")
        self.assertEqual(intent.name, "light_mode")

        intent_on = router.route("turn on the dark mode")
        self.assertEqual(intent_on.name, "dark_mode")

        res = self.engine.process("i said turn off not on")
        self.assertNotIn("Shutdown requested", res)
        self.assertIsNone(self.engine.pending_action)


if __name__ == "__main__":
    unittest.main()
