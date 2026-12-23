# AddSubToMovie

Automatically find, download, and embed **TV-compatible text subtitles** in **English** and **Portuguese (PT-BR / PT)** into `.mp4` and `.mkv` movies using `ffmpeg` and `ffprobe`.

## Key Features

- **Dual-language goal (English + Portuguese)**: Tracks and ensures both English (`eng`) and Portuguese (`por`, preferring `pt-BR` with fallback to `pt`) text subtitle tracks for every movie.
- **Automatic subtitle downloading**: Searches multiple providers out of the box (`yts-subs.com` + `subliminal` providers like BSPlayer, Podnapisi, Gestdown, TVSubtitles), with optional support for **OpenSubtitles.com** and **SubDL** API keys for even higher coverage.
- **TV-compatible output & lossless copy**:
  - Supports `.mp4` (`mov_text`) and `.mkv` (`srt` / `subrip`).
  - Removes image-based subtitles (such as Blu-ray `hdmv_pgs_subtitle` / `dvd_subtitle`) that many TVs cannot render.
  - Copies video (`-c:v copy`) and all audio tracks (`-c:a copy`) with zero re-encoding or quality loss.
  - **Non-destructive**: Original movie files are never modified; processed files are written atomically to `SRT-<original_filename>` in the same folder.
- **Automatic UTF-8 encoding normalization**: Detects UTF-8, UTF-16, and Windows-1252 / Latin-1 subtitle files automatically so Portuguese accented characters (`ç`, `ã`, `õ`, `é`, `ê`, etc.) never appear corrupted.
- **Smart local subtitle detection**: Scans both the movie folder and nested `Subs/` / `Subtitles/` folders, classifying `.srt` files as English or Portuguese from filename tags or dialogue text when filenames have no language suffix.
- **Incremental upgrades**: If an existing `SRT-*` file already has English embedded and Portuguese is added later, the existing track is preserved alongside the new track.
- **Simple execution**: Double-click `AddSubToMovie.bat`, drag-and-drop a movie or folder onto it, use the interactive menu, or run one-line CLI commands.

---

## Requirements

1. **Python 3.10+**
2. **FFmpeg & FFprobe** installed and available in your system `PATH` ([download FFmpeg](https://ffmpeg.org/download.html)).
3. **Python dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

---

## Quick Start

### Option 1: Double-click or Drag-and-Drop (Windows)

- **Double-click** `AddSubToMovie.bat` to launch the interactive menu.
- **Drag and drop** a movie file (`.mp4`/`.mkv`) or a movie folder onto `AddSubToMovie.bat` to automatically download missing English & Portuguese subtitles and embed them into `SRT-<movie>`.

### Option 2: One-Command Full Library Sync

```bash
python AddSubToMovie.py sync
```

This single command:
1. Scans your configured movies folder (and inspects both original files and existing `SRT-*` outputs).
2. Exports `movies_subtitle_status.csv`.
3. Automatically downloads any missing **English** and **Portuguese** `.srt` files.
4. Embeds both text tracks into `SRT-<movie>` while stripping image-based subtitles.
5. Refreshes `movies_subtitle_status.csv` and prints a summary.

> Tip: Add `--dry-run` first to preview what would be downloaded and muxed without changing any files:
> ```bash
> python AddSubToMovie.py sync --dry-run
> ```

---

## CLI Reference

Run `python AddSubToMovie.py` with no arguments for the interactive menu, pass a file/folder path directly as a shortcut, or use any subcommand below:

| Command | Description |
| --- | --- |
| `python AddSubToMovie.py` | Open the interactive menu |
| `python AddSubToMovie.py sync [folder]` | Full workflow: scan, download missing EN/PT, embed, update CSV |
| `python AddSubToMovie.py scan [folder]` | Scan folder and export `movies_subtitle_status.csv` |
| `python AddSubToMovie.py download [folder]` | Download missing EN/PT `.srt` files without muxing |
| `python AddSubToMovie.py embed <movie> [subs...]` | Embed subtitles into a single movie (auto-downloads if no subs passed) |
| `python AddSubToMovie.py embed --all` | Embed local/missing subtitles for all movies in the default folder |
| `python AddSubToMovie.py extract-pgs <path>` | Extract PGS (`hdmv_pgs_subtitle`) image tracks to `.sup` files |
| `python AddSubToMovie.py split-episodes <folder>` | Move each loose episode video (+ matching `.srt`) into `01/`, `02/`, ... |
| `python AddSubToMovie.py config [options]` | View or update settings (folder, target languages, API keys) |

### Common Examples

```bash
# Sync a specific folder
python AddSubToMovie.py sync "E:\Videos"

# Preview sync without downloading or writing files
python AddSubToMovie.py sync --dry-run

# Only embed already-downloaded local .srt files (no network calls)
python AddSubToMovie.py sync --no-download

# Only download missing Portuguese subtitles
python AddSubToMovie.py download -l pt

# Process a single movie automatically (auto-detects local SRTs + downloads missing EN/PT)
python AddSubToMovie.py "E:\Videos\The Matrix (1999)\The.Matrix.1999.1080p.mp4"

# Embed specific local subtitle files into a movie
python AddSubToMovie.py embed "movie.mkv" "movie.en.srt" "movie.pt-BR.srt"

# Extract English & Portuguese PGS (.sup) subtitle tracks from a folder
python AddSubToMovie.py extract-pgs "E:\Videos\Anime"

# Organize episode files into numbered subfolders (01, 02, ...)
python AddSubToMovie.py split-episodes "E:\Videos\My Series"
```

---

## Subtitle Providers & Optional API Keys

Out of the box, no accounts or API keys are required:
1. **`yts-subs.com`** — Zero-config movie subtitle provider supporting `English`, `Brazilian Portuguese (pt-BR)`, and `Portuguese (pt)`.
2. **`subliminal`** — Queries `bsplayer` (file-hash matching), `podnapisi`, `gestdown`, and `tvsubtitles`.

For even higher match rates (especially on obscure or non-YTS releases), you can optionally add free API keys for **OpenSubtitles.com** and/or **SubDL**:

```bash
# Configure via CLI (saved in config.json)
python AddSubToMovie.py config --opensubtitles-api-key "YOUR_KEY" --opensubtitles-username "USER" --opensubtitles-password "PASS"
python AddSubToMovie.py config --subdl-api-key "YOUR_SUBDL_KEY"
```

Alternatively, provide them via environment variables:
- `OPENSUBTITLES_API_KEY`, `OPENSUBTITLES_USERNAME`, `OPENSUBTITLES_PASSWORD`
- `SUBDL_API_KEY`

---

## Configuration

Settings are stored in JSON format:
- **Windows**: `%APPDATA%\AddSubToMovies\config.json`
- **Linux / macOS**: `~/.config/AddSubToMovies/config.json`

If an older `config.txt` from v1 exists, it is migrated automatically on first run.

```json
{
  "default_folder_path": "E:\\Videos",
  "target_languages": ["english", "portuguese"],
  "portuguese_variant": "pt-BR",
  "text_codecs": ["subrip", "ass", "ssa", "webvtt", "mov_text", "srt"],
  "image_codecs": ["hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "pgssub"],
  "languages": {
    "english": ["eng", "en", "en-us", "en-gb", "english", "inglês", "ingles"],
    "portuguese": ["por", "pt", "pt-br", "pt-pt", "pob", "pb", "portuguese", "português", "portugues", "brazilian", "brazil"]
  },
  "providers": {
    "subliminal_providers": ["podnapisi", "bsplayer", "gestdown", "tvsubtitles"],
    "opensubtitles_api_key": "",
    "opensubtitles_username": "",
    "opensubtitles_password": "",
    "subdl_api_key": ""
  }
}
```

View current settings or change defaults anytime:

```bash
python AddSubToMovie.py config
python AddSubToMovie.py config --folder "E:\Videos" --languages en,pt --pt-variant pt-BR
```

---

## CSV Status Report (`movies_subtitle_status.csv`)

Running `scan` or `sync` generates `movies_subtitle_status.csv` inside your movies folder with the following columns:

| Column | Meaning |
| --- | --- |
| `Folder` | Relative folder path of the movie |
| `Movie Name` | Cleaned movie title |
| `Movie File` | Original video filename |
| `Movie Path` | Full path to original video |
| `Processed Path` | Path to `SRT-*` file if it exists |
| `Has English Subtitles` | `Yes`/`No` (probed from `SRT-*` if present, otherwise original file) |
| `Has Portuguese Subtitles` | `Yes`/`No` (probed from `SRT-*` if present, otherwise original file) |
| `Has Image Subtitles` | `Yes`/`No` (e.g. `hdmv_pgs_subtitle`, `dvd_subtitle`) |
| `English SRT Path` | Local English `.srt` file if found |
| `Portuguese SRT Path` | Local Portuguese `.srt` file if found |
| `Status` | `Complete`, `Ready to Embed`, `Missing PT`, `Missing EN`, or `Missing EN & PT` |

---

## Project Structure

```text
Movies/
├── AddSubToMovie.py      # Main CLI & interactive entry point
├── AddSubToMovie.bat     # Windows double-click & drag-and-drop launcher
├── requirements.txt      # Python dependencies
├── README.md             # Documentation
├── movie_subs/
│   ├── config.py         # JSON config & legacy config.txt migration
│   ├── media.py          # FFprobe/FFmpeg inspection, UTF-8 normalization, multi-track muxing, PGS extraction
│   ├── subtitles.py      # Local SRT discovery, EN/PT language detection, automatic downloading
│   ├── scanner.py        # Folder scanning, clean title extraction, CSV report
│   ├── workflow.py       # Full sync pipeline, single-movie processing, episode folder splitter
│   └── cli.py            # argparse subcommands, drag-and-drop handling, interactive menu
└── tests/
    └── test_movie_subs.py
```

## Running Tests

```bash
python -m unittest discover -s tests -v
```
