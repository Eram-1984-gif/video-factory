import base64
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from pipeline import render, stock_fetch, tts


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
        self.assertIn("Раз два три четыре пять", content)
        self.assertNotIn("Раз два три четыре пять шесть", content)

    def test_long_edge_subtitles_are_split_without_losing_timing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "voice.srt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(
                    "1\n00:00:01,000 --> 00:00:05,000\n"
                    "один два три четыре пять шесть семь восемь девять десять\n")
            tts._split_long_srt(path)
            with open(path, encoding="utf-8") as handle:
                content = handle.read()
        self.assertIn("один два три четыре пять", content)
        self.assertIn("шесть семь восемь девять десять", content)
        self.assertIn("00:00:01,000 -->", content)
        self.assertIn("00:00:05,000", content)
        for block in content.strip().split("\n\n"):
            self.assertLessEqual(len(block.splitlines()[2].split()), 5)

    def test_vertical_subtitles_use_compact_font_outline_and_margin(self):
        with tempfile.TemporaryDirectory() as folder:
            srt = os.path.join(folder, "voice.srt")
            out = os.path.join(folder, "final.mp4")
            with open(srt, "w", encoding="utf-8") as handle:
                handle.write("1\n00:00:00,000 --> 00:00:02,000\nКороткая фраза\n")
            completed = Mock(returncode=0, stderr="")
            with patch.object(render.stock_fetch, "_bins",
                              return_value=("ffmpeg", "ffprobe")), \
                 patch.object(render.subprocess, "run", return_value=completed) as run:
                render._assemble([(0, 0.0, 2.0)], ["clip.mp4"], "voice.mp3",
                                 srt, out, "9:16", 2.0, lambda _msg: None)
        command = run.call_args.args[0]
        filters = command[command.index("-filter_complex") + 1]
        self.assertIn("FontSize=7", filters)
        self.assertIn("Outline=1", filters)
        self.assertIn("MarginV=35", filters)
        self.assertNotIn("FontSize=14", filters)

    def test_vertical_scene_card_keeps_text_inside_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            def completed(cmd, **_kwargs):
                with open(cmd[-1], "wb") as handle:
                    handle.write(b"x" * 6001)
                return Mock(returncode=0, stderr="")

            with patch.object(stock_fetch, "_bins",
                              return_value=("ffmpeg", "ffprobe")), \
                 patch.object(stock_fetch.subprocess, "run",
                              side_effect=completed) as run:
                result = stock_fetch.make_scene_card(
                    {"text": "На суше капибары настолько расслаблены, "
                             "что на них буквально верхом катаются птицы"},
                    folder, aspect="9:16")
        self.assertTrue(result.endswith("card_00.mp4"))
        command = run.call_args.args[0]
        subtitle_filter = command[command.index("-vf") + 1]
        self.assertIn("FontSize=10", subtitle_filter)
        self.assertIn("MarginL=45", subtitle_filter)
        self.assertIn("MarginR=45", subtitle_filter)
        self.assertNotIn("FontSize=30", subtitle_filter)

    def test_horizontal_scene_card_uses_compact_font_for_nine_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            def completed(cmd, **_kwargs):
                with open(cmd[-1], "wb") as handle:
                    handle.write(b"x" * 6001)
                return Mock(returncode=0, stderr="")

            with patch.object(stock_fetch, "_bins",
                              return_value=("ffmpeg", "ffprobe")), \
                 patch.object(stock_fetch.subprocess, "run",
                              side_effect=completed) as run:
                result = stock_fetch.make_scene_card(
                    {"text": "Длинная сцена с проверкой нижней границы кадра. " * 8},
                    folder, aspect="16:9")
        self.assertTrue(result.endswith("card_00.mp4"))
        command = run.call_args.args[0]
        subtitle_filter = command[command.index("-vf") + 1]
        self.assertIn("FontSize=16", subtitle_filter)
        self.assertIn("MarginV=80", subtitle_filter)
        self.assertNotIn("FontSize=24", subtitle_filter)


if __name__ == "__main__":
    unittest.main()
