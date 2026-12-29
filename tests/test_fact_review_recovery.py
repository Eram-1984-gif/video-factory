import unittest
from unittest.mock import patch

from pipeline import gemini


class FactReviewRecoveryTests(unittest.TestCase):
    def test_review_reads_json_before_accidental_trailing_text(self):
        payload = '{"issues": []}\nДополнительный текст после JSON'
        with patch.object(gemini, "_call", return_value=payload) as call:
            self.assertEqual(gemini.review_script("Тема", "Текст"), [])
        call.assert_called_once()

    def test_review_retries_malformed_json(self):
        payload = ('{"issues": [{"quote": "Текст", '
                   '"problem": "Конкретная ошибка", "fix": "Исправление"}]}')
        with patch.object(
                gemini, "_call", side_effect=["не JSON", payload]) as call:
            issues = gemini.review_script("Тема", "Текст")
        self.assertEqual(len(issues), 1)
        self.assertIn("Конкретная ошибка", issues[0])
        self.assertEqual(call.call_count, 2)

    def test_unstructured_string_issue_is_retried_instead_of_blocking(self):
        legacy = '{"issues": ["Общее замечание без доказательной цитаты"]}'
        with patch.object(
                gemini, "_call", side_effect=[legacy, '{"issues": []}']) as call:
            self.assertEqual(gemini.review_script("Тема", "Текст"), [])
        self.assertEqual(call.call_count, 2)

    def test_persistent_invalid_review_json_fails_closed_with_real_component(self):
        with patch.object(gemini, "_call", return_value="не JSON") as call:
            with self.assertRaisesRegex(RuntimeError, "Смысловая проверка.*некорректный JSON"):
                gemini.review_script("Тема", "Текст")
        self.assertEqual(call.call_count, 3)

    def test_review_recovery_does_not_consume_extra_script_generation(self):
        script = "Полный вариант сценария. " * 65
        with patch.object(
                gemini, "_call",
                side_effect=[script, "не JSON", '{"issues": []}']) as call:
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, script.strip())
        self.assertEqual(call.call_count, 3)
        self.assertFalse(call.call_args_list[0].kwargs.get("json_mode", False))
        self.assertTrue(call.call_args_list[1].kwargs.get("json_mode"))
        self.assertTrue(call.call_args_list[2].kwargs.get("json_mode"))

    def test_review_rejects_object_without_issues_list(self):
        with patch.object(gemini, "_call", return_value='{"unexpected": true}'):
            with self.assertRaisesRegex(RuntimeError, "некорректный JSON"):
                gemini.review_script("Тема", "Текст")

    def test_structured_issue_contains_quote_problem_and_exact_fix(self):
        script = "События, вдохновившие фильм, произошли в 1940 году."
        payload = ('{"issues": [{"quote": "в 1940 году", '
                   '"problem": "Указан неверный год", '
                   '"fix": "в 1949 году"}], "notes": []}')
        with patch.object(gemini, "_call", return_value=payload):
            issues = gemini.review_script("Тема", script)
        self.assertEqual(len(issues), 1)
        self.assertIn("Указан неверный год", issues[0])
        self.assertIn("в 1940 году", issues[0])
        self.assertIn("в 1949 году", issues[0])

    def test_review_retries_issue_with_quote_absent_from_script(self):
        bad = ('{"issues": [{"quote": "фраза, которой нет в сценарии", '
               '"problem": "Ошибка", "fix": "Замена"}]}')
        with patch.object(
                gemini, "_call", side_effect=[bad, '{"issues": []}']) as call:
            self.assertEqual(gemini.review_script("Тема", "Настоящий текст"), [])
        self.assertEqual(call.call_count, 2)

    def test_optional_notes_do_not_block_correct_script(self):
        payload = ('{"issues": [], "notes": '
                   '["Верную фразу можно дополнить контекстом"]}')
        with patch.object(gemini, "_call", return_value=payload) as call:
            self.assertEqual(gemini.review_script("Тема", "Верный текст"), [])
        prompt = call.call_args.args[0]
        self.assertIn("Не блокируй за отсутствие дополнительного контекста", prompt)
        self.assertIn("но так и не раскрывает их", prompt)
        self.assertIn("notes", prompt)

    def test_writer_omits_doubtful_stories_instead_of_repeating_them(self):
        script = "Полный вариант сценария. " * 65
        with patch.object(
                gemini, "_call", side_effect=[script, '{"issues": []}']) as call:
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, script.strip())
        prompt = call.call_args_list[0].args[0]
        self.assertIn("совсем не включай его", prompt)
        self.assertIn("декорации и города съёмок", prompt)
        self.assertIn("заверши текст прямым ответом", prompt)
        self.assertIn("не повторяй обещание интриги", prompt)


if __name__ == "__main__":
    unittest.main()
