import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from pipeline import tiktok_upload


class TikTokChunkPlanTests(unittest.TestCase):
    def test_funny_92mb_file_uses_two_balanced_chunks(self):
        size = 92046756  # фактический fun-019_shorts.mp4 из выпуска 27.12
        chunk_size, chunks = tiktok_upload._chunk_plan(size)
        self.assertEqual(chunks, 2)
        self.assertEqual(chunk_size, 46023378)
        self.assertEqual(size // chunk_size, chunks)
        self.assertLessEqual(chunk_size, tiktok_upload.CHUNK)

    def test_plan_covers_boundaries_and_whole_file(self):
        sizes = [1, tiktok_upload.CHUNK - 1, tiktok_upload.CHUNK,
                 tiktok_upload.CHUNK + 1, 92046756,
                 tiktok_upload.CHUNK * 3 + 123]
        for size in sizes:
            with self.subTest(size=size):
                chunk_size, chunks = tiktok_upload._chunk_plan(size)
                self.assertEqual(size // chunk_size, chunks)
                self.assertLessEqual(chunk_size, tiktok_upload.CHUNK)
                self.assertEqual(chunk_size * (chunks - 1) < size, True)
                self.assertLessEqual(size - chunk_size * (chunks - 1),
                                     2 * tiktok_upload.CHUNK)
                if size <= tiktok_upload.CHUNK:
                    self.assertEqual((chunk_size, chunks), (size, 1))

    def test_upload_ranges_cover_every_byte_exactly_once(self):
        payload = b"0123456789ABCDEFGH"  # 18 байт, три части при CHUNK=8
        init = MagicMock()
        init.json.return_value = {
            "data": {"upload_url": "https://upload.test/", "publish_id": "pub-1"},
            "error": {"code": "ok"},
        }
        sent = MagicMock(status_code=201)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "video.mp4")
            with open(path, "wb") as handle:
                handle.write(payload)
            with patch.object(tiktok_upload, "CHUNK", 8), \
                 patch.object(tiktok_upload, "_token", return_value="token"), \
                 patch.object(tiktok_upload.requests, "post", return_value=init) as post, \
                 patch.object(tiktok_upload.requests, "put", return_value=sent) as put:
                result = tiktok_upload.upload_draft(path, max_attempts=1,
                                                    log=lambda _msg: None)

        self.assertEqual(result, "pub-1")
        source = post.call_args.kwargs["json"]["source_info"]
        self.assertEqual(source, {"source": "FILE_UPLOAD", "video_size": 18,
                                  "chunk_size": 6, "total_chunk_count": 3})
        calls = put.call_args_list
        self.assertEqual([c.kwargs["headers"]["Content-Range"] for c in calls], [
            "bytes 0-5/18", "bytes 6-11/18", "bytes 12-17/18"])
        self.assertEqual(b"".join(c.kwargs["data"] for c in calls), payload)


if __name__ == "__main__":
    unittest.main()
