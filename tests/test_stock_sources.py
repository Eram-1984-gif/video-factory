import json
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from pipeline import stock_fetch


def _http_error(code):
    return urllib.error.HTTPError(
        "https://x.test", code, f"HTTP {code}", {}, None)


def _json_response(payload):
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class GetJsonFatalTests(unittest.TestCase):
    """Фатальные ошибки ключа не ретраятся — повторы ведут к 429-шторму."""

    def test_401_is_not_retried(self):
        with patch.object(stock_fetch.urllib.request, "urlopen",
                          side_effect=_http_error(401)) as urlopen, \
             patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                stock_fetch._get_json("https://api.test/x")
        self.assertEqual(urlopen.call_count, 1)

    def test_403_is_not_retried(self):
        with patch.object(stock_fetch.urllib.request, "urlopen",
                          side_effect=_http_error(403)) as urlopen, \
             patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                stock_fetch._get_json("https://api.test/x")
        self.assertEqual(urlopen.call_count, 1)

    def test_500_is_retried_until_success(self):
        good = _json_response({"hits": []})
        with patch.object(stock_fetch.urllib.request, "urlopen",
                          side_effect=[_http_error(500),
                                       _http_error(500), good]) as urlopen, \
             patch("time.sleep"):
            self.assertEqual(stock_fetch._get_json("https://api.test/x"),
                             {"hits": []})
        self.assertEqual(urlopen.call_count, 3)

    def test_transient_error_raises_after_all_tries(self):
        with patch.object(stock_fetch.urllib.request, "urlopen",
                          side_effect=_http_error(500)) as urlopen, \
             patch("time.sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                stock_fetch._get_json("https://api.test/x", tries=4)
        self.assertEqual(urlopen.call_count, 4)


class DeadProviderTests(unittest.TestCase):
    def setUp(self):
        stock_fetch._dead_providers.clear()
        self.addCleanup(stock_fetch._dead_providers.clear)

    def test_provider_banned_after_401_and_not_polled_again(self):
        broken = MagicMock(side_effect=_http_error(401))
        working = MagicMock(return_value=[{"id": "w1"}])
        sources = [("Pixabay Video", broken), ("Wikimedia Video", working)]
        collected = []
        with patch.object(stock_fetch, "_video_sources",
                          return_value=sources):
            stock_fetch._search_video_sources(
                ["q1", "q2"], 30, collected.extend, lambda _m: None)
        # 401 → провайдер отключён сразу, второй запрос к нему не ушёл
        self.assertEqual(broken.call_count, 1)
        self.assertIn("Pixabay Video", stock_fetch._dead_providers)
        # цепочка продолжилась следующим источником
        self.assertEqual(working.call_count, 2)
        self.assertEqual(collected, [{"id": "w1"}, {"id": "w1"}])
        with patch.object(stock_fetch, "_video_sources",
                          return_value=sources):
            stock_fetch._search_video_sources(
                ["q3"], 30, collected.extend, lambda _m: None)
        self.assertEqual(broken.call_count, 1)  # не дёргаем забаненного
        self.assertEqual(working.call_count, 3)

    def test_provider_banned_after_429(self):
        broken = MagicMock(side_effect=_http_error(429))
        with patch.object(stock_fetch, "_video_sources",
                          return_value=[("Pixabay Video", broken)]):
            stock_fetch._search_video_sources(
                ["q1", "q2"], 30, lambda _h: None, lambda _m: None)
        self.assertEqual(broken.call_count, 1)
        self.assertIn("Pixabay Video", stock_fetch._dead_providers)

    def test_non_ban_error_continues_queries_without_ban(self):
        flaky = MagicMock(side_effect=_http_error(500))
        with patch.object(stock_fetch, "_video_sources",
                          return_value=[("Wikimedia Video", flaky)]):
            stock_fetch._search_video_sources(
                ["q1", "q2"], 30, lambda _h: None, lambda _m: None)
        self.assertEqual(flaky.call_count, 2)
        self.assertEqual(stock_fetch._dead_providers, set())


class DownloadGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.dest = os.path.join(self.tmp, "clip.mp4")

    def _response(self, chunks, length=None):
        resp = MagicMock()
        resp.headers = ({} if length is None
                        else {"Content-Length": str(length)})
        resp.read.side_effect = list(chunks) + [b""]
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    def test_oversize_by_content_length_rejected_without_retry(self):
        resp = self._response([b"x" * 100],
                              length=stock_fetch.MAX_DOWNLOAD_BYTES + 1)
        with patch.object(stock_fetch.urllib.request, "urlopen",
                          return_value=resp) as urlopen, \
             patch("time.sleep"):
            self.assertFalse(stock_fetch._download("https://v.test/big.mp4",
                                                   self.dest))
        self.assertEqual(urlopen.call_count, 1)
        self.assertFalse(os.path.exists(self.dest))

    def test_oversize_while_streaming_rejected_without_retry(self):
        resp = self._response([b"x" * 1000])  # без Content-Length
        with patch.object(stock_fetch.urllib.request, "urlopen",
                          return_value=resp) as urlopen, \
             patch("time.sleep"):
            self.assertFalse(stock_fetch._download(
                "https://v.test/big.mp4", self.dest, max_bytes=100))
        self.assertEqual(urlopen.call_count, 1)
        self.assertFalse(os.path.exists(self.dest))


class NormaliserTests(unittest.TestCase):
    def test_pixabay_normalised_prefers_medium_rendition(self):
        hits = [{"id": 5, "duration": 12, "tags": "otter, paws",
                 "pageURL": "https://pixabay.com/videos/5",
                 "videos": {
                     "small": {"url": "https://v.test/s.mp4",
                               "width": 320, "height": 180},
                     "medium": {"url": "https://v.test/m.mp4",
                                "width": 640, "height": 360},
                     "large": {"url": "https://v.test/l.mp4",
                               "width": 1280, "height": 720}}}]
        out = stock_fetch._pixabay_normalised(hits)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["url"], "https://v.test/m.mp4")
        self.assertEqual(out[0]["id"], "pixabay_5")
        self.assertEqual(out[0]["provider"], "pixabay")

    def test_pexels_video_picks_rendition_nearest_1280(self):
        payload = {"videos": [{
            "id": 7, "duration": 12, "url": "https://pexels.com/video/7",
            "user": {"name": "Ann"},
            "video_files": [
                {"width": 400, "link": "https://v.test/400.mp4"},
                {"width": 1920, "link": "https://v.test/1920.mp4"},
                {"width": 1280, "link": "https://v.test/1280.mp4"}]}]}
        with patch.dict(os.environ, {"PEXELS_KEY": "test-key"}), \
             patch.object(stock_fetch, "_get_json", return_value=payload):
            out = stock_fetch._pexels_video_search("otter")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["url"], "https://v.test/1280.mp4")
        self.assertIn("Ann", out[0]["credit"])
        self.assertEqual(out[0]["provider"], "pexels")

    def test_pexels_video_without_key_returns_empty(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(stock_fetch._pexels_video_search("otter"), [])

    def test_wikimedia_keeps_only_video_files(self):
        payload = {"query": {"pages": {
            "1": {"pageid": 1, "title": "File:Otter.ogv",
                  "imageinfo": [{
                      "url": "https://upload.wikimedia.org/otter.ogv",
                      "mime": "video/ogg", "width": 640, "height": 480,
                      "extmetadata": {"ImageDescription":
                                      {"value": "<b>Otter</b> paws"}}}]},
            "2": {"pageid": 2, "title": "File:Cat.jpg",
                  "imageinfo": [{
                      "url": "https://upload.wikimedia.org/cat.jpg",
                      "mime": "image/jpeg"}]}}}}
        with patch.object(stock_fetch, "_get_json", return_value=payload):
            out = stock_fetch._wikimedia_video_search("otter")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["provider"], "wikimedia")
        self.assertIn("otter", out[0]["tags"])
        self.assertIn("paws", out[0]["tags"])
        self.assertIn("Wikimedia Commons", out[0]["credit"])

    def test_archive_prefers_512kb_mp4_within_size_limit(self):
        search_payload = {"response": {"docs": [
            {"identifier": "film1", "title": "Test Film"}]}}
        metadata_payload = {"files": [
            {"name": "film1.mp4", "size": "300000000"},
            {"name": "film1_512kb.mp4", "size": "50000000"}]}

        def fake_get_json(url, **_kwargs):
            if "advancedsearch" in url:
                return search_payload
            return metadata_payload

        with patch.object(stock_fetch, "_get_json",
                          side_effect=fake_get_json):
            out = stock_fetch._archive_video_search("test film")
        self.assertEqual(len(out), 1)
        self.assertIn("film1_512kb.mp4", out[0]["url"])
        self.assertEqual(out[0]["provider"], "archive")
        self.assertIn("archive.org/details/film1", out[0]["credit"])

    def test_archive_skips_files_over_size_limit(self):
        search_payload = {"response": {"docs": [
            {"identifier": "film2", "title": "Huge Film"}]}}
        metadata_payload = {"files": [
            {"name": "film2_4gb.mp4",
             "size": str(stock_fetch.MAX_DOWNLOAD_BYTES + 1)}]}

        def fake_get_json(url, **_kwargs):
            if "advancedsearch" in url:
                return search_payload
            return metadata_payload

        with patch.object(stock_fetch, "_get_json",
                          side_effect=fake_get_json):
            self.assertEqual(stock_fetch._archive_video_search("huge"), [])

    def test_nasa_prefers_small_or_preview_mp4(self):
        search_payload = {"collection": {"items": [
            {"data": [{"nasa_id": "ABC123", "title": "Earth view",
                       "keywords": ["earth", "space"]}]}]}}
        asset_payload = {"collection": {"items": [
            {"href": "https://images-assets.nasa.gov/video/ABC/ABC~orig.mp4"},
            {"href": "https://images-assets.nasa.gov/video/ABC/ABC~small.mp4"},
            {"href": "https://images-assets.nasa.gov/video/ABC/ABC.json"}]}}

        def fake_get_json(url, **_kwargs):
            if "/asset/" in url:
                return asset_payload
            return search_payload

        with patch.object(stock_fetch, "_get_json",
                          side_effect=fake_get_json):
            out = stock_fetch._nasa_video_search("earth")
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["url"].endswith("~small.mp4"))
        self.assertEqual(out[0]["provider"], "nasa")
        self.assertIn("earth", out[0]["tags"])


class VideoCandidateFilterTests(unittest.TestCase):
    def test_short_clips_and_small_frames_are_rejected(self):
        hits = [
            stock_fetch._video("t", 1, "https://v.test/1.mp4",
                               720, 1280, 2, "otter paws", "c"),   # короткий
            stock_fetch._video("t", 2, "https://v.test/2.mp4",
                               400, 300, 10, "otter paws", "c"),   # мелкий
            stock_fetch._video("t", 3, "https://v.test/3.mp4",
                               720, 1280, 10, "otter paws", "c"),  # годный
        ]
        out = stock_fetch._video_candidates(hits, ["otter"], True, set())
        self.assertEqual([item["id"] for item in out], ["t_3"])
        self.assertEqual(out[0]["_score"], 1)  # портрет при want_portrait

    def test_zero_size_unknown_dimensions_are_kept(self):
        hit = stock_fetch._video("archive", "f1", "https://v.test/f.mp4",
                                 0, 0, 10, "otter", "c")
        out = stock_fetch._video_candidates([hit], ["otter"], True, set())
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["_score"], 0)


class PhotoDeadProviderTests(unittest.TestCase):
    """Фотоцепочка получает тот же бан, что и видео: умерший Openverse
    (HTTP 401 на всё) не должен превращаться в 429-шторм на каждой сцене."""

    def setUp(self):
        stock_fetch._dead_providers.clear()
        self.addCleanup(stock_fetch._dead_providers.clear)
        self.tmp = tempfile.mkdtemp()

    def test_photo_provider_banned_after_401_and_skipped(self):
        broken = MagicMock(side_effect=_http_error(401))
        with patch.object(stock_fetch, "_photo_sources",
                          return_value=[("Openverse", broken)]):
            paths, total = stock_fetch._fetch_photos(
                ["q1", "q2"], ["apollo"], self.tmp, log=lambda _m: None)
        self.assertEqual((paths, total), ([], 0.0))
        self.assertEqual(broken.call_count, 1)
        self.assertIn("Openverse", stock_fetch._dead_providers)
        # повторный заход (следующая сцена) провайдера уже не дёргает
        with patch.object(stock_fetch, "_photo_sources",
                          return_value=[("Openverse", broken)]):
            stock_fetch._fetch_photos(["q3"], ["apollo"], self.tmp,
                                      log=lambda _m: None)
        self.assertEqual(broken.call_count, 1)

    def test_photo_provider_banned_after_429(self):
        broken = MagicMock(side_effect=_http_error(429))
        with patch.object(stock_fetch, "_photo_sources",
                          return_value=[("Openverse", broken)]):
            stock_fetch._fetch_photos(["q1", "q2"], ["apollo"], self.tmp,
                                      log=lambda _m: None)
        self.assertEqual(broken.call_count, 1)
        self.assertIn("Openverse", stock_fetch._dead_providers)

    def test_photo_chain_continues_with_next_provider(self):
        broken = MagicMock(side_effect=_http_error(401))
        working = MagicMock(return_value=[{
            "id": "w1", "url": "https://img.test/w1.jpg",
            "tags": "apollo 11 moon", "width": 800, "height": 1200,
            "provider": "wikimedia", "credit": "c"}])
        sources = [("Openverse", broken), ("Wikimedia Commons", working)]
        with patch.object(stock_fetch, "_photo_sources",
                          return_value=sources), \
             patch.object(stock_fetch, "_photo_to_clip",
                          return_value=os.path.join(self.tmp, "clip.mp4")):
            paths, total = stock_fetch._fetch_photos(
                ["q1"], ["apollo"], self.tmp, log=lambda _m: None)
        self.assertEqual(broken.call_count, 1)
        self.assertEqual(working.call_count, 1)
        self.assertEqual(len(paths), 1)
        self.assertGreater(total, 0)


class QueryDrivenLeniencyTests(unittest.TestCase):
    """Поисковые источники (archive/nasa/wikimedia) выдают результаты уже по
    фразе сцены: повторное требование must_tags и главного объекта темы их
    не душит. Правила расшифровки действуют и на них."""

    def _scene(self):
        return {"text": "Аполлон-11 совершает посадку на Луну",
                "queries": ["apollo 11 moonwalk"], "must_tags": ["apollo"],
                "item": ""}

    def test_query_driven_hit_survives_without_stock_tags(self):
        hit = stock_fetch._video("archive", "a1", "https://v.test/a.mp4",
                                 720, 1280, 10, "nasa apollo 11 moonwalk", "c")
        out = stock_fetch._video_candidates(
            [hit], ["moon"], True, set(), required_tags=["hotel"],
            scene=self._scene())
        self.assertEqual([item["id"] for item in out], ["archive_a1"])

    def test_stock_hit_still_needs_subject_tags(self):
        hit = stock_fetch._video("pixabay", "s1", "https://v.test/s.mp4",
                                 720, 1280, 10, "nasa apollo 11 moonwalk", "c")
        out = stock_fetch._video_candidates(
            [hit], ["moon"], True, set(), required_tags=["hotel"],
            scene=self._scene())
        self.assertEqual(out, [])  # required_tags для стоков сохранён

    def test_disambiguation_still_applies_to_query_driven(self):
        scene = {"text": "Сигнал «Вау!» поймал радиотелескоп",
                 "queries": ["wow signal"], "must_tags": ["telescope"],
                 "item": ""}
        bad = stock_fetch._video("archive", "b1", "https://v.test/b.mp4",
                                 720, 1280, 10, "railway signal system", "c")
        good = stock_fetch._video("archive", "b2", "https://v.test/b2.mp4",
                                  720, 1280, 10,
                                  "big ear radio telescope wow", "c")
        out = stock_fetch._video_candidates([bad, good], [], True, set(),
                                            scene=scene)
        self.assertEqual([item["id"] for item in out], ["archive_b2"])


if __name__ == "__main__":
    unittest.main()
