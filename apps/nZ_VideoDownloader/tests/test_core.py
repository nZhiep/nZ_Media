"""Unit tests cho lõi nZ_VideoDownloader."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nzdl.config import AppConfig
from nzdl.cookie_manager import (
    CookieManager,
    dict_to_cookie_header,
    mask_cookie,
    parse_cookie_header_string,
    write_netscape_cookie_file,
)
from datetime import datetime
from nzdl.douyin_extractor import _find_aweme_item, _item_to_media_info, _strip_watermark
from nzdl.media_converter import build_base_name
from nzdl.models import CookieMode, MediaInfo, MediaType, Platform, QualityPreset
from nzdl.url_parser import extract_douyin_id, extract_links_from_text, sanitize_filename


class TestUrlParser(unittest.TestCase):
    def test_extract_douyin_share_text_and_dedup(self) -> None:
        raw = (
            "7.48 复制打开抖音，看看【测试作品】 https://v.douyin.com/iRNBho6u/ 03/24\n"
            "Link dài: https://www.douyin.com/video/7345678901234567890。\n"
            "Trùng lại: https://v.douyin.com/iRNBho6u/\n"
            "YouTube: https://youtu.be/dQw4w9WgXcQ"
        )
        links = extract_links_from_text(raw)
        self.assertEqual(len(links), 3)
        self.assertEqual(links[0].platform, Platform.DOUYIN)
        self.assertTrue(links[0].is_short)
        self.assertEqual(links[1].platform, Platform.DOUYIN)
        self.assertEqual(links[1].item_id, "7345678901234567890")
        self.assertEqual(links[2].platform, Platform.YOUTUBE)

    def test_extract_douyin_modal_id(self) -> None:
        url = "https://www.douyin.com/user/MS4wLjABAAAA?modal_id=7399999999999999999"
        self.assertEqual(extract_douyin_id(url), "7399999999999999999")

    def test_sanitize_filename_windows(self) -> None:
        self.assertEqual(sanitize_filename('Video: <test> "A/B" | ok?'), "Video test A B ok")
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertLessEqual(len(sanitize_filename("a" * 200, max_len=50)), 50)


class TestCookieManager(unittest.TestCase):
    def test_parse_header_and_netscape(self) -> None:
        parsed = parse_cookie_header_string("Cookie: ttwid=abc123; sessionid=xyz; s_v_web_id=verify_1")
        self.assertEqual(parsed["ttwid"], "abc123")
        self.assertEqual(parsed["sessionid"], "xyz")
        self.assertIn("ttwid=abc123", dict_to_cookie_header(parsed))
        self.assertNotIn("abc123", mask_cookie(dict_to_cookie_header(parsed)))

        with tempfile.TemporaryDirectory() as td:
            nf = write_netscape_cookie_file(parsed, Path(td) / "cookies.txt")
            reparsed = parse_cookie_header_string(nf.read_text(encoding="utf-8"))
            self.assertEqual(reparsed, parsed)

    def test_cookie_off_mode(self) -> None:
        cfg = AppConfig(cookie_mode=CookieMode.OFF.value)
        cm = CookieManager(cfg)
        st = cm.ensure_auto_cookie(force_refresh=True)
        self.assertFalse(st.valid)


class TestDouyinExtractorHelpers(unittest.TestCase):
    def test_strip_watermark(self) -> None:
        wm = "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=v0200fg1&ratio=720p"
        clean = _strip_watermark(wm)
        self.assertIn("/play/", clean)
        self.assertNotIn("playwm", clean)

    def test_find_aweme_and_convert_video(self) -> None:
        payload = {
            "loaderData": {
                "video_(id)/page": {
                    "videoInfoRes": {
                        "item_list": [
                            {
                                "aweme_id": "7345678901234567890",
                                "desc": "Video đẹp không logo #douyin",
                                "author": {"nickname": "Tester"},
                                "video": {
                                    "duration": 15000,
                                    "play_addr": {
                                        "width": 1080,
                                        "height": 1920,
                                        "url_list": [
                                            "https://aweme.snssdk.com/aweme/v1/playwm/?video_id=123"
                                        ],
                                    },
                                    "cover": {"url_list": ["https://example.com/cover.jpg"]},
                                },
                                "music": {"play_url": {"url_list": ["https://example.com/music.mp3"]}},
                            }
                        ]
                    }
                }
            }
        }
        item = _find_aweme_item(payload)
        self.assertIsNotNone(item)
        info = _item_to_media_info(item, "https://v.douyin.com/abc/", QualityPreset.BEST)
        self.assertEqual(info.media_type, MediaType.VIDEO)
        self.assertEqual(info.author, "Tester")
        self.assertNotIn("playwm", info.video_url)
        self.assertEqual(info.audio_url, "https://example.com/music.mp3")

    def test_convert_slides(self) -> None:
        item = {
            "aweme_id": "7345678901234567891",
            "desc": "Bộ ảnh đẹp",
            "author": {"nickname": "PhotoUser"},
            "images": [
                {"url_list": ["https://example.com/1.webp", "https://example.com/1.jpeg"]},
                {"url_list": ["https://example.com/2.jpeg"]},
            ],
            "music": {"play_url": {"url_list": ["https://example.com/bg.mp3"]}},
        }
        info = _item_to_media_info(item, "https://v.douyin.com/note/", QualityPreset.BEST)
        self.assertEqual(info.media_type, MediaType.SLIDES)
        self.assertEqual(len(info.image_urls), 2)
        self.assertTrue(info.image_urls[0].endswith(".jpeg"))


class TestCustomFilename(unittest.TestCase):
    def _sample(self, author: str = "CreatorA") -> MediaInfo:
        return MediaInfo(
            platform=Platform.DOUYIN,
            item_id="7345678901",
            title="Video hay lắm",
            author=author,
        )

    def test_custom_literal_name_strips_extension(self) -> None:
        name = build_base_name(self._sample(), custom_name="Clip_Cua_Toi.mp4")
        self.assertEqual(name, "Clip_Cua_Toi")

    def test_template_with_variables_and_seq(self) -> None:
        fixed = datetime(2026, 12, 21, 9, 30, 5)
        name = build_base_name(
            self._sample(),
            template="Douyin_{date}_{n}_{author}",
            seq_index=3,
            now=fixed,
        )
        self.assertEqual(name, "Douyin_20261221_03_CreatorA")

    def test_missing_author_cleans_separator(self) -> None:
        name = build_base_name(self._sample(author=""), template="{author}_{title}")
        self.assertEqual(name, "Video hay lắm")

    def test_unknown_braces_do_not_crash(self) -> None:
        name = build_base_name(self._sample(), template="Clip_{unknown}_{n}", seq_index=2)
        self.assertEqual(name, "Clip_{unknown}_02")


if __name__ == "__main__":
    unittest.main()
