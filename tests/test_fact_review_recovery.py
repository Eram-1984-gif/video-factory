import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from pipeline import gemini


class FactReviewRecoveryTests(unittest.TestCase):
    def test_review_reads_json_before_accidental_trailing_text(self):
        payload = '{"issues": []}\nДополнительный текст после JSON'
        with patch.object(gemini, "_call", return_value=payload) as call:
            self.assertEqual(gemini.review_script("Тема", "Текст"), [])
        call.assert_called_once()
        self.assertTrue(call.call_args.kwargs.get("grounded"))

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

    def test_surgical_cleanup_removes_only_rejected_sentence(self):
        script = ("Первое безопасное предложение. "
                  "Учёные доказали невозможный факт. "
                  "Последнее безопасное предложение.")
        issues = [{"quote": "Учёные доказали невозможный факт",
                   "problem": "Выдуманное исследование", "fix": "Удалить"}]
        cleaned, removed = gemini._remove_rejected_sentences(script, issues)
        self.assertEqual(
            cleaned,
            "Первое безопасное предложение. Последнее безопасное предложение.")
        self.assertEqual(removed, ["Учёные доказали невозможный факт"])

    def test_cleaned_script_is_rechecked_without_second_generation(self):
        safe_before = "Капибары живут рядом с водой. " * 12
        bad = "Учёные доказали невозможный факт о сердцебиении."
        safe_after = "Они часто отдыхают группами. " * 3
        script = safe_before + bad + " " + safe_after
        payload = ('{"issues": [{"quote": "Учёные доказали невозможный факт '
                   'о сердцебиении", "problem": "Выдуманное исследование", '
                   '"fix": "Удалить утверждение"}]}')
        with patch.object(
                gemini, "_call",
                side_effect=[script, payload, '{"issues": []}']) as call:
            result = gemini.make_script("Капибары", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, (safe_before + safe_after).strip())
        self.assertEqual(call.call_count, 3)
        self.assertFalse(call.call_args_list[0].kwargs.get("json_mode", False))
        self.assertTrue(call.call_args_list[1].kwargs.get("json_mode"))
        self.assertTrue(call.call_args_list[2].kwargs.get("json_mode"))

    def test_retry_contains_previous_text_and_forbids_new_facts(self):
        first = "Первый вариант сценария. " * 65
        second = "Исправленный вариант сценария. " * 65
        with patch.object(gemini, "_call", side_effect=[first, second]) as call, \
             patch.object(gemini, "review_script",
                          side_effect=[["Удали неверную дату"], []]):
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, second.strip())
        retry_prompt = call.call_args_list[1].args[0]
        self.assertIn(first.strip(), retry_prompt)
        self.assertIn("не создавай новую историю", retry_prompt)
        self.assertIn("Не добавляй новые фактические утверждения", retry_prompt)
        self.assertNotIn("Напиши текст заново", retry_prompt)

    def test_too_short_cleaned_script_is_not_returned(self):
        safe = "Раз два три четыре пять. " * 11
        bad = "Это ложное утверждение добавляет десять слов в общий текст сценария."
        script = safe + bad
        issue = {"quote": "Это ложное утверждение",
                 "problem": "Недостоверно", "fix": "Удалить"}
        with patch.object(gemini, "_call", return_value=script), \
             patch.object(gemini, "review_script", return_value=[issue]) as review:
            with self.assertRaisesRegex(RuntimeError, "не прошёл проверку фактов"):
                gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(review.call_count, 4)

    def test_cleaned_script_is_not_returned_when_second_review_rejects_it(self):
        safe_before = "Капибары живут рядом с водой. " * 12
        bad = "Учёные доказали невозможный факт о сердцебиении."
        safe_after = "Они часто отдыхают группами. " * 3
        script = safe_before + bad + " " + safe_after
        bad_issue = {"quote": "Учёные доказали невозможный факт",
                     "problem": "Выдумка", "fix": "Удалить"}
        remaining_issue = {"quote": "Капибары живут рядом с водой",
                           "problem": "Требует проверки", "fix": "Удалить"}
        with patch.object(gemini, "_call", return_value=script), \
             patch.object(gemini, "review_script",
                          side_effect=[[bad_issue], [remaining_issue]] * 4) as review:
            with self.assertRaisesRegex(RuntimeError, "не прошёл проверку фактов"):
                gemini.make_script("Капибары", "Стиль", log=lambda _msg: None)
        self.assertEqual(review.call_count, 8)

    def test_grounded_call_enables_search_and_requires_grounding_metadata(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Проверенный текст"}]},
            "groundingMetadata": {"webSearchQueries": ["реальный факт"]},
        }]}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          return_value=Response()) as urlopen:
            result = gemini._call("Проверь факт", grounded=True)
        self.assertEqual(result, "Проверенный текст")
        request = urlopen.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["tools"], [{"google_search": {}}])
        self.assertIn("/models/gemini-2.5-flash-lite:generateContent",
                      request.full_url)

    def test_regular_call_keeps_default_model(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Обычный ответ"}]},
        }]}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          return_value=Response()) as urlopen:
            result = gemini._call("Обычный запрос", json_mode=True)
        self.assertEqual(result, "Обычный ответ")
        request = urlopen.call_args.args[0]
        self.assertIn("/models/gemini-flash-lite-latest:generateContent",
                      request.full_url)

    def test_permanent_http_error_is_not_retried_and_hides_key(self):
        payload = {"error": {
            "status": "FAILED_PRECONDITION",
            "message": "Grounding requires billing; key=test-key",
        }}
        error = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com/?key=test-key",
            400, "Bad Request", {}, io.BytesIO(json.dumps(payload).encode("utf-8")))
        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          side_effect=error) as urlopen, \
             patch("time.sleep") as sleep:
            with self.assertRaises(RuntimeError) as raised:
                gemini._call("Проверь факт", grounded=True)
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()
        detail = str(raised.exception)
        self.assertIn("HTTP 400 FAILED_PRECONDITION", detail)
        self.assertIn("Grounding requires billing", detail)
        self.assertNotIn("test-key", detail)

    def test_http_503_is_retried_with_same_grounded_model(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Проверенный текст"}]},
            "groundingMetadata": {"webSearchQueries": ["реальный факт"]},
        }]}
        error = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com", 503, "Unavailable", {},
            io.BytesIO(b'{"error":{"status":"UNAVAILABLE","message":"busy"}}'))

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          side_effect=[error, Response()]) as urlopen, \
             patch("time.sleep", return_value=None):
            result = gemini._call("Проверь факт", grounded=True)
        self.assertEqual(result, "Проверенный текст")
        self.assertEqual(urlopen.call_count, 2)
        for call in urlopen.call_args_list:
            self.assertIn("/models/gemini-2.5-flash-lite:generateContent",
                          call.args[0].full_url)

    def test_grounded_call_does_not_accept_answer_without_search(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Ответ из памяти модели"}]},
        }]}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          return_value=Response()), \
             patch("time.sleep", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "без поиска источников"):
                gemini._call("Проверь факт", tries=1, grounded=True)

    def test_transient_review_failure_rechecks_same_script(self):
        script = "Полный вариант сценария. " * 65
        with patch.object(gemini, "_call", return_value=script) as call, \
             patch.object(gemini, "review_script",
                          side_effect=[RuntimeError("HTTP 503"), []]) as review:
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, script.strip())
        call.assert_called_once()
        self.assertEqual(review.call_count, 2)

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
        self.assertIn("Google Search", prompt)
        self.assertIn("ровно столько разных реальных объектов", prompt)
        self.assertTrue(call.call_args_list[0].kwargs.get("grounded"))


if __name__ == "__main__":
    unittest.main()
