import unittest
from unittest.mock import patch

from pipeline import gemini, stock_fetch


class ScriptReliabilityTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(
            gemini, "research_sources",
            return_value=["https://example.com/verified-article"])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_long_script_retries_until_requested_duration(self):
        short = "Короткий текст. " + "слово " * 247
        complete = "Полный текст. " + "слово " * 248
        with patch.object(gemini, "_call", side_effect=[short, complete]) as call, \
             patch.object(gemini, "review_script", return_value=[]):
            result = gemini.make_script("Тема", "Стиль", kind="long",
                                        log=lambda _msg: None)
        self.assertEqual(result, complete.strip())
        self.assertEqual(call.call_count, 2)
        retry_prompt = call.call_args_list[1].args[0]
        self.assertIn("250-280 слов", retry_prompt)
        self.assertIn("только 249 слов", retry_prompt)

    def test_review_retry_explains_rejected_quote(self):
        bad = ('{"issues": [{"quote": "выдуманная цитата", '
               '"problem": "Ошибка", "fix": "Удалить"}]}')
        with patch.object(gemini, "_call",
                          side_effect=[bad, '{"issues": []}']) as call:
            self.assertEqual(gemini.review_script("Тема", "Настоящий текст"), [])
        self.assertEqual(call.call_count, 2)
        retry_prompt = call.call_args_list[1].args[0]
        self.assertIn("цитата замечания не найдена", retry_prompt)
        self.assertIn("дословный непрерывный фрагмент", retry_prompt)
        self.assertIn("Настоящий текст", retry_prompt)

    def test_zwicky_scene_rejects_desert_and_accepts_galaxy_cluster(self):
        scene = {"text": "Расчёты Фрица Цвикки показали нехватку видимой массы",
                 "queries": ["Fritz Zwicky", "Coma cluster"], "must_tags": ["space"]}
        hits = [
            {"id": 1, "tags": "desert, sand, dunes", "duration": 10,
             "videos": {"medium": {"url": "https://video.test/1.mp4",
                                   "width": 720, "height": 1280}}},
            {"id": 2, "tags": "Coma cluster, galaxies, astronomy", "duration": 10,
             "videos": {"medium": {"url": "https://video.test/2.mp4",
                                   "width": 720, "height": 1280}}},
        ]
        candidates = stock_fetch._candidates(
            hits, scene["must_tags"], True, set(), scene=scene)
        self.assertEqual([item[4] for item in candidates], [2])

    def test_short_cleaned_script_requests_fresh_full_length_version(self):
        safe = "Достоверное предложение о теме. " * 14
        bad = "Выдуманный факт добавляет лишние слова в проверяемый текст."
        first = safe + bad
        complete = "Новый достоверный сценарий. " * 65
        issue = {"quote": "Выдуманный факт",
                 "problem": "Недостоверно", "fix": "Удалить"}
        with patch.object(gemini, "_call", side_effect=[first, complete]) as call, \
             patch.object(gemini, "review_script",
                          side_effect=[[issue], []]):
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, complete.strip())
        retry_prompt = call.call_args_list[1].args[0]
        self.assertIn("Напиши текст заново", retry_prompt)
        self.assertIn("Выдуманный факт", retry_prompt)
        self.assertNotIn("Отредактируй только прежний текст", retry_prompt)
        self.assertNotIn("Не добавляй новые фактические утверждения", retry_prompt)

    def test_fourth_generation_recovers_after_repeated_rejections(self):
        safe = "Достоверное предложение о теме. " * 14
        bad = "Выдуманный факт добавляет лишние слова в проверяемый текст."
        rejected = safe + bad
        complete = "Новый достоверный сценарий. " * 65
        issue = {"quote": "Выдуманный факт",
                 "problem": "Недостоверно", "fix": "Удалить"}
        with patch.object(gemini, "_call",
                          side_effect=[rejected, rejected, rejected, complete]) as call, \
             patch.object(gemini, "review_script",
                          side_effect=[[issue], [issue], [issue], []]):
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, complete.strip())
        self.assertEqual(call.call_count, 4)

    def test_final_short_answer_reports_length_not_stale_fact_issue(self):
        safe = "Достоверное предложение о теме. " * 14
        bad = "Выдуманный факт добавляет лишние слова в проверяемый текст."
        first = safe + bad
        issue = {"quote": "Выдуманный факт",
                 "problem": "Недостоверно", "fix": "Удалить"}
        with patch.object(gemini, "_call",
                          side_effect=[first, "мало слов", "снова мало", "три слова"]), \
             patch.object(gemini, "review_script", return_value=[issue]):
            with self.assertRaisesRegex(RuntimeError, "достаточной длины") as raised:
                gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertNotIn("не прошёл проверку фактов", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
