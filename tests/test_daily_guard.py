import datetime
import json
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from pipeline import gh_release, run_daily


class DailyReleaseMarkerTests(unittest.TestCase):
    def test_existing_marker_blocks_second_run_before_topic_loading(self):
        with patch.object(run_daily.gh_release, "daily_success_exists", return_value=True), \
             patch.object(run_daily.gh_release, "daily_pending_exists", return_value=False), \
             patch.object(run_daily, "recover_missing_long") as recovery, \
             patch.object(run_daily.json, "load") as load:
            run_daily.run("funny")
        recovery.assert_called_once()
        load.assert_not_called()

    def test_pending_marker_blocks_second_run_before_topic_loading(self):
        with patch.object(run_daily.gh_release, "daily_success_exists", return_value=False), \
             patch.object(run_daily.gh_release, "daily_pending_exists", return_value=True), \
             patch.object(run_daily.json, "load") as load:
            run_daily.run("funny")
        load.assert_not_called()

    def test_force_bypasses_daily_guard(self):
        with patch.object(run_daily.gh_release, "daily_success_exists", return_value=True) as guard, \
             patch.object(run_daily.json, "load", side_effect=RuntimeError("stop after guard")):
            with self.assertRaisesRegex(RuntimeError, "stop after guard"):
                run_daily.run("funny", force=True)
        guard.assert_not_called()

    def test_delayed_schedule_after_msk_midnight_does_not_claim_next_day(self):
        # Фактический Funny run 52389088452: 28.12 21:26 UTC = 29.12 00:26 МСК.
        now = datetime.datetime(2026, 12, 28, 21, 26, tzinfo=datetime.timezone.utc)
        self.assertTrue(run_daily.is_stale_scheduled_run(now, "schedule"))
        self.assertFalse(run_daily.is_stale_scheduled_run(now, "repository_dispatch"))
        self.assertFalse(run_daily.is_stale_scheduled_run(now, "workflow_dispatch"))

    def test_schedule_during_the_same_msk_day_is_allowed(self):
        now = datetime.datetime(2026, 12, 29, 11, 7, tzinfo=datetime.timezone.utc)
        self.assertFalse(run_daily.is_stale_scheduled_run(now, "schedule"))

    def test_stale_schedule_stops_before_release_and_topic_checks(self):
        with patch.object(run_daily, "is_stale_scheduled_run", return_value=True), \
             patch.object(run_daily.gh_release, "daily_success_exists") as guard, \
             patch.object(run_daily.json, "load") as load:
            run_daily.run("movies")
        guard.assert_not_called()
        load.assert_not_called()

    def test_success_marker_is_channel_and_day_specific(self):
        release = {"assets": [{"name": "20261223_funny_success.json"}]}
        with patch.object(gh_release, "_repo_token", return_value=("owner/repo", "token")), \
             patch.object(gh_release, "_get_release", return_value=release):
            self.assertTrue(gh_release.daily_success_exists("funny", "20261223"))
            self.assertFalse(gh_release.daily_success_exists("facts", "20261223"))
            self.assertFalse(gh_release.daily_success_exists("funny", "20261224"))

    def test_mark_daily_success_uploads_result_after_publication(self):
        with patch.object(gh_release, "upload_text_asset") as upload:
            gh_release.mark_daily_success(
                "facts", "20261223", "space-003",
                {"shorts": "https://youtu.be/a", "long": "https://youtu.be/b"}, log=lambda _msg: None)
        text, name = upload.call_args.args[:2]
        payload = json.loads(text)
        self.assertEqual(name, "20261223_facts_success.json")
        self.assertEqual(payload["status"], "success")
        self.assertEqual(payload["topic_id"], "space-003")
        self.assertEqual(payload["content_id"], "20261223:facts:space-003")
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["urls"]["long"], "https://youtu.be/b")

    def test_partial_marker_names_failed_platform_without_opening_repeat(self):
        with patch.object(gh_release, "upload_text_asset") as upload:
            gh_release.mark_daily_success(
                "funny", "20261227", "fun-019", {},
                platforms={"rutube_shorts": "r1"},
                errors={"youtube_shorts": "invalid_grant"}, log=lambda _msg: None)
        text, name = upload.call_args.args[:2]
        payload = json.loads(text)
        self.assertEqual(name, "20261227_funny_success.json")
        self.assertEqual(payload["status"], "partial")
        self.assertEqual(payload["platforms"]["rutube_shorts"], "r1")
        self.assertEqual(payload["errors"]["youtube_shorts"], "invalid_grant")


class ReleaseErrorHandlingTests(unittest.TestCase):
    @staticmethod
    def http_error(code):
        return urllib.error.HTTPError(
            "https://api.github.com/repos/owner/repo/releases/tags/videos",
            code, f"HTTP {code}", hdrs=None, fp=None)

    def test_release_is_created_only_after_confirmed_404(self):
        with patch.object(gh_release, "_req", side_effect=[self.http_error(404), {"id": 7}]) as request:
            release = gh_release._get_release("owner/repo", "token")
        self.assertEqual(release["id"], 7)
        self.assertEqual([call.args[0] for call in request.call_args_list], ["GET", "POST"])

    def test_network_get_is_retried_without_creating_release(self):
        with patch.object(gh_release, "_req", side_effect=[
                urllib.error.URLError("offline"), urllib.error.URLError("offline"), {"id": 8}]) as request, \
             patch.object(gh_release.time, "sleep") as sleep:
            release = gh_release._get_release("owner/repo", "token")
        self.assertEqual(release["id"], 8)
        self.assertEqual(request.call_count, 3)
        self.assertTrue(all(call.args[0] == "GET" for call in request.call_args_list))
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])

    def test_server_error_never_turns_into_release_creation(self):
        with patch.object(gh_release, "_req", side_effect=self.http_error(503)) as request, \
             patch.object(gh_release.time, "sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                gh_release._get_release("owner/repo", "token")
        self.assertEqual(request.call_count, 4)
        self.assertTrue(all(call.args[0] == "GET" for call in request.call_args_list))

    def test_permission_error_is_not_retried_or_hidden(self):
        with patch.object(gh_release, "_req", side_effect=self.http_error(403)) as request:
            with self.assertRaises(urllib.error.HTTPError):
                gh_release._get_release("owner/repo", "token")
        request.assert_called_once()


class AtomicTopicStateTests(unittest.TestCase):
    def test_failed_replace_preserves_previous_topics_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "topics.json")
            run_daily.write_json_atomic(path, {"topics": [{"id": "old"}]})
            with patch.object(run_daily.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(OSError, "disk full"):
                    run_daily.write_json_atomic(path, {"topics": [{"id": "new"}]})
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["topics"][0]["id"], "old")
            self.assertEqual(os.listdir(directory), ["topics.json"])


class PendingReleaseMarkerTests(unittest.TestCase):
    def test_pending_has_same_stable_content_id(self):
        with patch.object(gh_release, "upload_text_asset") as upload:
            gh_release.mark_daily_pending("movies", "20261229", "mov-012", log=lambda _msg: None)
        payload = json.loads(upload.call_args.args[0])
        self.assertEqual(upload.call_args.args[1], "20261229_movies_pending.json")
        self.assertEqual(payload["status"], "pending")
        self.assertEqual(payload["content_id"], "20261229:movies:mov-012")

    def test_pending_is_deleted_only_by_specific_asset_name(self):
        release = {"assets": [{"id": 1, "name": "20261229_movies_pending.json"},
                              {"id": 2, "name": "20261229_movies_success.json"}]}
        with patch.object(gh_release, "_repo_token", return_value=("owner/repo", "token")), \
             patch.object(gh_release, "_get_release", return_value=release), \
             patch.object(gh_release, "_req") as request:
            gh_release.clear_daily_pending("movies", "20261229", log=lambda _msg: None)
        request.assert_called_once()
        self.assertTrue(request.call_args.args[1].endswith("/assets/1"))


if __name__ == "__main__":
    unittest.main()
