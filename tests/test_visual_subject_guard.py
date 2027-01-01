import os
import unittest
from unittest.mock import Mock, patch

from pipeline import gemini, run_daily, stock_fetch


CHANNEL_CASES = {
    "funny": ("wild", "Выдры", "otter", "animal", "paws"),
    "facts": ("space", "Галактика Андромеды", "galaxy", "space", "spiral"),
    "movies": ("facts", "Съёмки «Титаника»", "ship", "movie", "ocean"),
}


def _hit(video_id, tags):
    return {"id": video_id, "tags": tags, "duration": 10,
            "videos": {"medium": {"url": f"https://video.test/{video_id}.mp4",
                                  "width": 720, "height": 1280}}}


def _scene(subject="Выдры"):
    return {"text": subject, "queries": ["otter paws"],
            "must_tags": ["paws"], "duration": 5}


class VisualSubjectGuardTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(
            gemini, "research_sources",
            return_value=["https://example.com/verified-article"])
        patcher.start()
        self.addCleanup(patcher.stop)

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
        for name, (category, subject, required, _generic, _scene_tag) in CHANNEL_CASES.items():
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

    def test_missing_subject_tags_continue_with_category_and_all_sources(self):
        for name, (category, subject, _required, _generic, _scene_tag) in CHANNEL_CASES.items():
            channel = run_daily.CHANNELS[name]
            with self.subTest(channel=name), \
                 patch.object(stock_fetch, "fetch_clips",
                              return_value=["/tmp/fallback.mp4"]) as fetch:
                result = run_daily._topic_pool(
                    channel, {"id": f"{name}-test", "category": category, "subject": subject},
                    60, "/tmp/mats", "9:16", lambda _msg: None, visual=([], []))
                self.assertEqual(result, ["/tmp/fallback.mp4"])
                self.assertEqual(fetch.call_args.args[0],
                                 [t.strip() for t in channel["terms"][category].split(",")])
                self.assertEqual(fetch.call_args.args[1], channel["tags"][category])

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

    def test_unknown_main_subject_does_not_stop_scene_generation(self):
        for name, (_category, subject, _required, _generic, _scene_tag) in CHANNEL_CASES.items():
            channel = run_daily.CHANNELS[name]
            with self.subTest(channel=name), \
                 patch.object(run_daily.gemini, "make_script", return_value="текст"), \
                 patch.object(run_daily.tts, "synthesize"), \
                 patch.object(run_daily.stock_fetch, "clip_duration", return_value=10), \
                 patch.object(run_daily.gemini, "make_visual_queries", return_value=([], [])), \
                 patch.object(run_daily.gemini, "make_scene_plan", return_value=[_scene(subject)]), \
                 patch.object(run_daily.stock_fetch, "fetch_scene_clip",
                              side_effect=RuntimeError("scene provider reached")) as fetch:
                with self.assertRaisesRegex(RuntimeError, "scene provider reached"):
                    run_daily.make_video(run_daily.CHANNELS[name],
                                         {"subject": subject}, "shorts", "/tmp/work")
                self.assertIsNone(fetch.call_args.kwargs["required_tags"])

    def test_photo_candidates_keep_scene_and_subject_filters(self):
        hits = [stock_fetch._photo("test", 1, "https://img.test/cat.jpg", 720, 1280,
                                   "cat, paws, animal", "cat"),
                stock_fetch._photo("test", 2, "https://img.test/otter.jpg", 720, 1280,
                                   "otter, paws, animal", "otter")]
        candidates = stock_fetch._photo_candidates(
            hits, ["paws"], True, set(), required_tags=["otter"])
        self.assertEqual([h["id"] for h in candidates], ["test_2"])

    def test_panda_requirement_rejects_red_panda_video_despite_shared_tag(self):
        for required in (["panda"], ["giant panda"]):
            with self.subTest(required=required):
                hits = [_hit(1, "red-panda, panda, animal, wilderness"),
                        _hit(2, "giant panda, panda, bear, animal")]
                candidates = stock_fetch._candidates(
                    hits, ["animal"], True, set(), required_tags=required)
                self.assertEqual([item[4] for item in candidates], [2])

    def test_panda_requirement_rejects_red_panda_photo_despite_shared_tag(self):
        for required in (["panda"], ["giant panda"]):
            with self.subTest(required=required):
                hits = [stock_fetch._photo(
                            "pixabay", 8372704, "https://img.test/red.jpg", 720, 1280,
                            "red panda, panda, animal, wilderness", "red panda"),
                        stock_fetch._photo(
                            "pixabay", 2, "https://img.test/giant.jpg", 720, 1280,
                            "giant panda, panda, bear, animal", "giant panda")]
                candidates = stock_fetch._photo_candidates(
                    hits, ["animal"], True, set(), required_tags=required)
                self.assertEqual([h["id"] for h in candidates], ["pixabay_2"])

    def test_photo_provider_chain_continues_after_service_failure(self):
        def broken(*_args, **_kwargs):
            raise RuntimeError("HTTP 429")

        photo = stock_fetch._photo("working", 2, "https://img.test/otter.jpg",
                                   720, 1280, "otter, paws", "credit")
        working = Mock(return_value=[photo])
        with patch.object(stock_fetch, "_photo_sources",
                          return_value=[("Broken", broken), ("Working", working)]), \
             patch.object(stock_fetch, "_photo_to_clip", return_value="/tmp/photo.mp4"):
            paths, total = stock_fetch._fetch_photos(
                ["otter"], ["paws"], "/tmp/mats", required_tags=["otter"],
                log=lambda _msg: None)
        self.assertEqual(paths, ["/tmp/photo.mp4"])
        self.assertEqual(total, stock_fetch.PHOTO_SECONDS)
        working.assert_called_once()

    def test_scene_switches_from_empty_video_search_to_photos(self):
        with patch.object(stock_fetch, "_video_sources", return_value=[]), \
             patch.object(stock_fetch, "_fetch_photos",
                          return_value=(["/tmp/photo.mp4"], 8)) as photos:
            result = stock_fetch.fetch_scene_clip(
                _scene(), "/tmp/mats", required_tags=["otter"], log=lambda _msg: None)
            self.assertEqual(result, "/tmp/photo.mp4")
            self.assertEqual(photos.call_args.kwargs["required_tags"], ["otter"])

    def test_general_pool_can_use_photos_without_pixabay_key(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(stock_fetch, "_video_sources", return_value=[]), \
             patch.object(stock_fetch, "_fetch_photos",
                          return_value=(["/tmp/photo.mp4"], 8)) as photos:
            result = stock_fetch.fetch_clips(
                ["otter"], ["otter"], 30, "/tmp/mats", log=lambda _msg: None)
            self.assertEqual(result, ["/tmp/photo.mp4"])
            self.assertEqual(photos.call_args.args[0], ["otter"])
    def test_wow_signal_rejects_railway_and_accepts_radio_astronomy(self):
        scene = {"text": "Радиотелескоп принял сигнал «Вау»",
                 "queries": ["Wow signal", "Big Ear"], "must_tags": ["signal"]}
        hits = [_hit(1, "railway signal, train, locomotive"),
                _hit(2, "radio telescope, observatory, Big Ear"),
                _hit(3, "traffic light, signal system")]
        candidates = stock_fetch._candidates(
            hits, scene["must_tags"], True, set(), scene=scene)
        self.assertEqual([item[4] for item in candidates], [2])

    def test_scene_requires_every_specific_tag_not_just_one(self):
        scene = {"text": "Полиция вошла в дом Эда Гейна",
                 "queries": ["Ed Gein police"], "must_tags": ["ed gein", "police"]}
        hits = [_hit(1, "police, clown, toy"),
                _hit(2, "ed gein, police, historical crime")]
        candidates = stock_fetch._candidates(
            hits, scene["must_tags"], True, set(), scene=scene)
        self.assertEqual([item[4] for item in candidates], [2])

    def test_ambiguous_movie_tag_does_not_authorise_computer_crash(self):
        scene = {"text": "Голливудские сценаристы подглядывают в реальность",
                 "queries": ["movie screenplay"], "must_tags": ["movie"]}
        hits = [_hit(1, "movie, computer, system crash"),
                _hit(2, "movie, cinema, camera")]
        candidates = stock_fetch._candidates(
            hits, scene["must_tags"], True, set(), scene=scene)
        self.assertEqual(candidates, [])
        self.assertEqual(stock_fetch.specific_subject_tags(
            ["movie", "space", "animal", "giant panda"]), ["giant panda"])

    def test_missing_scene_becomes_card_without_topic_pool_reuse(self):
        scenes = [{"text": "Первая сцена", "queries": ["first"],
                   "must_tags": ["first"], "duration": 5},
                  {"text": "Вторая сцена", "queries": ["second"],
                   "must_tags": ["second"], "duration": 5}]
        with patch.object(run_daily.gemini, "make_script", return_value="текст"), \
             patch.object(run_daily.tts, "synthesize"), \
             patch.object(run_daily.stock_fetch, "clip_duration", return_value=10), \
             patch.object(run_daily.gemini, "make_visual_queries", return_value=([], [])), \
             patch.object(run_daily.gemini, "make_scene_plan", return_value=scenes), \
             patch.object(run_daily.stock_fetch, "fetch_scene_clip",
                          side_effect=["/tmp/first.mp4", None]), \
             patch.object(run_daily.stock_fetch, "make_scene_card",
                          return_value="/tmp/card.mp4") as card, \
             patch.object(run_daily, "_topic_pool") as pool, \
             patch.object(run_daily.render, "render_scenes") as render:
            result = run_daily.make_video(
                run_daily.CHANNELS["movies"], {"subject": "Тест"}, "shorts", "/tmp/work")
        self.assertEqual(result, "/tmp/work/final_shorts.mp4")
        card.assert_called_once()
        pool.assert_not_called()
        plans = render.call_args.args[0]
        self.assertEqual(plans, [(["/tmp/first.mp4"], 5), (["/tmp/card.mp4"], 5)])

    def test_giant_panda_requirement_rejects_alien_composite(self):
        hits = [_hit(1, "giant panda, panda, alien, extraterrestrial, animal"),
                _hit(2, "giant panda, panda, bear, snow, animal")]
        candidates = stock_fetch._candidates(
            hits, ["animal"], True, set(), required_tags=["giant panda"])
        self.assertEqual([item[4] for item in candidates], [2])

        photos = [stock_fetch._photo(
                      "pixabay", 1, "https://img.test/alien.jpg", 720, 1280,
                      "giant panda, panda, alien, extraterrestrial, animal", "alien"),
                  stock_fetch._photo(
                      "pixabay", 2, "https://img.test/panda.jpg", 720, 1280,
                      "giant panda, panda, bear, snow, animal", "panda")]
        candidates = stock_fetch._photo_candidates(
            photos, ["animal"], True, set(), required_tags=["giant panda"])
        self.assertEqual([item["id"] for item in candidates], ["pixabay_2"])

    def test_real_iss_scene_rejects_futuristic_station_alien_landscape_and_bird(self):
        scenes = [
            {"text": "Международная космическая станция движется по орбите",
             "queries": ["International Space Station", "ISS orbit"],
             "must_tags": ["station"]},
            {"text": "Экипаж МКС смотрит в иллюминатор",
             "queries": ["ISS window"], "must_tags": ["station"]},
        ]
        bad_tags = (
            "international space station, futuristic, sci fi",
            "international space station, alien landscape, extraterrestrial",
            "international space station, bird, window",
        )
        for scene in scenes:
            for tags in bad_tags:
                with self.subTest(scene=scene["text"], tags=tags):
                    candidates = stock_fetch._candidates(
                        [_hit(1, tags)], ["station"], True, set(),
                        required_tags=["international space station"], scene=scene)
                    self.assertEqual(candidates, [])
            good = stock_fetch._candidates(
                [_hit(2, "international space station, earth, orbit")],
                ["station"], True, set(),
                required_tags=["international space station"], scene=scene)
            self.assertEqual([item[4] for item in good], [2])

    def test_red_fox_scene_rejects_arctic_fox_but_accepts_red_fox(self):
        scenes = [
            {"text": "Зимняя охота рыжих хищниц", "queries": ["red fox snow"],
             "must_tags": ["fox"]},
            {"text": "Рыжая лиса ныряет в сугроб", "queries": ["fox snow"],
             "must_tags": ["fox"]},
        ]
        for scene in scenes:
            with self.subTest(scene=scene["text"]):
                hits = [_hit(1, "arctic fox, white fox, snow"),
                        _hit(2, "red fox, fox, snow")]
                candidates = stock_fetch._candidates(
                    hits, ["fox"], True, set(), required_tags=["fox"], scene=scene)
                self.assertEqual([item[4] for item in candidates], [2])

    def test_amityville_paranormal_claim_is_not_allowed_as_real_event(self):
        subject = "5 ужасов, основанных на реальных событиях"
        paranormal = ("Семья Амитвилля переехала в дом, где их ждало нечто живое, "
                      "и это нечто до сих пор ждёт нового хозяина.")
        self.assertTrue(gemini.script_fact_issues(subject, paranormal))
        neutral = ("История семьи Амитвилля легла в основу книги и фильма; "
                   "свидетельства семьи остаются спорными.")
        self.assertFalse(gemini.script_fact_issues(subject, neutral))

    def test_confirmed_exorcist_year_and_invented_classified_story_are_blocked(self):
        subject = "5 ужасов, основанных на реальных событиях"
        wrong_year = "В основу Экзорциста легла история мальчика в 1940 году."
        self.assertTrue(gemini.script_fact_issues(subject, wrong_year))
        self.assertFalse(gemini.script_fact_issues(
            subject, "В основу Экзорциста легла история мальчика в 1949 году."))
        invented = ("Официальное расследование было засекречено спецслужбами США, "
                    "а документы до сих пор не подлежат огласке.")
        self.assertTrue(gemini.script_fact_issues(subject, invented))

    def test_short_length_is_no_longer_returned_without_fact_review(self):
        short = "Слишком короткий ответ"
        with patch.object(gemini, "_call", return_value=short), \
             patch.object(gemini, "review_script") as review:
            with self.assertRaisesRegex(RuntimeError, "достаточной длины"):
                gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        review.assert_not_called()

    def test_fact_review_feedback_is_sent_to_the_next_generation_attempt(self):
        first = "Первый вариант сценария. " * 65
        second = "Исправленный вариант сценария. " * 65
        with patch.object(gemini, "_call", side_effect=[first, second]) as call, \
             patch.object(gemini, "review_script",
                          side_effect=[["Исправь дату на 1949 год"], []]):
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, second.strip())
        self.assertEqual(call.call_count, 2)
        retry_prompt = call.call_args_list[1].args[0]
        self.assertIn("Предыдущая версия отклонена", retry_prompt)
        self.assertIn("Исправь дату на 1949 год", retry_prompt)

    def test_short_answer_retry_restores_required_length(self):
        short = "Слишком короткий ответ"
        full = "Полный вариант сценария. " * 65
        with patch.object(gemini, "_call", side_effect=[short, full]) as call, \
             patch.object(gemini, "review_script", return_value=[]):
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, full.strip())
        retry_prompt = call.call_args_list[1].args[0]
        self.assertIn("только 3 слов", retry_prompt)
        self.assertIn("110-120 слов", retry_prompt)


if __name__ == "__main__":
    unittest.main()
