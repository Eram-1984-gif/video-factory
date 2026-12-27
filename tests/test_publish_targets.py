import os
import tempfile
import unittest
from unittest.mock import patch

from pipeline import gh_release, run_daily, rutube_upload, tiktok_upload


class PublicationTargetTests(unittest.TestCase):
    def setUp(self):
        self.meta = {"title": "Тема", "description": "Описание",
                     "hashtags": "#тест", "tags": []}

    def test_all_three_channels_make_long_and_shorts_for_rutube(self):
        self.assertEqual(set(run_daily.CHANNELS), {"funny", "facts", "movies"})
        for name, channel in run_daily.CHANNELS.items():
            with self.subTest(channel=name):
                self.assertTrue(channel["rutube"])
                self.assertTrue(channel["long"])

    def test_rutube_gets_both_versions_and_tiktok_only_shorts(self):
        env = {"GITHUB_TOKEN": "github", "RUTUBE_TOKEN": "rutube",
               "TIKTOK_TOKEN": "tiktok"}
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "video.mp4")
            with open(path, "wb") as handle:
                handle.write(b"fake-mp4")
            with patch.dict(run_daily.os.environ, env, clear=True), \
                 patch.object(gh_release, "upload_asset",
                              return_value="https://archive.test/video.mp4"), \
                 patch.object(rutube_upload, "upload",
                              side_effect=["rutube-short", "rutube-long"]) as rutube, \
                 patch.object(tiktok_upload, "upload_draft",
                              return_value="tiktok-short") as tiktok:
                shorts, short_errors = run_daily.publish_extra(
                    path, self.meta, "shorts", run_daily.CHANNELS["funny"],
                    "20261228_1400", {"id": "fun-020"}, log=lambda _msg: None)
                longs, long_errors = run_daily.publish_extra(
                    path, self.meta, "long", run_daily.CHANNELS["funny"],
                    "20261228_1400", {"id": "fun-020"}, log=lambda _msg: None)

        self.assertEqual(short_errors, {})
        self.assertEqual(long_errors, {})
        self.assertEqual(shorts["rutube_shorts"], "rutube-short")
        self.assertEqual(shorts["tiktok_shorts"], "tiktok-short")
        self.assertEqual(longs["rutube_long"], "rutube-long")
        self.assertNotIn("tiktok_long", longs)
        self.assertEqual(rutube.call_count, 2)
        tiktok.assert_called_once_with(path, log=unittest.mock.ANY)


if __name__ == "__main__":
    unittest.main()
