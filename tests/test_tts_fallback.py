import base64
import os
import tempfile
import unittest
from unittest.mock import patch

from pipeline import tts


class TtsFallbackTests(unittest.TestCase):
    def test_edge_success_skips_gemini(self):
        with patch.object(tts, "_edge_synthesize") as edge, \
             patch.object(tts, "_gemini_synthesize") as gemini:
            self.assertEqual(tts.synthesize("Привет", "a.mp3", "a.srt"), "edge")
        edge.assert_called_once()
        gemini.assert_not_called()

    def test_edge_failure_switches_to_gemini(self):
        with patch.object(tts, "_edge_synthesize", side_effect=RuntimeError("1006")), \
             patch.object(tts, "_gemini_synthesize") as gemini:
            self.assertEqual(tts.synthesize("Привет", "a.mp3", "a.srt", log=lambda _m: None), "gemini")
        gemini.assert_called_once()

    def test_both_engines_report_both_causes(self):
        with patch.object(tts, "_edge_synthesize", side_effect=RuntimeError("edge down")), \
             patch.object(tts, "_gemini_synthesize", side_effect=RuntimeError("gemini down")):
            with self.assertRaisesRegex(RuntimeError, "edge down.*gemini down"):
                tts.synthesize("Привет", "a.mp3", "a.srt", log=lambda _m: None)

    def test_interactions_audio_is_decoded(self):
        payload = {"steps": [{"type": "model_output", "content": [
            {"type": "text", "text": "ignore"},
            {"type": "audio", "data": base64.b64encode(b"RIFFaudio").decode()},
        ]}]}
        self.assertEqual(tts._gemini_audio(payload), b"RIFFaudio")

    def test_approximate_subtitles_cover_audio_duration(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "voice.srt")
            tts._write_approximate_srt("Раз два три четыре пять шесть семь", path, 3.5)
            with open(path, encoding="utf-8") as handle:
                content = handle.read()
        self.assertIn("00:00:00,000 -->", content)
        self.assertIn("00:00:03,500", content)
        self.assertIn("Раз два три четыре пять шесть", content)


if __name__ == "__main__":
    unittest.main()
