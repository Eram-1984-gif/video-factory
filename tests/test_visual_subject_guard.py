import unittest
from unittest.mock import patch

from pipeline import run_daily, stock_fetch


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

    def test_strict_pool_never_falls_back_to_other_wild_animals(self):
        with patch.object(stock_fetch, "fetch_clips", return_value=[]) as fetch:
            result = run_daily._topic_pool(
                run_daily.CHANNELS["funny"],
                {"id": "fun-019", "category": "wild", "subject": "Выдры"},
                60, "/tmp/mats", "9:16", lambda _msg: None,
                visual=(["otter"], ["otter"]))
        self.assertEqual(result, [])
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[0], ["otter"])
        self.assertEqual(fetch.call_args.args[1], ["otter"])

    def test_strict_pool_fails_instead_of_using_untagged_visuals(self):
        with self.assertRaisesRegex(RuntimeError, "обязательные теги"):
            run_daily._topic_pool(
                run_daily.CHANNELS["funny"],
                {"id": "fun-019", "category": "wild", "subject": "Выдры"},
                60, "/tmp/mats", "9:16", lambda _msg: None, visual=([], []))

    def test_every_funny_scene_receives_main_animal_filter(self):
        scenes = [{"text": "Выдры держатся за лапы", "queries": ["animal paws"],
                   "must_tags": ["paws"], "duration": 5}]
        with patch.object(run_daily.gemini, "make_script", return_value="текст"), \
             patch.object(run_daily.tts, "synthesize"), \
             patch.object(run_daily.stock_fetch, "clip_duration", return_value=10), \
             patch.object(run_daily.gemini, "make_visual_queries",
                          return_value=(["otter"], ["otter", "animal"])), \
             patch.object(run_daily.gemini, "make_scene_plan", return_value=scenes), \
             patch.object(run_daily.stock_fetch, "fetch_scene_clip",
                          side_effect=RuntimeError("stop after filter check")) as fetch:
            with self.assertRaisesRegex(RuntimeError, "stop after filter check"):
                run_daily.make_video(run_daily.CHANNELS["funny"],
                                     {"subject": "Выдры"}, "shorts", "/tmp/work")
        self.assertEqual(fetch.call_args.kwargs["required_tags"], ["otter"])


if __name__ == "__main__":
    unittest.main()
