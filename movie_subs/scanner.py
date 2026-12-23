"""Folder scanning, clean movie title extraction, and CSV status reporting."""

from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .media import (
    SUPPORTED_VIDEO_EXTENSIONS,
    get_processed_output_path,
    inspect_video_subtitles,
)
from .subtitles import find_local_subtitles

CSV_FILENAME = "movies_subtitle_status.csv"
SKIP_DIR_NAMES = {"subs", "subtitles", "__pycache__", ".git", ".gallery"}


@dataclass
class MovieStatus:
    """Complete subtitle status for a single movie file."""

    folder: str
    movie_name: str
    movie_file: str
    movie_path: Path
    processed_path: Path | None
    has_english_embedded: bool
    has_portuguese_embedded: bool
    source_has_english_embedded: bool
    source_has_portuguese_embedded: bool
    has_image_subtitles: bool
    english_srt_path: Path | None
    portuguese_srt_path: Path | None

    def has_embedded(self, lang_key: str) -> bool:
        if lang_key == "english":
            return self.has_english_embedded
        if lang_key == "portuguese":
            return self.has_portuguese_embedded
        return False

    def local_srt(self, lang_key: str) -> Path | None:
        if lang_key == "english":
            return self.english_srt_path
        if lang_key == "portuguese":
            return self.portuguese_srt_path
        return None

    def missing_embedded(self, target_languages: list[str]) -> list[str]:
        return [lang for lang in target_languages if not self.has_embedded(lang)]

    def missing_downloadable(self, target_languages: list[str]) -> list[str]:
        return [
            lang
            for lang in target_languages
            if not self.has_embedded(lang) and self.local_srt(lang) is None
        ]

    def embeddable_local_subtitles(self, target_languages: list[str]) -> dict[str, Path]:
        result: dict[str, Path] = {}
        for lang in target_languages:
            srt = self.local_srt(lang)
            if srt and srt.is_file() and not self.has_embedded(lang):
                result[lang] = srt
        return result

    def is_complete(self, target_languages: list[str]) -> bool:
        return not self.missing_embedded(target_languages) and not self.has_image_subtitles

    def status_label(self, target_languages: list[str]) -> str:
        if self.is_complete(target_languages):
            return "Complete"
        missing_dl = self.missing_downloadable(target_languages)
        if not missing_dl:
            return "Ready to Embed"
        labels = {"english": "EN", "portuguese": "PT"}
        missing_str = " & ".join(labels.get(lang, lang.upper()) for lang in missing_dl)
        return f"Missing {missing_str}"


def extract_clean_movie_name(name: str) -> str:
    """Extract a clean movie title from a folder or release filename."""
    cleaned = re.split(r"[\(\[]", name)[0].strip()
    # Strip release year (1900-2099) if it is not the entire title (e.g. "1917")
    year_match = re.search(r"(?:^|[\s\._\-])((?:19|20)\d{2})(?:$|[\s\._\-])", cleaned)
    if year_match and year_match.start() > 0:
        cleaned = cleaned[: year_match.start()]
    # Strip common resolution/release tokens if they leaked in without a year
    cleaned = re.split(
        r"\b(?:2160p|1080p|720p|480p|4K|BluRay|BrRip|BDRip|WEBRip|WEB-DL|WEB|DVDRip|HDRip|x264|x265|HEVC|10bit|AAC|YTS|YIFY)\b",
        cleaned,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    cleaned = re.sub(r"[\._]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
    return cleaned or name


def list_video_files(root_folder: str | Path, *, include_processed: bool = False) -> list[Path]:
    """Recursively list supported video files under root_folder, skipping hidden/system folders."""
    root = Path(root_folder)
    if root.is_file():
        return [root] if root.suffix.lower() in SUPPORTED_VIDEO_EXTENSIONS else []
    if not root.is_dir():
        return []

    videos: list[Path] = []
    for current_root, dirs, files in os.walk(root):
        # Prune hidden directories, SRT- folders, and subtitle-only folders
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".")
            and not d.startswith("SRT-")
            and d.lower() not in SKIP_DIR_NAMES
        )
        for filename in sorted(files):
            if not filename.lower().endswith(SUPPORTED_VIDEO_EXTENSIONS):
                continue
            if not include_processed and filename.startswith("SRT-"):
                continue
            videos.append(Path(current_root) / filename)

    return videos


def inspect_movie_status(movie_path: str | Path, root_folder: str | Path, config: dict[str, Any]) -> MovieStatus:
    """Inspect a single movie (plus its SRT- processed counterpart and local SRTs)."""
    movie = Path(movie_path)
    root = Path(root_folder)
    try:
        rel_folder = str(movie.parent.relative_to(root))
        if rel_folder == ".":
            rel_folder = movie.parent.name
    except ValueError:
        rel_folder = movie.parent.name

    source_info = inspect_video_subtitles(movie, config)
    processed_candidate = get_processed_output_path(movie)
    processed_path = processed_candidate if processed_candidate.is_file() and processed_candidate != movie else None

    if processed_path is not None:
        effective_info = inspect_video_subtitles(processed_path, config)
    else:
        effective_info = source_info

    local_subs = find_local_subtitles(movie)
    name_source = movie.parent.name if movie.parent != root else movie.stem

    return MovieStatus(
        folder=rel_folder,
        movie_name=extract_clean_movie_name(name_source),
        movie_file=movie.name,
        movie_path=movie,
        processed_path=processed_path,
        has_english_embedded=effective_info.has_english_text,
        has_portuguese_embedded=effective_info.has_portuguese_text,
        source_has_english_embedded=source_info.has_english_text,
        source_has_portuguese_embedded=source_info.has_portuguese_text,
        has_image_subtitles=effective_info.has_image_subtitles,
        english_srt_path=local_subs["english"],
        portuguese_srt_path=local_subs["portuguese"],
    )


def scan_movies_folder(root_folder: str | Path, config: dict[str, Any], *, verbose: bool = True) -> list[MovieStatus]:
    """Scan all movies in root_folder and return their subtitle status records."""
    root = Path(root_folder)
    if not root.exists():
        print(f"ERROR: Folder not found: {root}")
        return []

    video_files = list_video_files(root)
    if verbose:
        print(f"Scanning {len(video_files)} video file(s) in {root}...")

    statuses: list[MovieStatus] = []
    target_langs = list(config.get("target_languages", ["english", "portuguese"]))

    for idx, video in enumerate(video_files, start=1):
        status = inspect_movie_status(video, root, config)
        statuses.append(status)
        if verbose:
            en_flag = "EN:Yes" if status.has_english_embedded else ("EN:SRT" if status.english_srt_path else "EN:No")
            pt_flag = "PT:Yes" if status.has_portuguese_embedded else ("PT:SRT" if status.portuguese_srt_path else "PT:No")
            print(f"  [{idx}/{len(video_files)}] {status.movie_name} ({en_flag}, {pt_flag}) -> {status.status_label(target_langs)}")

    return statuses


def export_status_csv(root_folder: str | Path, statuses: list[MovieStatus], config: dict[str, Any]) -> Path:
    """Write movies_subtitle_status.csv in root_folder."""
    root = Path(root_folder)
    target_dir = root if root.is_dir() else root.parent
    csv_path = target_dir / CSV_FILENAME
    target_langs = list(config.get("target_languages", ["english", "portuguese"]))

    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow([
            "Folder",
            "Movie Name",
            "Movie File",
            "Movie Path",
            "Processed Path",
            "Has English Subtitles",
            "Has Portuguese Subtitles",
            "Has Image Subtitles",
            "English SRT Path",
            "Portuguese SRT Path",
            "Status",
        ])
        for s in statuses:
            writer.writerow([
                s.folder,
                s.movie_name,
                s.movie_file,
                str(s.movie_path),
                str(s.processed_path) if s.processed_path else "",
                "Yes" if s.has_english_embedded else "No",
                "Yes" if s.has_portuguese_embedded else "No",
                "Yes" if s.has_image_subtitles else "No",
                str(s.english_srt_path) if s.english_srt_path else "",
                str(s.portuguese_srt_path) if s.portuguese_srt_path else "",
                s.status_label(target_langs),
            ])

    print(f"\nCSV report saved to: {csv_path}")
    return csv_path


def print_scan_summary(statuses: list[MovieStatus], config: dict[str, Any]) -> None:
    """Print a concise summary table of subtitle coverage across the scanned library."""
    target_langs = list(config.get("target_languages", ["english", "portuguese"]))
    total = len(statuses)
    complete = sum(1 for s in statuses if s.is_complete(target_langs))
    has_en = sum(1 for s in statuses if s.has_english_embedded)
    has_pt = sum(1 for s in statuses if s.has_portuguese_embedded)
    ready_embed = sum(1 for s in statuses if s.status_label(target_langs) == "Ready to Embed")
    missing_any = total - complete - ready_embed

    print("\n=== Subtitle Library Summary ===")
    print(f"  Total movies scanned      : {total}")
    print(f"  Complete (EN + PT + clean): {complete}")
    print(f"  Embedded English          : {has_en}/{total}")
    print(f"  Embedded Portuguese       : {has_pt}/{total}")
    print(f"  Ready to embed locally    : {ready_embed}")
    print(f"  Missing subtitle files    : {missing_any}")
