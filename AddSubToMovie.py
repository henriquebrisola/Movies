#!/usr/bin/env python3
"""AddSubToMovie — Automatically download and embed TV-compatible EN & PT subtitles.

Run without arguments for the interactive menu, or pass a subcommand / file / folder path:
    python AddSubToMovie.py                      # Interactive menu
    python AddSubToMovie.py sync                 # Scan + download missing EN/PT + embed
    python AddSubToMovie.py scan                 # Scan folder and export CSV report
    python AddSubToMovie.py download             # Download missing EN/PT .srt files only
    python AddSubToMovie.py embed "movie.mkv"    # Process a single movie
    python AddSubToMovie.py "E:\\Videos\\Movie"  # Drag-and-drop / quick path shortcut
"""

from __future__ import annotations

import sys

from movie_subs.cli import main
from movie_subs.config import get_default_folder, load_config, save_config, set_default_folder
from movie_subs.media import embed_subtitles, extract_pgs_subtitles, inspect_video_subtitles
from movie_subs.scanner import export_status_csv, list_video_files, scan_movies_folder
from movie_subs.subtitles import download_missing_subtitles, find_local_subtitles
from movie_subs.workflow import process_single_movie, split_episodes_into_folders, sync_movies

__all__ = [
    "download_missing_subtitles",
    "embed_subtitles",
    "export_status_csv",
    "extract_pgs_subtitles",
    "find_local_subtitles",
    "get_default_folder",
    "inspect_video_subtitles",
    "list_video_files",
    "load_config",
    "main",
    "process_single_movie",
    "save_config",
    "scan_movies_folder",
    "set_default_folder",
    "split_episodes_into_folders",
    "sync_movies",
]

if __name__ == "__main__":
    raise SystemExit(main())
