import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from pipeline import gh_release, run_daily, stock_fetch


def _scenes(count):
    return [{"text": f"Сцена {index}", "queries": [f"object {index}"],
             "must_tags": ["object"], "duration": 5} for index in range(count)]


class VisualQualityGateTests(unittest.TestCase):
    def _patches(self, scenes, fetched):
        return (
            patch.object(run_daily.gemini, "make_script", return_value="текст"),
            patch.object(run_daily.tts, "synthesize"),
            patch.object(run_daily.stock_fetch, "clip_duration", return_value=10),
            patch.object(run_daily.gemini, "make_visual_queries", return_value=([], [])),
            patch.object(run_daily.gemini, "make_scene_plan", return_value=scenes),
            patch.object(run_daily.stock_fetch, "fetch_scene_clip", side_effect=fetched),
        )

    def test_mostly_cards_is_blocked_before_render(self):
        patches = self._patches(_scenes(3), ["/tmp/real.mp4", None, None])
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], \
             patch.object(run_daily.stock_fetch, "make_scene_card") as card, \
             patch.object(run_daily.render, "render_scenes") as render:
            with self.assertRaisesRegex(RuntimeError, "подходящих материалов 1/3"):
                run_daily.make_video(run_daily.CHANNELS["facts"], {"subject": "Тест"},
                                     "shorts", "/tmp/work")
        card.assert_not_called()
        render.assert_not_called()

    def test_missing_scene_plan_is_blocked_instead_of_full_video_card(self):
        patches = self._patches([], [])
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], \
             patch.object(run_daily.stock_fetch, "make_scene_card") as card, \
             patch.object(run_daily.render, "render_scenes") as render:
            with self.assertRaisesRegex(RuntimeError, "план сцен недоступен"):
                run_daily.make_video(run_daily.CHANNELS["movies"], {"subject": "Тест"},
                                     "shorts", "/tmp/work")
        card.assert_not_called()
        render.assert_not_called()

    def test_half_real_scenes_may_use_distinct_infographics(self):
        patches = self._patches(_scenes(2), ["/tmp/real.mp4", None])
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], \
             patch.object(run_daily.stock_fetch, "make_scene_card",
                          return_value="/tmp/info.mp4") as card, \
             patch.object(run_daily.render, "render_scenes") as render:
            result = run_daily.make_video(run_daily.CHANNELS["movies"], {"subject": "Тест"},
                                          "shorts", "/tmp/work")
        self.assertEqual(result, "/tmp/work/final_shorts.mp4")
        self.assertTrue(card.call_args.kwargs["infographic"])
        self.assertEqual(card.call_args.kwargs["total"], 2)
        self.assertEqual(render.call_args.args[0],
                         [(["/tmp/real.mp4"], 5), (["/tmp/info.mp4"], 5)])

    def test_topic_fallback_is_passed_to_scene_fetch(self):
        scenes = _scenes(2)
        patches = self._patches(scenes, ["/tmp/real.mp4", "/tmp/real.mp4"])
        with patches[0], patches[1], patches[2], \
             patch.object(run_daily.gemini, "make_visual_queries",
                          return_value=(["human brain"], ["brain"])), \
             patches[4], patches[5] as fetch, \
             patch.object(run_daily.stock_fetch, "make_scene_card"), \
             patch.object(run_daily.render, "render_scenes"):
            run_daily.make_video(run_daily.CHANNELS["facts"], {"subject": "Тест"},
                                 "shorts", "/tmp/work")
        self.assertEqual(fetch.call_args.kwargs["required_tags"], ["brain"])
        self.assertEqual(fetch.call_args.kwargs["fallback"],
                         (["human brain"], ["brain"]))

    def test_infographics_have_short_labels_and_different_palettes(self):
        with tempfile.TemporaryDirectory() as folder:
            subtitles = []
            colors = []

            def completed(cmd, cwd=None, **_kwargs):
                stem = os.path.splitext(os.path.basename(cmd[-1]))[0]
                with open(os.path.join(cwd, stem + ".srt"), encoding="utf-8") as handle:
                    subtitles.append(handle.read())
                colors.append(next(part for part in cmd if part.startswith("color=c=")))
                with open(cmd[-1], "wb") as handle:
                    handle.write(b"x" * 6001)
                return Mock(returncode=0, stderr="")

            with patch.object(stock_fetch, "_bins", return_value=("ffmpeg", "ffprobe")), \
                 patch.object(stock_fetch.subprocess, "run", side_effect=completed):
                for index in range(2):
                    stock_fetch.make_scene_card(
                        {"text": "Очень длинный текст сцены, который нельзя целиком повторять "
                                 "на тёмной карточке вместо нормального визуального ряда"},
                        folder, index=index, total=4, infographic=True)
        self.assertNotEqual(colors[0], colors[1])
        self.assertIn("СЦЕНА 1/4", subtitles[0])
        self.assertIn("СЦЕНА 2/4", subtitles[1])
        self.assertNotIn("вместо нормального визуального ряда", subtitles[0])


class SceneFallbackTests(unittest.TestCase):
    """Второй проход fetch_scene_clip по главному объекту темы."""

    def _hit(self):
        return {"id": "v1", "url": "https://example.test/v.mp4",
                "provider": "pixabay", "tags": "brain, neurology, human",
                "duration": 12, "width": 1280, "height": 720}

    def _patches(self, fallback_queries):
        def search(queries, per_page, collect, log):
            if list(queries) == list(fallback_queries):
                collect([self._hit()])
        return (
            patch.object(stock_fetch, "_search_video_sources", side_effect=search),
            patch.object(stock_fetch, "_fetch_photos", return_value=([], 0.0)),
            patch.object(stock_fetch, "_download", return_value=True),
            patch.object(stock_fetch, "_brightness", return_value=None),
        )

    def test_fallback_finds_clip_of_main_subject(self):
        scene = {"text": "Нейроны общаются электрическими импульсами",
                 "queries": ["neuron synapse"], "must_tags": ["synapse"]}
        patches = self._patches(["human brain"])
        with tempfile.TemporaryDirectory() as folder, \
             patches[0], patches[1], patches[2], patches[3]:
            used = set()
            clip = stock_fetch.fetch_scene_clip(
                scene, folder, used, required_tags=["brain"],
                fallback=(["human brain"], ["brain"]), log=lambda _m: None)
        self.assertTrue(clip.endswith("scene_v1.mp4"))
        self.assertIn("v1", used)

    def test_fallback_returns_none_when_topic_search_also_empty(self):
        scene = {"text": "Нейроны общаются электрическими импульсами",
                 "queries": ["neuron synapse"], "must_tags": ["synapse"]}
        patches = self._patches(["ничего не совпадёт"])
        logs = []
        with tempfile.TemporaryDirectory() as folder, \
             patches[0], patches[1], patches[2], patches[3]:
            clip = stock_fetch.fetch_scene_clip(
                scene, folder, set(), required_tags=["brain"],
                fallback=(["human brain"], ["brain"]), log=logs.append)
        self.assertIsNone(clip)
        self.assertTrue(any("не нашлось" in line for line in logs))

    def test_without_fallback_scene_still_returns_none(self):
        scene = {"text": "Нейроны общаются электрическими импульсами",
                 "queries": ["neuron synapse"], "must_tags": ["synapse"]}
        patches = self._patches(["human brain"])
        with tempfile.TemporaryDirectory() as folder, \
             patches[0], patches[1], patches[2], patches[3]:
            clip = stock_fetch.fetch_scene_clip(
                scene, folder, set(), required_tags=["brain"],
                log=lambda _m: None)
        self.assertIsNone(clip)


class LongOnlyRecoveryTests(unittest.TestCase):
    def _marker(self):
        return {
            "schema_version": 1,
            "content_id": "20261231:facts:space-010",
            "channel": "facts", "day": "20261231", "topic_id": "space-010",
            "urls": {}, "platforms": {"github_shorts": "asset", "rutube_shorts": "r1"},
            "errors": {"long": "generation failed"}, "status": "partial",
        }

    def test_partial_marker_recovers_only_long_and_preserves_original_state(self):
        with tempfile.TemporaryDirectory() as folder:
            topics_path = os.path.join(folder, "topics.json")
            topic = {"id": "space-010", "category": "space", "subject": "Космос", "used": True}
            with open(topics_path, "w", encoding="utf-8") as handle:
                json.dump({"topics": [topic]}, handle)
            with patch.dict(run_daily.CHANNELS["facts"], {"topics": topics_path}), \
                 patch.object(run_daily, "ROOT", folder), \
                 patch.object(run_daily.gh_release, "read_daily_marker", return_value=self._marker()), \
                 patch.object(run_daily.gh_release, "long_recovery_exists", return_value=False), \
                 patch.object(run_daily.gemini, "make_metadata",
                              return_value={"title": "Космос", "description": "", "hashtags": "#shorts #космос"}), \
                 patch.object(run_daily, "make_video", return_value="/tmp/long.mp4") as make, \
                 patch.object(run_daily, "_publish_version",
                              return_value=("yt", {"long": "https://youtu.be/yt"},
                                            {"github_long": "asset"}, {})) as publish, \
                 patch.object(run_daily.gh_release, "mark_long_recovery_pending") as pending, \
                 patch.object(run_daily.gh_release, "mark_long_recovery_success") as success, \
                 patch.object(run_daily.gh_release, "clear_long_recovery_pending") as clear:
                self.assertTrue(run_daily.recover_missing_long("facts", "20261231"))
            self.assertEqual(make.call_args.args[2], "long")
            self.assertEqual(publish.call_args.args[2], "long")
            pending.assert_called_once()
            success.assert_called_once()
            clear.assert_called_once()
            with open(topics_path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["topics"], [topic])

    def test_completed_recovery_blocks_repeat_before_generation(self):
        with patch.object(run_daily.gh_release, "read_daily_marker", return_value=self._marker()), \
             patch.object(run_daily.gh_release, "long_recovery_exists",
                          side_effect=lambda _c, _d, kind: kind == "success"), \
             patch.object(run_daily, "make_video") as make:
            self.assertFalse(run_daily.recover_missing_long("facts", "20261231"))
        make.assert_not_called()

    def test_full_marker_does_not_start_recovery(self):
        marker = self._marker()
        marker["errors"] = {"youtube_shorts": "invalid_grant"}
        with patch.object(run_daily.gh_release, "read_daily_marker", return_value=marker), \
             patch.object(run_daily.gh_release, "long_recovery_exists") as recovery, \
             patch.object(run_daily, "make_video") as make:
            self.assertFalse(run_daily.recover_missing_long("facts", "20261231"))
        recovery.assert_not_called()
        make.assert_not_called()

    def test_recovery_result_uses_separate_long_only_marker(self):
        with patch.object(gh_release, "upload_text_asset") as upload:
            gh_release.mark_long_recovery_success(
                "facts", "20261231", "space-010", {"long": "yt"},
                platforms={"github_long": "asset"}, log=lambda _m: None)
        payload = json.loads(upload.call_args.args[0])
        self.assertEqual(upload.call_args.args[1],
                         "20261231_facts_long_recovery_success.json")
        self.assertEqual(payload["scope"], "long_only")
        self.assertEqual(payload["status"], "success")

    def test_read_marker_is_non_destructive(self):
        release = {"assets": [{"name": "20261231_facts_success.json",
                               "browser_download_url": "https://download.test/marker"}]}
        with patch.object(gh_release, "_repo_token", return_value=("owner/repo", "token")), \
             patch.object(gh_release, "_get_release", return_value=release), \
             patch.object(gh_release, "_req", return_value=self._marker()) as request:
            result = gh_release.read_daily_marker("facts", "20261231")
        self.assertEqual(result["topic_id"], "space-010")
        request.assert_called_once()
        self.assertEqual(request.call_args.args[0], "GET")


if __name__ == "__main__":
    unittest.main()
