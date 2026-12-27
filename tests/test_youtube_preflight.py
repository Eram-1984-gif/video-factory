import unittest
from unittest.mock import patch

from pipeline import run_daily


class YouTubePreflightTests(unittest.TestCase):
    def setUp(self):
        self.data = {"topics": [{"id": "space-006", "category": "space",
                                 "subject": "Космос", "used": False}]}

    def test_invalid_token_stops_before_metadata_and_render(self):
        with patch.object(run_daily.gh_release, "daily_success_exists", return_value=False), \
             patch.object(run_daily.json, "load", return_value=self.data), \
             patch.object(run_daily.youtube, "get_service", side_effect=RuntimeError("invalid_grant")), \
             patch.object(run_daily.gemini, "make_metadata") as metadata, \
             patch.object(run_daily, "make_video") as make_video:
            with self.assertRaisesRegex(RuntimeError, "YT_TOKEN_FACTS.*Рендер не запускался"):
                run_daily.run("facts")
        metadata.assert_not_called()
        make_video.assert_not_called()

    def test_dry_run_does_not_require_youtube_token(self):
        with patch.object(run_daily.json, "load", return_value=self.data), \
             patch.object(run_daily.youtube, "get_service") as service:
            run_daily.run("facts", dry=True)
        service.assert_not_called()


if __name__ == "__main__":
    unittest.main()
