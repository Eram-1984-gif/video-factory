import io
import json
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

from pipeline import gemini


def _response(payload):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return raw

    return Response()


class FactReviewRecoveryTests(unittest.TestCase):
    def setUp(self):
        gemini._URL_CONTEXT_OK = True
        self.sources = ["https://example.com/verified-article"]
        patcher = patch.object(gemini, "research_sources", return_value=self.sources)
        self.research = patcher.start()
        self.addCleanup(patcher.stop)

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

    def test_protected_list_item_sentence_is_not_removed(self):
        script = ("Глюкоза в крови питает мозг. "
                  "Безопасное предложение без замечаний.")
        issues = [{"quote": "питает мозг",
                   "problem": "Спорная формулировка",
                   "fix": "Переформулировать"}]
        cleaned, removed = gemini._remove_rejected_sentences(
            script, issues, protected=["Глюкоза в крови"])
        self.assertEqual(cleaned, script)
        self.assertEqual(removed, [])

    def test_grammar_notes_do_not_block_script_review(self):
        with patch.object(gemini, "_call", return_value='{"issues": []}') as call:
            self.assertEqual(gemini.review_script("Тема", "Верный текст"), [])
        prompt = call.call_args.args[0]
        self.assertIn("Проверь достоверность, а не стиль", prompt)
        self.assertIn(
            "Грамматические, пунктуационные и стилистические замечания "
            "не блокируют сценарий", prompt)
        self.assertIn("помести их в notes", prompt)

    def test_list_item_review_issue_goes_to_correction_not_cleanup(self):
        first_script = (
            "В этом списке представлен такие объекты как Глюкоза в крови. "
            + "Мозг использует её как главный источник энергии. " * 6
            + "Нейроны мозга передают сигналы через синапсы. "
            + "Каждый импульс помогает памяти и вниманию работать точнее. " * 3)
        second_script = (
            "В этом списке представлены такие объекты как Глюкоза в крови. "
            + "Мозг использует её как главный источник энергии. " * 6
            + "Нейроны мозга передают сигналы через синапсы. "
            + "Каждый импульс помогает памяти и вниманию работать точнее. " * 3)
        issue = {"quote": "представлен такие объекты",
                 "problem": "Грамматическая ошибка",
                 "fix": "представлены такие объекты"}
        first_raw = json.dumps(
            {"script": first_script,
             "items": ["Глюкоза в крови", "Нейроны мозга"]},
            ensure_ascii=False)
        second_raw = json.dumps(
            {"script": second_script,
             "items": ["Глюкоза в крови", "Нейроны мозга"]},
            ensure_ascii=False)
        with patch.object(
                gemini, "research_sources",
                return_value=["https://example.com/brain"]), \
             patch.object(gemini, "_call",
                          side_effect=[first_raw, second_raw]) as call, \
             patch.object(gemini, "review_script",
                          side_effect=[[issue], []]) as review:
            result = gemini.make_script(
                "2 факта о мозге", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, second_script.strip())
        self.assertEqual(result.items, ["Глюкоза в крови", "Нейроны мозга"])
        self.assertEqual(call.call_count, 2)
        self.assertEqual(review.call_count, 2)
        retry_prompt = call.call_args_list[1].args[0]
        self.assertIn("Отредактируй только прежний текст", retry_prompt)
        self.assertIn(first_script.strip(), retry_prompt)
        self.assertIn("Глюкоза в крови", retry_prompt)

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

    def test_grounded_call_enables_url_context_and_requires_retrieval_metadata(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Проверенный текст"}]},
            "urlContextMetadata": {"urlMetadata": [{
                "retrievedUrl": self.sources[0],
                "urlRetrievalStatus": "URL_RETRIEVAL_STATUS_SUCCESS",
            }]},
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
            result = gemini._call(
                "Проверь факт", grounded=True, source_urls=self.sources)
        self.assertEqual(result, "Проверенный текст")
        request = urlopen.call_args.args[0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["tools"], [{"url_context": {}}])
        prompt = body["contents"][0]["parts"][0]["text"]
        self.assertIn(self.sources[0], prompt)
        self.assertNotIn("news.google.com", prompt)
        self.assertIn("/models/gemini-flash-lite-latest:generateContent",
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
                gemini._call(
                    "Проверь факт", grounded=True, source_urls=self.sources)
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()
        detail = str(raised.exception)
        self.assertIn("HTTP 400 FAILED_PRECONDITION", detail)
        self.assertIn("Grounding requires billing", detail)
        self.assertNotIn("test-key", detail)

    def test_http_503_is_retried_with_same_url_context_model(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Проверенный текст"}]},
            "urlContextMetadata": {"urlMetadata": [{
                "retrievedUrl": self.sources[0],
                "urlRetrievalStatus": "URL_RETRIEVAL_STATUS_SUCCESS",
            }]},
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
            result = gemini._call(
                "Проверь факт", grounded=True, source_urls=self.sources)
        self.assertEqual(result, "Проверенный текст")
        self.assertEqual(urlopen.call_count, 2)
        for call in urlopen.call_args_list:
            self.assertIn("/models/gemini-flash-lite-latest:generateContent",
                          call.args[0].full_url)

    def test_grounded_call_does_not_accept_answer_without_successful_retrieval(self):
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
            with self.assertRaisesRegex(RuntimeError, "без подтверждённого чтения"):
                gemini._call(
                    "Проверь факт", tries=1, grounded=True,
                    source_urls=self.sources)

    def test_grounded_fallback_repeats_with_sources_when_metadata_missing(self):
        with patch.object(
                gemini, "_call",
                side_effect=[
                    RuntimeError("Gemini недоступен: Gemini ответил без "
                                 "подтверждённого чтения источников URL context"),
                    "Готовый текст",
                ]) as call:
            result = gemini._call_with_source_fallback(
                "Промпт", grounded=True, source_urls=self.sources,
                log=lambda _msg: None)
        self.assertEqual(result, "Готовый текст")
        self.assertEqual(call.call_count, 2)
        self.assertTrue(call.call_args_list[0].kwargs["grounded"])
        self.assertNotIn("grounded", call.call_args_list[1].kwargs)
        self.assertIn(self.sources[0], call.call_args_list[1].args[0])
        with patch.object(gemini, "_call", return_value="Второй текст") as second:
            again = gemini._call_with_source_fallback(
                "Другой промпт", grounded=True, source_urls=self.sources,
                log=lambda _msg: None)
        self.assertEqual(again, "Второй текст")
        second.assert_called_once()
        self.assertNotIn("grounded", second.call_args.kwargs)
        self.assertIn(self.sources[0], second.call_args.args[0])

    def test_grounded_fallback_reraises_other_gemini_errors(self):
        with patch.object(
                gemini, "_call",
                side_effect=RuntimeError("Gemini недоступен: HTTP 500")) as call:
            with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
                gemini._call_with_source_fallback(
                    "Промпт", grounded=True, source_urls=self.sources,
                    log=lambda _msg: None)
        call.assert_called_once()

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
        self.assertIn("URL context", prompt)
        self.assertNotIn("Google Search", prompt)
        self.assertIn("ровно столько разных реальных объектов", prompt)
        self.assertTrue(call.call_args_list[0].kwargs.get("grounded"))
        self.assertEqual(call.call_args_list[0].kwargs.get("source_urls"),
                         self.sources)

    def test_grounded_call_without_direct_sources_is_blocked_before_api(self):
        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen") as urlopen:
            with self.assertRaisesRegex(RuntimeError, "Нет прямых источников"):
                gemini._call("Проверь факт", grounded=True, source_urls=[
                    "https://news.google.com/rss/articles/redirect"])
        urlopen.assert_not_called()

    def test_grounded_call_accepts_snake_case_retrieval_metadata(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Проверенный текст"}]},
            "url_context_metadata": {"url_metadata": [{
                "retrieved_url": self.sources[0],
                "url_retrieval_status": "URL_RETRIEVAL_STATUS_SUCCESS",
            }]},
        }]}
        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          return_value=_response(payload)):
            result = gemini._call(
                "Проверь факт", grounded=True, source_urls=self.sources)
        self.assertEqual(result, "Проверенный текст")

    def test_grounded_call_rejects_failed_url_retrieval(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Непроверенный ответ"}]},
            "urlContextMetadata": {"urlMetadata": [{
                "retrievedUrl": self.sources[0],
                "urlRetrievalStatus": "URL_RETRIEVAL_STATUS_ERROR",
            }]},
        }]}
        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          return_value=_response(payload)), \
             patch("time.sleep", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "без подтверждённого чтения"):
                gemini._call(
                    "Проверь факт", tries=1, grounded=True,
                    source_urls=self.sources)

    def test_http_404_is_not_retried(self):
        error = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com/?key=test-key",
            404, "Not Found", {},
            io.BytesIO(b'{"error":{"status":"NOT_FOUND","message":"missing"}}'))
        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          side_effect=error) as urlopen, \
             patch("time.sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "HTTP 404 NOT_FOUND"):
                gemini._call(
                    "Проверь факт", grounded=True, source_urls=self.sources)
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()

    def test_http_429_is_retried(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Проверенный текст"}]},
            "urlContextMetadata": {"urlMetadata": [{
                "retrievedUrl": self.sources[0],
                "urlRetrievalStatus": "URL_RETRIEVAL_STATUS_SUCCESS",
            }]},
        }]}
        error = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com", 429, "Too Many Requests", {},
            io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"busy"}}'))
        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          side_effect=[error, _response(payload)]) as urlopen, \
             patch("time.sleep", return_value=None):
            result = gemini._call(
                "Проверь факт", grounded=True, source_urls=self.sources)
        self.assertEqual(result, "Проверенный текст")
        self.assertEqual(urlopen.call_count, 2)

    def test_regular_call_has_no_url_context_tool(self):
        payload = {"candidates": [{
            "content": {"parts": [{"text": "Обычный ответ"}]}}]}
        with patch.dict(gemini.os.environ, {"GEMINI_KEY": "test-key"}), \
             patch.object(gemini.urllib.request, "urlopen",
                          return_value=_response(payload)) as urlopen:
            gemini._call("Обычный запрос")
        body = json.loads(urlopen.call_args.args[0].data.decode("utf-8"))
        self.assertNotIn("tools", body)

    def test_writer_and_reviewer_reuse_one_research_result(self):
        script = "Полный вариант сценария. " * 65
        with patch.object(
                gemini, "_call",
                side_effect=[script, '{"issues": []}']) as call:
            result = gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        self.assertEqual(result, script.strip())
        self.assertEqual(self.research.call_count, 1)
        self.assertEqual(call.call_count, 2)
        for item in call.call_args_list:
            self.assertEqual(item.kwargs.get("source_urls"), self.sources)

    def test_source_research_failure_blocks_writer(self):
        with patch.object(gemini, "research_sources",
                          side_effect=RuntimeError("Google News HTTP 429")), \
             patch.object(gemini, "_call") as call:
            with self.assertRaisesRegex(RuntimeError, "Google News HTTP 429"):
                gemini.make_script("Тема", "Стиль", log=lambda _msg: None)
        call.assert_not_called()


class SourceResearchTests(unittest.TestCase):
    def test_google_news_429_falls_back_and_fails_closed_without_sources(self):
        error = urllib.error.HTTPError(
            "https://news.google.com/rss/search", 429, "Too Many Requests", {},
            io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"busy"}}'))
        with patch.object(gemini.urllib.request, "urlopen",
                          side_effect=error) as urlopen:
            with self.assertRaisesRegex(RuntimeError, "Google News RSS.*HTTP 429"):
                gemini.research_sources("Тема", log=lambda _msg: None)
        self.assertEqual(urlopen.call_count, 2)

    def test_empty_google_news_feed_is_rejected(self):
        feed = b'<?xml version="1.0"?><rss><channel></channel></rss>'
        with patch.object(gemini.urllib.request, "urlopen",
                          return_value=_response(feed)), \
             patch.object(gemini, "_read_wikipedia", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "не нашёл источники"):
                gemini.research_sources("Тема", log=lambda _msg: None)

    def test_irrelevant_sources_are_rejected(self):
        items = [{"title": "Посторонняя новость", "source": "Example",
                  "link": "https://news.google.com/rss/articles/one"}]
        decoded = [{"success": True,
                    "decoded_url": "https://example.com/unrelated"}]
        with patch.object(gemini, "_read_google_news", return_value=items), \
             patch("googlenewsdecoder.gnewsdecoder", return_value=decoded), \
             patch.object(gemini, "_read_wikipedia", return_value=[]), \
             patch.object(gemini, "_call", return_value='{"relevant": []}'):
            with self.assertRaisesRegex(RuntimeError, "релевантных источников"):
                gemini.research_sources("Тема", log=lambda _msg: None)

    def test_research_returns_only_selected_direct_urls(self):
        items = [
            {"title": "Нужная статья", "source": "NASA",
             "link": "https://news.google.com/rss/articles/one"},
            {"title": "Другая статья", "source": "Example",
             "link": "https://news.google.com/rss/articles/two"},
        ]
        decoded = [
            {"success": True, "decoded_url": "https://www.nasa.gov/article"},
            {"success": True, "decoded_url": "https://example.com/other"},
        ]
        with patch.object(gemini, "_read_google_news", return_value=items), \
             patch("googlenewsdecoder.gnewsdecoder",
                   return_value=decoded) as decoder, \
             patch.object(gemini, "_call",
                          return_value='{"relevant": [0]}') as select:
            urls = gemini.research_sources("Космос", log=lambda _msg: None)
        self.assertEqual(urls, ["https://www.nasa.gov/article"])
        self.assertEqual(decoder.call_count, 1)
        self.assertFalse(select.call_args.kwargs.get("grounded", False))

    def test_topic_queries_reduce_list_topic_to_subject_core(self):
        queries = gemini._topic_search_queries(
            "10 фактов о человеческом мозге, которые вас удивят")
        self.assertIn("человеческом мозге", queries)
        hedgehog_queries = gemini._topic_search_queries(
            "Ёжики: почему они фыркают, носят яблоки (нет) "
            "и засыпают в неудачных местах")
        self.assertIn("Ёжики", hedgehog_queries)

    def test_empty_news_uses_encyclopedic_fallback(self):
        wiki = [{"title": "Человеческий мозг", "source": "Википедия",
                 "link": "https://ru.wikipedia.org/wiki/Человеческий_мозг",
                 "url": "https://ru.wikipedia.org/wiki/Человеческий_мозг"}]
        with patch.object(
                gemini, "_read_google_news",
                side_effect=gemini._NoGoogleNewsResults(
                    "Google News не нашёл источники по теме")), \
             patch.object(gemini, "_read_wikipedia", return_value=wiki), \
             patch.object(gemini, "_call", return_value='{"relevant": [0]}'):
            urls = gemini.research_sources(
                "10 фактов о человеческом мозге", log=lambda _msg: None)
        self.assertEqual(urls, [wiki[0]["url"]])

    def test_irrelevant_news_is_supplemented_by_wikipedia_retry(self):
        news = [{"title": "10 фактов о рыси", "source": "Example",
                 "link": "https://news.google.com/rss/articles/one"}]
        decoded = [{"success": True,
                    "decoded_url": "https://example.com/lynx"}]
        wiki = [{"title": "Человеческий мозг", "source": "Википедия",
                 "link": "https://ru.wikipedia.org/wiki/Человеческий_мозг",
                 "url": "https://ru.wikipedia.org/wiki/Человеческий_мозг"}]
        with patch.object(gemini, "_read_google_news", return_value=news), \
             patch("googlenewsdecoder.gnewsdecoder", return_value=decoded), \
             patch.object(gemini, "_read_wikipedia", return_value=wiki), \
             patch.object(gemini, "_call",
                          side_effect=['{"relevant": []}',
                                       '{"relevant": [1]}']) as select:
            urls = gemini.research_sources(
                "10 фактов о человеческом мозге", log=lambda _msg: None)
        self.assertEqual(urls, [wiki[0]["url"]])
        self.assertEqual(select.call_count, 2)

    def test_double_gemini_rejection_accepts_wikipedia_by_topic_keywords(self):
        news = [{"title": "10 фактов о рыси", "source": "Example",
                 "link": "https://news.google.com/rss/articles/one"}]
        decoded = [{"success": True,
                    "decoded_url": "https://example.com/lynx"}]
        wiki = [{"title": "Человеческий мозг", "source": "Википедия",
                 "link": "https://ru.wikipedia.org/wiki/Человеческий_мозг",
                 "url": "https://ru.wikipedia.org/wiki/Человеческий_мозг"}]
        with patch.object(gemini, "_read_google_news", return_value=news), \
             patch("googlenewsdecoder.gnewsdecoder", return_value=decoded), \
             patch.object(gemini, "_read_wikipedia", return_value=wiki), \
             patch.object(gemini, "_call",
                          side_effect=['{"relevant": []}',
                                       '{"relevant": []}']) as select:
            urls = gemini.research_sources(
                "10 фактов о человеческом мозге", log=lambda _msg: None)
        self.assertEqual(urls, [wiki[0]["url"]])
        self.assertEqual(select.call_count, 2)

    def test_double_gemini_rejection_without_keyword_match_fails_closed(self):
        news = [{"title": "10 фактов о рыси", "source": "Example",
                 "link": "https://news.google.com/rss/articles/one"}]
        decoded = [{"success": True,
                    "decoded_url": "https://example.com/lynx"}]
        wiki = [{"title": "Абстрактная алгебра", "source": "Википедия",
                 "link": "https://ru.wikipedia.org/wiki/Абстрактная_алгебра",
                 "url": "https://ru.wikipedia.org/wiki/Абстрактная_алгебра"}]
        with patch.object(gemini, "_read_google_news", return_value=news), \
             patch("googlenewsdecoder.gnewsdecoder", return_value=decoded), \
             patch.object(gemini, "_read_wikipedia", return_value=wiki), \
             patch.object(gemini, "_call",
                          side_effect=['{"relevant": []}',
                                       '{"relevant": []}']):
            with self.assertRaisesRegex(RuntimeError, "релевантных источников"):
                gemini.research_sources(
                    "10 фактов о человеческом мозге", log=lambda _msg: None)

    def test_wikipedia_skips_literal_garbage_and_uses_keyword_results(self):
        garbage = {"query": {"search": [
            {"title": "Абстрактная алгебра"},
            {"title": "Теория чисел"},
        ]}}
        gold = {"query": {"search": [
            {"title": "Мозг человека"},
            {"title": "Нейрон"},
        ]}}

        def fake_urlopen(req, timeout=15):
            query = urllib.parse.parse_qs(
                urllib.parse.urlparse(req.full_url).query)
            search = query.get("srsearch", [""])[0]
            payload = garbage if search.startswith("10 фактов") else gold
            return _response(json.dumps(payload).encode("utf-8"))

        with patch.object(gemini.urllib.request, "urlopen",
                          side_effect=fake_urlopen):
            items = gemini._read_wikipedia(
                "10 фактов о человеческом мозге, которые вас удивят")
        self.assertEqual([item["title"] for item in items], ["Мозг человека"])

    def test_wikipedia_without_keyword_match_returns_empty(self):
        garbage = {"query": {"search": [{"title": "Абстрактная алгебра"}]}}
        payload = json.dumps(garbage).encode("utf-8")
        with patch.object(gemini.urllib.request, "urlopen",
                          return_value=_response(payload)):
            items = gemini._read_wikipedia(
                "10 фактов о человеческом мозге")
        self.assertEqual(items, [])

    def test_research_survives_wikipedia_literal_garbage(self):
        news = [{"title": "10 фактов о рыси", "source": "Example",
                 "link": "https://news.google.com/rss/articles/one"}]
        decoded = [{"success": True,
                    "decoded_url": "https://example.com/lynx"}]
        garbage = {"query": {"search": [{"title": "Абстрактная алгебра"}]}}
        gold = {"query": {"search": [{"title": "Мозг человека"}]}}

        def fake_urlopen(req, timeout=15):
            query = urllib.parse.parse_qs(
                urllib.parse.urlparse(req.full_url).query)
            search = query.get("srsearch", [""])[0]
            payload = garbage if search.startswith("10 фактов") else gold
            return _response(json.dumps(payload).encode("utf-8"))

        with patch.object(gemini, "_read_google_news", return_value=news), \
             patch("googlenewsdecoder.gnewsdecoder", return_value=decoded), \
             patch.object(gemini.urllib.request, "urlopen",
                          side_effect=fake_urlopen), \
             patch.object(gemini, "_call",
                          side_effect=['{"relevant": []}',
                                       '{"relevant": []}']) as select:
            urls = gemini.research_sources(
                "10 фактов о человеческом мозге", log=lambda _msg: None)
        expected = ("https://ru.wikipedia.org/wiki/"
                    + urllib.parse.quote("Мозг_человека"))
        self.assertEqual(urls, [expected])
        self.assertEqual(select.call_count, 2)

    def test_failed_decoding_is_not_replaced_by_google_news_redirects(self):
        items = [{"title": "Статья", "source": "Example",
                  "link": "https://news.google.com/rss/articles/one"}]
        with patch.object(gemini, "_read_google_news", return_value=items), \
             patch("googlenewsdecoder.gnewsdecoder",
                   return_value=[{"success": False, "message": "blocked"}]), \
             patch.object(gemini, "_read_wikipedia", return_value=[]), \
             patch.object(gemini, "_call") as call:
            with self.assertRaisesRegex(RuntimeError, "ни одной прямой ссылки"):
                gemini.research_sources("Тема", log=lambda _msg: None)
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
