from unittest import TestCase

from voice import VoiceService


class VoiceServiceTests(TestCase):
    def test_configuration_is_bounded(self):
        service = VoiceService()
        service.configure(rate=500, volume=-1, microphone_index=3, voice_id="voice")
        self.assertEqual(320, service.rate)
        self.assertEqual(0.0, service.volume)
        self.assertEqual(3, service.microphone_index)
        self.assertEqual("voice", service.voice_id)

    def test_visual_formatting_is_removed_before_speech(self):
        text = VoiceService._prepare_for_speech(
            "**Open** https://example.com\n```python\nprint('hidden')\n```"
        )
        self.assertEqual("Open link Code block omitted.", text)

    def test_wake_word_extraction(self):
        self.assertEqual(VoiceService.extract_wake_command("hey access"), (True, ""))
        self.assertEqual(
            VoiceService.extract_wake_command("Hey Access, what time is it"),
            (True, "what time is it"),
        )
        self.assertEqual(
            VoiceService.extract_wake_command("ok access turn on dark mode"),
            (True, "turn on dark mode"),
        )
        self.assertEqual(VoiceService.extract_wake_command("just talking normally"), (False, ""))

    def test_sleep_and_quit_phrases_and_female_voice(self):
        self.assertTrue(VoiceService.is_sleep_phrase("Bye Access"))
        self.assertTrue(VoiceService.is_sleep_phrase("goodbye access"))
        self.assertFalse(VoiceService.is_sleep_phrase("hello world"))

        self.assertTrue(VoiceService.is_quit_phrase("Access, quit the program"))
        self.assertTrue(VoiceService.is_quit_phrase("quit the program"))
        self.assertFalse(VoiceService.is_quit_phrase("open calculator"))

        service = VoiceService()
        self.assertIn(service.voice_id, VoiceService.FEMALE_MAC_VOICES)

    def test_self_echo_detection(self):
        import time

        service = VoiceService()
        service.last_spoken_text = "Yes I can hear and process your voice commands perfectly"
        service.last_spoke_at = time.monotonic()

        self.assertTrue(
            service.is_self_echo("yes i can hear and process your voice commands")
        )
        self.assertFalse(service.is_self_echo("what is my battery level right now"))
