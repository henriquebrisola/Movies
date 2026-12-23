"""Automated tests for movie_subs (config migration, detection, FFmpeg muxing, workflow)."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from movie_subs.config import DEFAULT_CONFIG, _parse_maybe_double_encoded_json, load_config, match_language_tag
from movie_subs.media import (
    check_ffmpeg_installed,
    decode_subtitle_bytes,
    embed_subtitles,
    get_processed_output_path,
    inspect_video_subtitles,
)
from movie_subs.scanner import extract_clean_movie_name, inspect_movie_status, scan_movies_folder
from movie_subs.subtitles import detect_srt_language, find_local_subtitles
from movie_subs.workflow import split_episodes_into_folders, sync_movies

SAMPLE_EN_SRT = """1
00:00:00,100 --> 00:00:00,900
Hello there, what are you doing here? This is the English subtitle track.
"""

SAMPLE_PT_SRT = """1
00:00:00,100 --> 00:00:00,900
Olá, você não sabe o que está acontecendo aqui? Atenção com a pontuação!
"""


class TestConfigAndParsing(unittest.TestCase):
    def test_double_encoded_json_recovery(self) -> None:
        raw = '"[\\"subrip\\", \\"ass\\", \\"srt\\"]"'
        self.assertEqual(_parse_maybe_double_encoded_json(raw), ["subrip", "ass", "srt"])

    def test_language_tag_matching(self) -> None:
        self.assertEqual(match_language_tag("eng", DEFAULT_CONFIG), "english")
        self.assertEqual(match_language_tag("English (SDH)", DEFAULT_CONFIG), "english")
        self.assertEqual(match_language_tag("por", DEFAULT_CONFIG), "portuguese")
        self.assertEqual(match_language_tag("pt-BR", DEFAULT_CONFIG), "portuguese")
        self.assertEqual(match_language_tag("Brazilian Portuguese", DEFAULT_CONFIG), "portuguese")
        self.assertIsNone(match_language_tag("jpn", DEFAULT_CONFIG))

    def test_clean_movie_name(self) -> None:
        self.assertEqual(extract_clean_movie_name("12 Angry Men (1997) [1080p] [BluRay] [YTS.MX]"), "12 Angry Men")
        self.assertEqual(
            extract_clean_movie_name("A.Wolf.At.The.Door.2013.DVDRip.x264-RedBlade[hotpena]"),
            "A Wolf At The Door",
        )
        self.assertEqual(extract_clean_movie_name("1917 (2019) [1080p]"), "1917")


class TestSubtitleDetection(unittest.TestCase):
    def test_filename_and_content_detection_including_cp1252(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            en_named = root / "Movie.2020-English.srt"
            pt_named = root / "Movie.2020.pt-BR.srt"
            en_ambiguous = root / "Movie.2020.srt"
            pt_cp1252 = root / "Legenda.srt"

            en_named.write_text(SAMPLE_EN_SRT, encoding="utf-8")
            pt_named.write_text(SAMPLE_PT_SRT, encoding="utf-8")
            en_ambiguous.write_text(SAMPLE_EN_SRT, encoding="utf-8")
            pt_cp1252.write_bytes(SAMPLE_PT_SRT.encode("cp1252"))

            self.assertEqual(detect_srt_language(en_named), "english")
            self.assertEqual(detect_srt_language(pt_named), "portuguese")
            self.assertEqual(detect_srt_language(en_ambiguous), "english")
            self.assertEqual(detect_srt_language(pt_cp1252), "portuguese")

            decoded = decode_subtitle_bytes(pt_cp1252.read_bytes())
            self.assertIn("você não", decoded)
            self.assertIn("pontuação", decoded)

    def test_find_local_subtitles_checks_subs_subfolder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            movie_dir = Path(tmp) / "My Movie (2022)"
            subs_dir = movie_dir / "Subs"
            subs_dir.mkdir(parents=True)

            movie = movie_dir / "My.Movie.2022.1080p.mkv"
            movie.write_bytes(b"fake")
            en_sub = subs_dir / "2_English.srt"
            pt_sub = movie_dir / "My.Movie.2022.pt-BR.srt"
            en_sub.write_text(SAMPLE_EN_SRT, encoding="utf-8")
            pt_sub.write_text(SAMPLE_PT_SRT, encoding="utf-8")

            found = find_local_subtitles(movie)
            self.assertEqual(found["english"], en_sub)
            self.assertEqual(found["portuguese"], pt_sub)


@unittest.skipUnless(check_ffmpeg_installed(), "ffmpeg/ffprobe not installed")
class TestFFmpegMuxingAndWorkflow(unittest.TestCase):
    def _create_dummy_video(self, path: Path) -> None:
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:d=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-y",
            str(path),
        ]
        subprocess.run(cmd, check=True)

    def test_embed_both_en_and_pt_into_mkv_and_mp4(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_config(root / "config.json")

            en_srt = root / "sample.en.srt"
            pt_srt = root / "sample.pt-BR.srt"
            en_srt.write_text(SAMPLE_EN_SRT, encoding="utf-8")
            # Intentionally write Portuguese SRT in CP1252 to verify UTF-8 normalization
            pt_srt.write_bytes(SAMPLE_PT_SRT.encode("cp1252"))

            for ext in (".mkv", ".mp4"):
                video = root / f"Test.Movie.2024{ext}"
                self._create_dummy_video(video)

                out = embed_subtitles(
                    video,
                    {"english": en_srt, "portuguese": pt_srt},
                    cfg,
                )
                self.assertIsNotNone(out)
                assert out is not None
                self.assertTrue(out.is_file())
                self.assertEqual(out, get_processed_output_path(video))

                info = inspect_video_subtitles(out, cfg)
                self.assertTrue(info.has_english_text, f"Missing EN in {ext}")
                self.assertTrue(info.has_portuguese_text, f"Missing PT in {ext}")
                self.assertFalse(info.has_image_subtitles)

                # Verify clean metadata without literal quotes
                titles = {s.canonical_language: s.title_raw for s in info.streams}
                self.assertEqual(titles.get("english"), "English")
                self.assertEqual(titles.get("portuguese"), "Portuguese")

            # Verify Portuguese accents survived muxing intact inside MKV
            extracted_pt = root / "extracted_pt.srt"
            subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(root / "SRT-Test.Movie.2024.mkv"),
                    "-map",
                    "0:s:1",
                    "-y",
                    str(extracted_pt),
                ],
                check=True,
            )
            extracted_text = extracted_pt.read_text(encoding="utf-8")
            self.assertIn("você não", extracted_text)
            self.assertIn("pontuação", extracted_text)

    def test_incremental_upgrade_preserves_existing_english_when_adding_portuguese(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = load_config(root / "config.json")
            movie_dir = root / "Sample Film (2023) [1080p]"
            movie_dir.mkdir()

            movie = movie_dir / "Sample.Film.2023.mkv"
            self._create_dummy_video(movie)

            # Step 1: Embed only English, then delete local .en.srt (simulating legacy run)
            en_srt = movie_dir / "Sample.Film.2023.en.srt"
            en_srt.write_text(SAMPLE_EN_SRT, encoding="utf-8")
            out1 = embed_subtitles(movie, {"english": en_srt}, cfg)
            self.assertIsNotNone(out1)
            en_srt.unlink()

            status_mid = inspect_movie_status(movie, root, cfg)
            self.assertTrue(status_mid.has_english_embedded)
            self.assertFalse(status_mid.has_portuguese_embedded)

            # Step 2: Drop Portuguese .srt and run sync (no download)
            pt_srt = movie_dir / "Sample.Film.2023.pt-BR.srt"
            pt_srt.write_text(SAMPLE_PT_SRT, encoding="utf-8")

            statuses = sync_movies(root, cfg, download=False, embed=True)
            self.assertEqual(len(statuses), 1)
            self.assertTrue(statuses[0].has_english_embedded)
            self.assertTrue(statuses[0].has_portuguese_embedded)
            self.assertTrue(statuses[0].is_complete(["english", "portuguese"]))
            self.assertTrue((root / "movies_subtitle_status.csv").is_file())


class TestEpisodeSplitter(unittest.TestCase):
    def test_split_episodes_moves_videos_and_matching_subs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Show.S01E01.mkv").write_bytes(b"v1")
            (root / "Show.S01E01.en.srt").write_text(SAMPLE_EN_SRT, encoding="utf-8")
            (root / "Show.S01E02.mkv").write_bytes(b"v2")

            moved = split_episodes_into_folders(root)
            self.assertEqual(moved, 2)
            self.assertTrue((root / "01" / "Show.S01E01.mkv").is_file())
            self.assertTrue((root / "01" / "Show.S01E01.en.srt").is_file())
            self.assertTrue((root / "02" / "Show.S01E02.mkv").is_file())


if __name__ == "__main__":
    unittest.main()
