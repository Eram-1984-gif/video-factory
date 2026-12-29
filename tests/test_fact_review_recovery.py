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
        with patch.object(
                gemini, "_call",
                side_effect=["не JSON", '{"issues": ["Конкретная ошибка"]}']) as call:
            issues = gemini.review_script("Тема", "Текст")
        self.assertEqual(issues, ["Конкретная ошибка"])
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


if __name__ == "__main__":
    unittest.main()
