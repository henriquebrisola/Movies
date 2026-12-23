"""Command-line interface and streamlined interactive menu for AddSubToMovie."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import (
    get_config_file_path,
    get_default_folder,
    get_provider_credentials,
    load_config,
    save_config,
    set_default_folder,
)
from .media import (
    SUPPORTED_SUBTITLE_EXTENSIONS,
    SUPPORTED_VIDEO_EXTENSIONS,
    ensure_ffmpeg_installed,
    extract_pgs_subtitles,
)
from .scanner import (
    export_status_csv,
    list_video_files,
    print_scan_summary,
    scan_movies_folder,
)
from .workflow import (
    process_single_movie,
    split_episodes_into_folders,
    sync_movies,
)

LANG_ALIASES = {
    "en": "english",
    "eng": "english",
    "english": "english",
    "pt": "portuguese",
    "pt-br": "portuguese",
    "por": "portuguese",
    "portuguese": "portuguese",
}


def _parse_languages_arg(raw: str | None, config: dict[str, Any]) -> list[str]:
    if not raw:
        return list(config.get("target_languages", ["english", "portuguese"]))
    parsed: list[str] = []
    for token in raw.split(","):
        key = LANG_ALIASES.get(token.strip().lower())
        if key and key not in parsed:
            parsed.append(key)
    return parsed or list(config.get("target_languages", ["english", "portuguese"]))


def _resolve_folder(folder_arg: str | None, config: dict[str, Any], *, prompt_if_missing: bool = True) -> Path:
    if folder_arg:
        return Path(folder_arg.strip().strip('"'))
    default = get_default_folder(config)
    if default:
        return Path(default)
    if not prompt_if_missing:
        print("ERROR: No movies folder specified and no default_folder_path configured.")
        print("Set one with: python AddSubToMovie.py config --folder \"E:\\Videos\"")
        sys.exit(1)
    return Path(_prompt_set_default_folder(config))


def _prompt_set_default_folder(config: dict[str, Any]) -> str:
    example = r"E:\Videos" if sys.platform == "win32" else "/home/user/Movies"
    current = get_default_folder(config)
    if current:
        print(f"Current default folder: {current}")
    while True:
        entered = input(f"Enter default movies folder path (e.g., {example}): ").strip().strip('"')
        if entered:
            set_default_folder(entered, config)
            print(f"Saved default folder: {config['default_folder_path']}")
            return config["default_folder_path"]
        print("Path cannot be empty.")


def _pick_from_list(items: list[Path], label: str, root: Path | None = None) -> Path | None:
    if not items:
        print(f"No {label} found.")
        return None
    if len(items) == 1:
        print(f"Auto-selected: {items[0].name}")
        return items[0]

    print(f"\nAvailable {label}:")
    for idx, item in enumerate(items, start=1):
        display = str(item.relative_to(root)) if root and item.is_relative_to(root) else item.name
        print(f"  {idx}. {display}")
    raw = input(f"Select {label} number (or press Enter to cancel): ").strip()
    if not raw:
        return None
    try:
        choice = int(raw) - 1
        if 0 <= choice < len(items):
            return items[choice]
    except ValueError:
        pass
    print("Invalid selection.")
    return None


def _interactive_embed_single(config: dict[str, Any]) -> None:
    folder = _resolve_folder(None, config)
    videos = list_video_files(folder)
    movie = _pick_from_list(videos, "movies", root=folder)
    if not movie:
        return

    print("\nSubtitle mode:")
    print("  1. Auto (use local EN & PT .srt files and download any missing)")
    print("  2. Pick specific local subtitle file(s)")
    mode = input("Choose mode [1]: ").strip() or "1"

    if mode == "2":
        sub_files = sorted(
            f for f in movie.parent.iterdir()
            if f.is_file() and f.suffix.lower() in SUPPORTED_SUBTITLE_EXTENSIONS
        )
        selected = _pick_from_list(sub_files, "subtitle files")
        if not selected:
            return
        process_single_movie(movie, config, explicit_subtitles=[selected], auto_download=False)
    else:
        process_single_movie(movie, config, auto_download=True)


def _interactive_settings(config: dict[str, Any]) -> None:
    while True:
        creds = get_provider_credentials(config)
        print("\n=== Settings ===")
        print(f"  Config file            : {get_config_file_path()}")
        print(f"  1. Default folder      : {config.get('default_folder_path') or '(not set)'}")
        print(f"  2. Target languages    : {', '.join(config.get('target_languages', []))}")
        print(f"  3. Portuguese variant  : {config.get('portuguese_variant', 'pt-BR')}")
        print(f"  4. OpenSubtitles.com   : {'configured' if creds['opensubtitles_api_key'] else 'not configured (optional)'}")
        print(f"  5. SubDL API key       : {'configured' if creds['subdl_api_key'] else 'not configured (optional)'}")
        print("  0. Back")

        choice = input("Select setting to edit: ").strip()
        if choice == "1":
            _prompt_set_default_folder(config)
        elif choice == "2":
            val = input("Enter comma-separated languages (e.g. en,pt or en or pt): ").strip()
            if val:
                config["target_languages"] = _parse_languages_arg(val, config)
                save_config(config)
                print(f"Target languages set to: {config['target_languages']}")
        elif choice == "3":
            val = input("Preferred Portuguese variant ([1] pt-BR / [2] pt): ").strip()
            config["portuguese_variant"] = "pt" if val in ("2", "pt") else "pt-BR"
            save_config(config)
            print(f"Portuguese variant set to: {config['portuguese_variant']}")
        elif choice == "4":
            print("Get a free API key at https://www.opensubtitles.com/en/consumers")
            api_key = input("OpenSubtitles API key (leave blank to keep/skip): ").strip()
            username = input("OpenSubtitles username (optional): ").strip()
            password = input("OpenSubtitles password (optional): ").strip()
            providers = config.setdefault("providers", {})
            if api_key:
                providers["opensubtitles_api_key"] = api_key
            if username:
                providers["opensubtitles_username"] = username
            if password:
                providers["opensubtitles_password"] = password
            save_config(config)
            print("Saved OpenSubtitles settings.")
        elif choice == "5":
            print("Get a free API key at https://subdl.com/panel/api")
            api_key = input("SubDL API key (leave blank to cancel): ").strip()
            if api_key:
                config.setdefault("providers", {})["subdl_api_key"] = api_key
                save_config(config)
                print("Saved SubDL API key.")
        elif choice == "0" or choice == "":
            break
        else:
            print("Invalid option.")


def _interactive_tools(config: dict[str, Any]) -> None:
    print("\n=== Tools ===")
    print("  1. Extract PGS (.sup) subtitles from a movie or folder")
    print("  2. Organize episode files into numbered subfolders (01, 02, ...)")
    print("  0. Back")
    choice = input("Select tool: ").strip()
    if choice == "1":
        path_str = input("Enter video file or folder path: ").strip().strip('"')
        if path_str:
            extract_pgs_subtitles(path_str, config)
    elif choice == "2":
        path_str = input("Enter folder containing episode files: ").strip().strip('"')
        if path_str:
            split_episodes_into_folders(path_str)


def run_interactive_menu(config: dict[str, Any]) -> None:
    """Launch the simplified interactive CLI menu."""
    if not get_default_folder(config):
        print("Welcome! Let's set your default movies folder first.")
        _prompt_set_default_folder(config)

    while True:
        folder_display = get_default_folder(config) or "(not set)"
        langs_display = " + ".join(lang.title() for lang in config.get("target_languages", ["english", "portuguese"]))
        print("\n==========================================")
        print(f"  AddSubToMovie v{__version__}")
        print(f"  Folder: {folder_display}")
        print(f"  Target: {langs_display}")
        print("==========================================")
        print("  1. Sync all movies (Scan + Download missing EN/PT + Embed)")
        print("  2. Scan library & update CSV report")
        print("  3. Download missing subtitles only (EN & PT)")
        print("  4. Process a single movie")
        print("  5. Embed existing local subtitles (no download)")
        print("  6. Tools (Extract PGS / Split episodes)")
        print("  7. Settings (Folder, Languages, API keys)")
        print("  0. Exit")

        choice = input("\nSelect an option: ").strip()
        if choice == "1":
            sync_movies(_resolve_folder(None, config), config, download=True, embed=True)
        elif choice == "2":
            folder = _resolve_folder(None, config)
            statuses = scan_movies_folder(folder, config)
            if statuses:
                export_status_csv(folder, statuses, config)
                print_scan_summary(statuses, config)
        elif choice == "3":
            sync_movies(_resolve_folder(None, config), config, download=True, embed=False)
        elif choice == "4":
            _interactive_embed_single(config)
        elif choice == "5":
            sync_movies(_resolve_folder(None, config), config, download=False, embed=True)
        elif choice == "6":
            _interactive_tools(config)
        elif choice == "7":
            _interactive_settings(config)
        elif choice == "0":
            print("Goodbye!")
            break
        else:
            print("Invalid choice. Please enter a number from 0 to 7.")

        input("\nPress Enter to continue...")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="AddSubToMovie",
        description="Automatically download and embed TV-compatible English & Portuguese subtitles into movies.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command")

    # sync
    p_sync = subparsers.add_parser("sync", help="Scan folder, download missing EN/PT subtitles, embed into SRT-* files, and update CSV")
    p_sync.add_argument("folder", nargs="?", help="Movies folder (defaults to configured default_folder_path)")
    p_sync.add_argument("-l", "--languages", help="Comma-separated target languages (default: en,pt)")
    p_sync.add_argument("--no-download", action="store_true", help="Skip downloading; only embed already-present local .srt files")
    p_sync.add_argument("--no-embed", action="store_true", help="Skip embedding; only scan and download missing .srt files")
    p_sync.add_argument("--dry-run", action="store_true", help="Preview actions without downloading or modifying files")

    # scan
    p_scan = subparsers.add_parser("scan", help="Scan movies folder and export movies_subtitle_status.csv")
    p_scan.add_argument("folder", nargs="?", help="Movies folder (defaults to configured default_folder_path)")

    # download
    p_dl = subparsers.add_parser("download", help="Download missing EN/PT subtitles without embedding")
    p_dl.add_argument("folder", nargs="?", help="Movies folder (defaults to configured default_folder_path)")
    p_dl.add_argument("-l", "--languages", help="Comma-separated target languages (default: en,pt)")
    p_dl.add_argument("--dry-run", action="store_true", help="Preview downloads without writing files")

    # embed
    p_embed = subparsers.add_parser("embed", help="Embed subtitles into a single movie or all movies in a folder")
    p_embed.add_argument("movie", nargs="?", help="Movie file path (or omit with --all)")
    p_embed.add_argument("subtitles", nargs="*", help="Optional explicit subtitle file path(s)")
    p_embed.add_argument("--all", action="store_true", help="Embed local subtitles for all movies in the default folder")
    p_embed.add_argument("--folder", help="Movies folder when using --all")
    p_embed.add_argument("-l", "--languages", help="Comma-separated target languages (default: en,pt)")
    p_embed.add_argument("--no-download", action="store_true", help="Do not auto-download missing subtitles")
    p_embed.add_argument("--dry-run", action="store_true", help="Preview ffmpeg muxing without writing files")

    # extract-pgs
    p_pgs = subparsers.add_parser("extract-pgs", help="Extract PGS image subtitles (.sup) from a movie or folder")
    p_pgs.add_argument("path", help="Video file or folder path")
    p_pgs.add_argument("-l", "--languages", help="Comma-separated languages to extract (default: en,pt; use 'all' for any)")

    # split-episodes
    p_split = subparsers.add_parser("split-episodes", help="Move each loose episode video into its own numbered subfolder")
    p_split.add_argument("folder", help="Folder containing episode files")
    p_split.add_argument("--dry-run", action="store_true", help="Preview file moves without changing disk")

    # config
    p_cfg = subparsers.add_parser("config", help="View or update configuration settings")
    p_cfg.add_argument("--folder", help="Set default movies folder path")
    p_cfg.add_argument("--languages", help="Set default target languages (e.g. en,pt)")
    p_cfg.add_argument("--pt-variant", choices=["pt-BR", "pt"], help="Set preferred Portuguese variant")
    p_cfg.add_argument("--opensubtitles-api-key", help="Set OpenSubtitles.com API key")
    p_cfg.add_argument("--opensubtitles-username", help="Set OpenSubtitles.com username")
    p_cfg.add_argument("--opensubtitles-password", help="Set OpenSubtitles.com password")
    p_cfg.add_argument("--subdl-api-key", help="Set SubDL API key")

    return parser


def _handle_direct_path_shortcut(argv: list[str], config: dict[str, Any]) -> bool:
    """Handle drag-and-drop or direct path invocation: AddSubToMovie.py <movie_or_folder> [sub.srt]."""
    if not argv or argv[0].startswith("-"):
        return False
    known_cmds = {"sync", "scan", "download", "embed", "extract-pgs", "split-episodes", "config"}
    if argv[0] in known_cmds:
        return False

    first = Path(argv[0].strip('"'))
    if not first.exists():
        return False

    ensure_ffmpeg_installed()
    if first.is_dir():
        print(f"Folder detected -> running sync on: {first}")
        sync_movies(first, config, download=True, embed=True)
        return True
    if first.is_file() and first.suffix.lower() in SUPPORTED_VIDEO_EXTENSIONS:
        explicit_subs = [Path(a.strip('"')) for a in argv[1:] if Path(a.strip('"')).is_file()]
        print(f"Movie detected -> processing: {first.name}")
        process_single_movie(
            first,
            config,
            explicit_subtitles=explicit_subs or None,
            auto_download=not bool(explicit_subs),
        )
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    """Main entry point for both CLI subcommands and interactive execution."""
    args_list = list(sys.argv[1:] if argv is None else argv)
    config = load_config()

    # No arguments -> interactive menu
    if not args_list:
        ensure_ffmpeg_installed()
        run_interactive_menu(config)
        return 0

    # Drag-and-drop / quick path shortcut: python AddSubToMovie.py "E:\Videos\Movie\film.mkv"
    if _handle_direct_path_shortcut(args_list, config):
        return 0

    parser = _build_parser()
    args = parser.parse_args(args_list)

    if args.command == "config":
        changed = False
        if args.folder:
            set_default_folder(args.folder, config)
            changed = True
        if args.languages:
            config["target_languages"] = _parse_languages_arg(args.languages, config)
            changed = True
        if args.pt_variant:
            config["portuguese_variant"] = args.pt_variant
            changed = True
        providers = config.setdefault("providers", {})
        if args.opensubtitles_api_key is not None:
            providers["opensubtitles_api_key"] = args.opensubtitles_api_key.strip()
            changed = True
        if args.opensubtitles_username is not None:
            providers["opensubtitles_username"] = args.opensubtitles_username.strip()
            changed = True
        if args.opensubtitles_password is not None:
            providers["opensubtitles_password"] = args.opensubtitles_password.strip()
            changed = True
        if args.subdl_api_key is not None:
            providers["subdl_api_key"] = args.subdl_api_key.strip()
            changed = True
        if changed:
            save_config(config)
            print("Configuration updated.")

        creds = get_provider_credentials(config)
        print(f"Config path            : {get_config_file_path()}")
        print(f"Default folder         : {config.get('default_folder_path') or '(not set)'}")
        print(f"Target languages       : {', '.join(config.get('target_languages', []))}")
        print(f"Portuguese variant     : {config.get('portuguese_variant', 'pt-BR')}")
        print(f"Subliminal providers   : {', '.join(config.get('providers', {}).get('subliminal_providers', []))}")
        print(f"OpenSubtitles.com key  : {'set' if creds['opensubtitles_api_key'] else 'not set'}")
        print(f"SubDL API key          : {'set' if creds['subdl_api_key'] else 'not set'}")
        return 0

    if args.command == "split-episodes":
        split_episodes_into_folders(args.folder, dry_run=args.dry_run)
        return 0

    ensure_ffmpeg_installed()

    if args.command == "sync":
        folder = _resolve_folder(args.folder, config, prompt_if_missing=False)
        langs = _parse_languages_arg(args.languages, config)
        sync_movies(
            folder,
            config,
            download=not args.no_download,
            embed=not args.no_embed,
            dry_run=args.dry_run,
            target_languages=langs,
        )
        return 0

    if args.command == "scan":
        folder = _resolve_folder(args.folder, config, prompt_if_missing=False)
        statuses = scan_movies_folder(folder, config)
        if statuses:
            export_status_csv(folder, statuses, config)
            print_scan_summary(statuses, config)
        return 0

    if args.command == "download":
        folder = _resolve_folder(args.folder, config, prompt_if_missing=False)
        langs = _parse_languages_arg(args.languages, config)
        sync_movies(folder, config, download=True, embed=False, dry_run=args.dry_run, target_languages=langs)
        return 0

    if args.command == "embed":
        langs = _parse_languages_arg(args.languages, config)
        if args.all:
            folder = _resolve_folder(args.folder, config, prompt_if_missing=False)
            sync_movies(folder, config, download=not args.no_download, embed=True, dry_run=args.dry_run, target_languages=langs)
            return 0
        if args.movie:
            process_single_movie(
                args.movie,
                config,
                explicit_subtitles=args.subtitles or None,
                auto_download=not args.no_download and not bool(args.subtitles),
                dry_run=args.dry_run,
                target_languages=langs,
            )
            return 0
        _interactive_embed_single(config)
        return 0

    if args.command == "extract-pgs":
        if args.languages and args.languages.strip().lower() == "all":
            langs_set = set()
        else:
            langs_set = set(_parse_languages_arg(args.languages, config))
        extract_pgs_subtitles(args.path, config, languages=langs_set)
        return 0

    parser.print_help()
    return 1
