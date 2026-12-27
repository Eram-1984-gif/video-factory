import json
import unittest
from unittest.mock import patch

from pipeline import gh_release, run_daily


class DailyReleaseMarkerTests(unittest.TestCase):
    def test_existing_marker_blocks_second_run_before_topic_loading(self):
        with patch.object(run_daily.gh_release, "daily_success_exists", return_value=True), \
             patch.object(run_daily.json, "load") as load:
            run_daily.run("funny")
        load.assert_not_called()

    def test_force_bypasses_daily_guard(self):
        with patch.object(run_daily.gh_release, "daily_success_exists", return_value=True) as guard, \
             patch.object(run_daily.json, "load", side_effect=RuntimeError("stop after guard")):
            with self.assertRaisesRegex(RuntimeError, "stop after guard"):
                run_daily.run("funny", force=True)
        guard.assert_not_called()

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


if __name__ == "__main__":
    unittest.main()
