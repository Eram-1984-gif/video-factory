import json
import unittest
from unittest.mock import patch

from pipeline import gemini, tts


class ContentQualityTests(unittest.TestCase):
    def test_expected_list_count_reads_digits_and_russian_words(self):
        self.assertEqual(gemini.expected_list_count("[space] 6 планет за пределами Солнечной системы"), 6)
        self.assertEqual(gemini.expected_list_count("Пять фильмов о съёмках"), 5)
        self.assertIsNone(gemini.expected_list_count("События 1949 года"))

    def test_list_script_requires_exact_unique_verbatim_items(self):
        payload = json.dumps({
            "script": "Первый фильм — «Ворон». Второй фильм — «Рассвет». "
                      + "Достоверные подробности. " * 20,
            "items": ["Ворон", "Рассвет"],
        }, ensure_ascii=False)
        script, items = gemini._parse_list_script(payload, 2)
        self.assertIn("«Ворон»", script)
        self.assertEqual(items, ["Ворон", "Рассвет"])
        with self.assertRaisesRegex(ValueError, "ровно 3"):
            gemini._parse_list_script(payload, 3)
        duplicate = json.dumps({"script": "Ворон и Ворон", "items": ["Ворон", "Ворон"]}, ensure_ascii=False)
        with self.assertRaisesRegex(ValueError, "повторяться"):
            gemini._parse_list_script(duplicate, 2)

    def test_list_items_match_despite_russian_inflection(self):
        # Названия из items могут стоять в тексте в другом падеже —
        # это не потеря объекта (падение Movies: «отеле Стэнли» vs «отель Стэнли»).
        payload = json.dumps({
            "script": "История семьи в отеле Стэнли. О кровоснабжении мозга "
                      "и его нейронах рассказываем дальше. "
                      + "Достоверные подробности. " * 10,
            "items": ["семья", "отель Стэнли", "кровоснабжение"],
        }, ensure_ascii=False)
        script, items = gemini._parse_list_script(payload, 3)
        self.assertEqual(items, ["семья", "отель Стэнли", "кровоснабжение"])

    def test_list_items_reject_hallucinated_and_misspelled_names(self):
        with self.assertRaisesRegex(ValueError, "Уилл Смит"):
            gemini._parse_list_script(json.dumps({
                "script": "Теории о фильме с Джеком Николсоном и Шелли Дювалл. "
                          + "Достоверная деталь. " * 10,
                "items": ["Уилл Смит", "Джек Николсон"],
            }, ensure_ascii=False), 2)
        with self.assertRaisesRegex(ValueError, "магкая"):
            gemini._parse_list_script(json.dumps({
                "script": "Мягкая оболочка мозга защищает его. "
                          + "Достоверная деталь. " * 10,
                "items": ["магкая оболочка", "мозг"],
            }, ensure_ascii=False), 2)

    def test_item_in_text_matches_word_roots(self):
        self.assertTrue(gemini._item_in_text("отель Стэнли", "мы в отеле Стэнли"))
        self.assertTrue(gemini._item_in_text("семья", "своей семьёй"))
        self.assertFalse(gemini._item_in_text("семья", "о семинаре и встрече"))
        self.assertFalse(gemini._item_in_text("Уилл Смит", "Джек Николсон играет"))

    def test_scene_plan_accepts_inflected_item_names(self):
        scenes = [
            {"text": "Вступление", "queries": ["film set"], "must_tags": ["film"], "item": ""},
            {"text": "Семья Торренс", "queries": ["hotel corridor"], "must_tags": ["hotel"], "item": "семье"},
            {"text": "Отель", "queries": ["empty hotel"], "must_tags": ["hotel"], "item": "отеле Стэнли"},
            {"text": "Финал", "queries": ["cinema"], "must_tags": ["cinema"], "item": ""},
        ]
        structured = gemini.ScriptText(
            "Две истории. Семья Торренс в отеле Стэнли. Финал.",
            2, ["семья", "отель Стэнли"])
        with patch.object(gemini, "_call", return_value=json.dumps(scenes, ensure_ascii=False)):
            result = gemini.make_scene_plan(structured, 50, log=lambda _m: None)
        self.assertEqual(len(result), 4)

    def test_list_generation_uses_json_and_rejects_wrong_count(self):
        complete = json.dumps({
            "script": "«Ворон» и «Рассвет». " + "Достоверная деталь. " * 35,
            "items": ["Ворон", "Рассвет"],
        }, ensure_ascii=False)
        with patch.object(gemini, "research_sources", return_value=["https://example.com/source"]), \
             patch.object(gemini, "_call", return_value=complete) as call, \
             patch.object(gemini, "review_script", return_value=[]):
            result = gemini.make_script("2 фильма о съёмках", "Стиль", log=lambda _m: None)
        self.assertIn("«Ворон»", result)
        self.assertEqual(result.expected_count, 2)
        self.assertEqual(result.items, ["Ворон", "Рассвет"])
        self.assertTrue(call.call_args.kwargs["json_mode"])
        self.assertTrue(call.call_args.kwargs["grounded"])

    def test_false_positive_koi_and_mangled_catalog_names_are_blocked(self):
        self.assertTrue(gemini.script_fact_issues(
            "6 экзопланет", "В список включена KOI-4414.01 b."))
        self.assertTrue(gemini.script_fact_issues(
            "6 экзопланет", "Космос четыре тысячи четыреста четырнадцать целых одна десятая бэ."))
        self.assertTrue(gemini.script_fact_issues(
            "6 экзопланет", "Глизе пятьсот восемьдесят один целая с."))
        self.assertFalse(gemini.script_fact_issues(
            "6 экзопланет", "Kepler-186 f и Gliese 581 c упомянуты с оговорками."))

    def test_spoken_text_does_not_change_display_script(self):
        original = "KOI-5715.01 b, Kepler-186 f и Gliese 581 c"
        spoken = tts.spoken_text(original)
        self.assertIn("кей оу ай", spoken)
        self.assertIn("Кеплер", spoken)
        self.assertIn("Глизе", spoken)
        self.assertIn("бэ", spoken)
        self.assertEqual(original, "KOI-5715.01 b, Kepler-186 f и Gliese 581 c")
        with patch.object(tts, "_edge_synthesize") as edge, \
             patch.object(tts, "_restore_display_subtitles") as restore:
            self.assertEqual(tts.synthesize(original, "a.mp3", "a.srt"), "edge")
        self.assertEqual(edge.call_args.args[0], spoken)
        self.assertEqual(restore.call_args.args[0], original)
        self.assertEqual(restore.call_args.args[1], spoken)

    def test_metadata_with_wrong_count_falls_back_to_subject(self):
        subject = "5 фильмов о съёмках"
        fallback = lambda value: {"title": value, "description": "Описание"}
        generated = json.dumps({"title": "4 фильма о съёмках", "description": "Описание"})
        with patch.object(gemini, "_call", return_value=generated):
            result = gemini.make_metadata(subject, "Канал", "кино", fallback)
        self.assertEqual(result["title"], subject)

    def test_long_script_falls_back_to_three_fully_reviewed_parts(self):
        short = "Короткий ответ. " + "слово " * 100
        parts = [f"Часть {index}. " + "слово " * 84 for index in range(1, 4)]
        with patch.object(gemini, "research_sources", return_value=["https://example.com/source"]), \
             patch.object(gemini, "_call", side_effect=[short] * 4 + parts) as call, \
             patch.object(gemini, "review_script", return_value=[]) as review:
            result = gemini.make_script("Тема", "Стиль", kind="long", log=lambda _m: None)
        self.assertEqual(result, " ".join(part.strip() for part in parts))
        self.assertEqual(call.call_count, 7)
        review.assert_called_once()
        for item in call.call_args_list:
            self.assertTrue(item.kwargs["grounded"])

    def test_long_part_retry_recovers_from_degenerate_response(self):
        short = "Короткий ответ. " + "слово " * 100
        part = "Содержательная часть. " + "слово " * 84
        degenerate = "Обрыв."
        with patch.object(gemini, "research_sources", return_value=["https://example.com/source"]), \
             patch.object(gemini, "_call",
                          side_effect=[short] * 4 + [part, degenerate, part, part]) as call, \
             patch.object(gemini, "review_script", return_value=[]):
            result = gemini.make_script("Тема", "Стиль", kind="long", log=lambda _m: None)
        self.assertEqual(result, " ".join([part.strip()] * 3))
        self.assertEqual(call.call_count, 8)

    def test_long_part_retry_still_fails_after_three_degenerate_parts(self):
        short = "Короткий ответ. " + "слово " * 100
        degenerate = "Обрыв."
        part = "Содержательная часть. " + "слово " * 84
        with patch.object(gemini, "research_sources", return_value=["https://example.com/source"]), \
             patch.object(gemini, "_call",
                          side_effect=[short] * 4 + [part] + [degenerate] * 3), \
             patch.object(gemini, "review_script", return_value=[]):
            with self.assertRaises(RuntimeError) as ctx:
                gemini.make_script("Тема", "Стиль", kind="long", log=lambda _m: None)
        self.assertIn("часть 2 содержит только 1 слов", str(ctx.exception))

    def test_scene_plan_requires_one_scene_per_list_item(self):
        scenes = [
            {"text": "Два фильма о съёмках", "queries": ["film set"], "must_tags": ["film"], "item": ""},
            {"text": "Первый — «Ворон»", "queries": ["film camera"], "must_tags": ["camera"], "item": "Ворон"},
            {"text": "Второй — «Рассвет»", "queries": ["movie set"], "must_tags": ["movie"], "item": "Рассвет"},
            {"text": "Это проверенные истории", "queries": ["cinema"], "must_tags": ["cinema"], "item": ""},
        ]
        script = " ".join(scene["text"] for scene in scenes)
        with patch.object(gemini, "_call", return_value=json.dumps(scenes, ensure_ascii=False)):
            result = gemini.make_scene_plan(script, 50, log=lambda _m: None)
        self.assertEqual(len(result), 4)
        self.assertEqual([s["item"] for s in result if s["item"]], ["Ворон", "Рассвет"])
        merged = [scenes[0], {**scenes[1], "text": "Оба фильма", "item": "Ворон"}, scenes[3]]
        with patch.object(gemini, "_call", return_value=json.dumps(merged, ensure_ascii=False)):
            self.assertEqual(gemini.make_scene_plan(script, 50, log=lambda _m: None), [])
        structured = gemini.ScriptText("Вступление без числа. Далее названы два объекта.",
                                       2, ["Ворон", "Рассвет"])
        with patch.object(gemini, "_call", return_value=json.dumps(scenes, ensure_ascii=False)):
            self.assertEqual(len(gemini.make_scene_plan(structured, 50, log=lambda _m: None)), 4)
        wrong_name = [{**scene, "item": "Другой" if scene.get("item") == "Ворон" else scene.get("item")}
                      for scene in scenes]
        with patch.object(gemini, "_call", return_value=json.dumps(wrong_name, ensure_ascii=False)):
            self.assertEqual(gemini.make_scene_plan(structured, 50, log=lambda _m: None), [])

    def test_scene_plan_retries_with_feedback_after_count_mismatch(self):
        scenes = [
            {"text": "Вступление", "queries": ["film set"], "must_tags": ["film"], "item": ""},
            {"text": "Первый — «Ворон»", "queries": ["film camera"], "must_tags": ["camera"], "item": "Ворон"},
            {"text": "Второй — «Рассвет»", "queries": ["movie set"], "must_tags": ["movie"], "item": "Рассвет"},
            {"text": "Финал", "queries": ["cinema"], "must_tags": ["cinema"], "item": ""},
        ]
        script = "Два фильма. " + " ".join(s["text"] for s in scenes)
        merged = [scenes[0],
                  {**scenes[1], "text": "Оба фильма сразу", "item": "Ворон"},
                  scenes[3]]
        prompts = []

        def fake_call(prompt, **_kwargs):
            prompts.append(prompt)
            return json.dumps(merged if len(prompts) == 1 else scenes,
                              ensure_ascii=False)

        with patch.object(gemini, "_call", side_effect=fake_call) as call:
            result = gemini.make_scene_plan(script, 50, log=lambda _m: None)
        self.assertEqual(len(result), 4)
        self.assertEqual(call.call_count, 2)
        self.assertIn("списку из 2 объектов", prompts[1])
        self.assertIn('"Ворон"', prompts[1])

    def test_scene_plan_accepts_shortened_item_name(self):
        # Сокращённое «Стэнли» в сцене засчитывает «отель Стэнли» из списка,
        # потому что само содержится в названии объекта (падение Funny:
        # «выделено 2 объектов вместо 2 либо изменены их названия»).
        scenes = [
            {"text": "Вступление", "queries": ["film set"], "must_tags": ["film"], "item": ""},
            {"text": "История семьи Торренс", "queries": ["family winter"], "must_tags": ["family"], "item": "семьёй Торренс"},
            {"text": "Номер в отеле", "queries": ["hotel corridor"], "must_tags": ["hotel"], "item": "Стэнли"},
            {"text": "Финал", "queries": ["cinema"], "must_tags": ["cinema"], "item": ""},
        ]
        structured = gemini.ScriptText(
            "Вступление. История семьи Торренс. Номер в отеле Стэнли. Финал.",
            2, ["семья Торренс", "отель Стэнли"])
        with patch.object(gemini, "_call", return_value=json.dumps(scenes, ensure_ascii=False)):
            result = gemini.make_scene_plan(structured, 50, log=lambda _m: None)
        self.assertEqual(len(result), 4)

    def test_scene_plan_rejects_fully_substituted_item_names(self):
        scenes = [
            {"text": "Вступление", "queries": ["film set"], "must_tags": ["film"], "item": ""},
            {"text": "История семьи Торренс", "queries": ["family winter"], "must_tags": ["family"], "item": "компания друзей"},
            {"text": "Номер в отеле", "queries": ["hotel corridor"], "must_tags": ["hotel"], "item": "башня"},
            {"text": "Финал", "queries": ["cinema"], "must_tags": ["cinema"], "item": ""},
        ]
        structured = gemini.ScriptText(
            "Вступление. История семьи Торренс. Номер в отеле Стэнли. Финал.",
            2, ["семья Торренс", "отель Стэнли"])
        with patch.object(gemini, "_call", return_value=json.dumps(scenes, ensure_ascii=False)):
            self.assertEqual(gemini.make_scene_plan(structured, 50,
                                                    log=lambda _m: None), [])

    def test_scene_plan_gives_up_after_second_mismatch(self):
        script = "Два фильма. Первый — «Ворон». Второй — «Рассвет». Финал."
        merged = [
            {"text": "Вступление", "queries": ["film set"], "must_tags": ["film"], "item": ""},
            {"text": "Оба фильма сразу", "queries": ["film camera"], "must_tags": ["camera"], "item": "Ворон"},
            {"text": "Финал", "queries": ["cinema"], "must_tags": ["cinema"], "item": ""},
        ]
        with patch.object(gemini, "_call",
                          return_value=json.dumps(merged, ensure_ascii=False)) as call:
            self.assertEqual(gemini.make_scene_plan(script, 50,
                                                    log=lambda _m: None), [])
        self.assertEqual(call.call_count, 2)


if __name__ == "__main__":
    unittest.main()
