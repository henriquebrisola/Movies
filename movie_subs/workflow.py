"""High-level orchestration workflows: full library sync, single movie processing, and episode splitting."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .media import (
    SUPPORTED_SUBTITLE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    embed_subtitles,
    get_processed_output_path,
)
from .scanner import (
    MovieStatus,
    export_status_csv,
    inspect_movie_status,
    print_scan_summary,
    scan_movies_folder,
)
from .subtitles import detect_srt_language, download_missing_subtitles


def _select_mux_inputs(
    status: MovieStatus,
    local_subs: dict[str, Path | None],
    target_languages: list[str],
) -> tuple[Path, dict[str, Path]] | None:
    """Decide which source video and external subtitles to mux so no embedded tracks are lost.

    Returns (input_video_path, external_subtitles_to_add) or None if no muxing is needed.
    """
    missing_emb = status.missing_embedded(target_languages)
    new_subs_for_missing: dict[str, Path] = {}
    for lang in missing_emb:
        srt = local_subs.get(lang)
        if srt and srt.is_file():
            new_subs_for_missing[lang] = srt

    # Nothing new to add and no unwanted image subtitles left to strip
    if not new_subs_for_missing and not status.has_image_subtitles:
        return None

    # If effective file has image subtitles and no text subs at all (internal or external), nothing to mux
    has_any_text = (
        status.has_english_embedded
        or status.has_portuguese_embedded
        or bool(new_subs_for_missing)
    )
    if not has_any_text:
        return None

    # Prefer rebuilding from the original movie file when possible so we stay 1 hop from the source.
    # Only use an existing SRT-* file as input if it contains an embedded language track that
    # the original source lacks AND we no longer have a local .srt file for.
    use_processed_as_input = False
    if status.processed_path and status.processed_path.is_file():
        for lang in target_languages:
            proc_has = status.has_embedded(lang)
            src_has = (
                status.source_has_english_embedded
                if lang == "english"
                else status.source_has_portuguese_embedded
            )
            has_local = bool(local_subs.get(lang) and local_subs[lang].is_file())
            if proc_has and not src_has and not has_local:
                use_processed_as_input = True
                break

    if use_processed_as_input and status.processed_path:
        # Keep existing text tracks inside SRT-* and add only the newly missing ones
        return status.processed_path, new_subs_for_missing

    # Rebuild cleanly from the original movie: keep any text subs already in original + add local SRTs for languages original lacks
    external_for_original: dict[str, Path] = {}
    for lang in target_languages:
        src_has = (
            status.source_has_english_embedded
            if lang == "english"
            else status.source_has_portuguese_embedded
        )
        srt = local_subs.get(lang)
        if not src_has and srt and srt.is_file():
            external_for_original[lang] = srt

    return status.movie_path, external_for_original


def process_movie_status(
    status: MovieStatus,
    config: dict[str, Any],
    *,
    download: bool = True,
    embed: bool = True,
    dry_run: bool = False,
    target_languages: list[str] | None = None,
) -> dict[str, int]:
    """Run download + embed steps for a single MovieStatus. Returns counts of actions taken."""
    langs = target_languages or list(config.get("target_languages", ["english", "portuguese"]))
    stats = {"downloaded": 0, "embedded": 0, "skipped": 0, "failed": 0}

    if status.is_complete(langs):
        stats["skipped"] += 1
        return stats

    local_subs: dict[str, Path | None] = {
        "english": status.english_srt_path,
        "portuguese": status.portuguese_srt_path,
    }

    missing_dl = status.missing_downloadable(langs)
    if download and missing_dl:
        downloaded = download_missing_subtitles(status.movie_path, missing_dl, config, dry_run=dry_run)
        for lang_key, path in downloaded.items():
            local_subs[lang_key] = path
            stats["downloaded"] += 1

    if not embed:
        return stats

    mux_plan = _select_mux_inputs(status, local_subs, langs)
    if mux_plan is None:
        stats["skipped"] += 1
        return stats

    input_video, external_subs = mux_plan
    output_path = get_processed_output_path(status.movie_path)
    result = embed_subtitles(
        input_video,
        external_subs,
        config,
        output_path=output_path,
        keep_existing_text=True,
        dry_run=dry_run,
    )
    if result is not None:
        stats["embedded"] += 1
    else:
        stats["failed"] += 1

    return stats


def sync_movies(
    root_folder: str | Path,
    config: dict[str, Any],
    *,
    download: bool = True,
    embed: bool = True,
    dry_run: bool = False,
    target_languages: list[str] | None = None,
) -> list[MovieStatus]:
    """Scan folder, automatically download missing EN/PT subtitles, embed them, and update CSV."""
    root = Path(root_folder)
    langs = target_languages or list(config.get("target_languages", ["english", "portuguese"]))

    statuses = scan_movies_folder(root, config, verbose=True)
    if not statuses:
        return []

    if not dry_run:
        export_status_csv(root, statuses, config)

    totals = {"downloaded": 0, "embedded": 0, "skipped": 0, "failed": 0}

    pending = [s for s in statuses if not s.is_complete(langs)]
    print(f"\nProcessing {len(pending)} movie(s) needing subtitles or muxing (target: {', '.join(langs)})...")

    for idx, status in enumerate(pending, start=1):
        print(f"\n[{idx}/{len(pending)}] {status.movie_name} ({status.movie_file})")
        res = process_movie_status(
            status,
            config,
            download=download,
            embed=embed,
            dry_run=dry_run,
            target_languages=langs,
        )
        for key in totals:
            totals[key] += res[key]

    # Re-scan after modifications so the CSV and summary reflect the final state
    if not dry_run and (totals["downloaded"] > 0 or totals["embedded"] > 0):
        print("\nRefreshing CSV status report...")
        statuses = scan_movies_folder(root, config, verbose=False)
        export_status_csv(root, statuses, config)

    print_scan_summary(statuses, config)
    print("\n=== Run Actions ===")
    print(f"  Subtitles downloaded: {totals['downloaded']}")
    print(f"  Movies embedded     : {totals['embedded']}")
    print(f"  Skipped/unchanged   : {totals['skipped']}")
    if totals["failed"]:
        print(f"  Failed              : {totals['failed']}")

    return statuses


def process_single_movie(
    movie_path: str | Path,
    config: dict[str, Any],
    *,
    explicit_subtitles: list[str | Path] | None = None,
    auto_download: bool = True,
    dry_run: bool = False,
    target_languages: list[str] | None = None,
) -> Path | None:
    """Process a single movie file: use explicit subtitles if given, else auto-detect/download EN & PT."""
    movie = Path(movie_path)
    if not movie.is_file():
        print(f"ERROR: Movie file not found: {movie}")
        return None

    langs = target_languages or list(config.get("target_languages", ["english", "portuguese"]))

    if explicit_subtitles:
        ext_map: dict[str, Path] = {}
        for sub in explicit_subtitles:
            sub_p = Path(sub)
            if not sub_p.is_file():
                print(f"WARNING: Subtitle file not found: {sub_p}")
                continue
            detected = detect_srt_language(sub_p)
            if not detected:
                print(f"Could not auto-detect language for '{sub_p.name}'.")
                choice = input("Specify language ([e]nglish / [p]ortuguese, default e): ").strip().lower()
                detected = "portuguese" if choice.startswith("p") else "english"
            ext_map[detected] = sub_p

        if not ext_map:
            print("No valid subtitle files provided.")
            return None

        return embed_subtitles(
            movie,
            ext_map,
            config,
            output_path=get_processed_output_path(movie),
            keep_existing_text=True,
            dry_run=dry_run,
        )

    # Automatic mode for a single movie
    status = inspect_movie_status(movie, movie.parent, config)
    if status.is_complete(langs):
        print(f"Movie '{status.movie_name}' already has all target subtitles ({', '.join(langs)}).")
        return status.processed_path or status.movie_path

    res = process_movie_status(
        status,
        config,
        download=auto_download,
        embed=True,
        dry_run=dry_run,
        target_languages=langs,
    )
    if res["embedded"] > 0:
        return get_processed_output_path(movie)
    return None


def split_episodes_into_folders(source_dir: str | Path, *, dry_run: bool = False) -> int:
    """Move each loose video file (and its matching subtitles) into numbered subfolders (01, 02, ...)."""
    src = Path(source_dir)
    if not src.is_dir():
        print(f"ERROR: Folder not found: {src}")
        return 0

    loose_videos = sorted(
        f for f in src.iterdir()
        if f.is_file() and f.suffix.lower() in SUPPORTED_VIDEO_EXTENSIONS
    )
    if not loose_videos:
        print(f"No loose video files found in {src}.")
        return 0

    loose_subs = [
        f for f in src.iterdir()
        if f.is_file() and f.suffix.lower() in SUPPORTED_SUBTITLE_EXTENSIONS
    ]

    width = max(2, len(str(len(loose_videos))))
    moved = 0

    for idx, video in enumerate(loose_videos, start=1):
        subfolder = src / f"{idx:0{width}d}"
        matching_subs = [s for s in loose_subs if s.stem.lower().startswith(video.stem.lower())]

        if dry_run:
            print(f"[DRY RUN] Would move {video.name} (+{len(matching_subs)} sub(s)) -> {subfolder.name}/")
            moved += 1
            continue

        subfolder.mkdir(exist_ok=True)
        shutil.move(str(video), str(subfolder / video.name))
        for sub in matching_subs:
            if sub.exists():
                shutil.move(str(sub), str(subfolder / sub.name))
        print(f"Moved {video.name} (+{len(matching_subs)} sub(s)) -> {subfolder.name}/")
        moved += 1

    print(f"Organized {moved} episode(s) into subfolders.")
    return moved
