import unittest
from unittest.mock import patch

from pipeline import run_daily, stock_fetch


CHANNEL_CASES = {
    "funny": ("wild", "Выдры", "otter", "animal", "paws"),
    "facts": ("space", "Галактика Андромеды", "galaxy", "space", "spiral"),
    "movies": ("facts", "Съёмки «Титаника»", "ship", "movie", "ocean"),
}


def _hit(video_id, tags):
    return {"id": video_id, "tags": tags, "duration": 10,
            "videos": {"medium": {"url": f"https://video.test/{video_id}.mp4",
                                  "width": 720, "height": 1280}}}


class VisualSubjectGuardTests(unittest.TestCase):
    def test_otter_requirement_rejects_cat_even_when_scene_tags_match(self):
        hits = [_hit(1, "cat, paws, animal"),
                _hit(2, "otter, paws, animal"),
                _hit(3, "otter, water, animal")]
        candidates = stock_fetch._candidates(
            hits, ["paws"], True, set(), required_tags=["otter"])
        self.assertEqual([item[4] for item in candidates], [2])

    def test_every_video_channel_uses_strict_topic_visuals(self):
        self.assertEqual(set(CHANNEL_CASES), set(run_daily.CHANNELS))
        for name, channel in run_daily.CHANNELS.items():
            with self.subTest(channel=name):
                self.assertTrue(channel.get("strict_topic_visuals"))

    def test_strict_pool_never_falls_back_to_general_category(self):
        for name, (category, subject, required, _generic, _scene) in CHANNEL_CASES.items():
            with self.subTest(channel=name), \
                 patch.object(stock_fetch, "fetch_clips", return_value=[]) as fetch:
                result = run_daily._topic_pool(
                    run_daily.CHANNELS[name],
                    {"id": f"{name}-test", "category": category, "subject": subject},
                    60, "/tmp/mats", "9:16", lambda _msg: None,
                    visual=([required], [required]))
                self.assertEqual(result, [])
                fetch.assert_called_once()
                self.assertEqual(fetch.call_args.args[0], [required])
                self.assertEqual(fetch.call_args.args[1], [required])

    def test_strict_pool_fails_instead_of_using_untagged_visuals(self):
        for name, (category, subject, _required, _generic, _scene) in CHANNEL_CASES.items():
            with self.subTest(channel=name), \
                 self.assertRaisesRegex(RuntimeError, "обязательные теги"):
                run_daily._topic_pool(
                    run_daily.CHANNELS[name],
                    {"id": f"{name}-test", "category": category, "subject": subject},
                    60, "/tmp/mats", "9:16", lambda _msg: None, visual=([], []))

    def test_every_scene_of_every_channel_receives_main_subject_filter(self):
        for name, (_category, subject, required, generic, scene_tag) in CHANNEL_CASES.items():
            scenes = [{"text": subject, "queries": [f"{generic} {scene_tag}"],
                       "must_tags": [scene_tag], "duration": 5}]
            with self.subTest(channel=name), \
                 patch.object(run_daily.gemini, "make_script", return_value="текст"), \
                 patch.object(run_daily.tts, "synthesize"), \
                 patch.object(run_daily.stock_fetch, "clip_duration", return_value=10), \
                 patch.object(run_daily.gemini, "make_visual_queries",
                              return_value=([required], [required, generic])), \
                 patch.object(run_daily.gemini, "make_scene_plan", return_value=scenes), \
                 patch.object(run_daily.stock_fetch, "fetch_scene_clip",
                              side_effect=RuntimeError("stop after filter check")) as fetch:
                with self.assertRaisesRegex(RuntimeError, "stop after filter check"):
                    run_daily.make_video(run_daily.CHANNELS[name],
                                         {"subject": subject}, "shorts", "/tmp/work")
                self.assertEqual(fetch.call_args.kwargs["required_tags"], [required])


if __name__ == "__main__":
    unittest.main()
