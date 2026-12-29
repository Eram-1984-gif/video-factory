import unittest
from unittest.mock import MagicMock, mock_open, patch

from pipeline import run_daily, telegram_notify


class YouTubePreflightTests(unittest.TestCase):
    def setUp(self):
        self.data = {"topics": [{"id": "space-006", "category": "space",
                                 "subject": "Космос", "used": False}]}
        self.meta = {"title": "Космос", "description": "Факты",
                     "hashtags": "#космос", "tags": []}

    def test_invalid_token_does_not_block_render_and_other_platforms(self):
        with patch.object(run_daily.gh_release, "daily_success_exists", return_value=False), \
             patch.object(run_daily.gh_release, "daily_pending_exists", return_value=False), \
             patch.object(run_daily.gh_release, "mark_daily_pending") as pending_marker, \
             patch.object(run_daily.gh_release, "clear_daily_pending") as clear_pending, \
             patch.object(run_daily.json, "load", return_value=self.data), \
             patch.object(run_daily, "write_json_atomic"), \
             patch.object(run_daily.os, "makedirs"), \
             patch("builtins.open", mock_open()), \
             patch.object(run_daily.youtube, "get_service",
                          side_effect=RuntimeError("invalid_grant")) as service, \
             patch.object(run_daily.youtube, "upload",
                          side_effect=RuntimeError("invalid_grant")), \
             patch.object(run_daily.gemini, "make_metadata",
                          return_value=self.meta) as metadata, \
             patch.object(run_daily, "make_video", return_value="/tmp/shorts.mp4") as make_video, \
             patch.object(run_daily, "publish_extra",
                          return_value=({"rutube_shorts": "r1", "telegram_shorts": 10}, {})) as extra, \
             patch.object(run_daily.gh_release, "mark_daily_success") as marker:
            run_daily.run("facts", no_long=True)

        service.assert_called_once_with("YT_TOKEN_FACTS")
        metadata.assert_called_once()
        make_video.assert_called_once()
        extra.assert_called_once()
        pending_marker.assert_called_once_with("facts", unittest.mock.ANY, "space-006", log=unittest.mock.ANY)
        clear_pending.assert_called_once_with("facts", unittest.mock.ANY, log=unittest.mock.ANY)
        self.assertEqual(marker.call_args.kwargs["platforms"]["rutube_shorts"], "r1")
        self.assertIn("invalid_grant", marker.call_args.kwargs["errors"]["youtube_shorts"])
        self.assertTrue(self.data["topics"][0]["used"])

    def test_archive_failure_does_not_block_telegram_info(self):
        env = {"GITHUB_TOKEN": "token", "TG_BOT_TOKEN": "tg-token",
               "TG_CHAT_ID": "123"}
        with patch.dict(run_daily.os.environ, env, clear=True), \
             patch.object(run_daily.gh_release, "upload_asset",
                          side_effect=RuntimeError("archive unavailable")), \
             patch.object(telegram_notify, "send_info", return_value=55) as send_info:
            platforms, errors = run_daily.publish_extra(
                "/tmp/shorts.mp4", self.meta, "shorts",
                {"rutube": True}, "20261227_1500",
                {"id": "space-006"}, log=lambda _msg: None)

        send_info.assert_called_once_with("shorts", self.meta, log=unittest.mock.ANY)
        self.assertEqual(platforms["telegram_shorts"], 55)
        self.assertIn("archive unavailable", errors["github_shorts"])

    def test_telegram_sends_only_publication_text(self):
        response = MagicMock(status_code=200)
        response.json.return_value = {"ok": True, "result": {"message_id": 77}}
        with patch.dict(run_daily.os.environ,
                        {"TG_BOT_TOKEN": "token", "TG_CHAT_ID": "123"}, clear=True), \
             patch("builtins.open", side_effect=AssertionError("MP4 must not be opened")), \
             patch.object(telegram_notify.requests, "post", return_value=response) as post:
            result = telegram_notify.send_info(
                "shorts", self.meta, log=lambda _msg: None)

        self.assertEqual(result, 77)
        self.assertTrue(post.call_args.args[0].endswith("/sendMessage"))
        kwargs = post.call_args.kwargs
        self.assertNotIn("files", kwargs)
        self.assertNotIn("data", kwargs)
        self.assertEqual(kwargs["json"]["chat_id"], "123")
        self.assertIn("Космос", kwargs["json"]["text"])
        self.assertIn("#космос", kwargs["json"]["text"])

    def test_dry_run_does_not_require_youtube_token(self):
        with patch.object(run_daily.json, "load", return_value=self.data), \
             patch.object(run_daily.youtube, "get_service") as service:
            run_daily.run("facts", dry=True)
        service.assert_not_called()


if __name__ == "__main__":
    unittest.main()
