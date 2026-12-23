"""FFmpeg and FFprobe wrappers for inspecting, normalizing, muxing, and extracting subtitles."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from charset_normalizer import from_bytes

from .config import DEFAULT_CONFIG, LANGUAGE_METADATA, match_language_tag

SUPPORTED_VIDEO_EXTENSIONS = (".mp4", ".mkv")
SUPPORTED_SUBTITLE_EXTENSIONS = (".srt", ".ass", ".ssa", ".vtt")


@dataclass
class SubtitleStream:
    """Represents a single subtitle stream inside a video container."""

    index: int
    codec_name: str
    language_raw: str
    title_raw: str
    canonical_language: str | None
    is_text: bool
    is_image: bool


@dataclass
class VideoSubtitleInfo:
    """Summary of all subtitle tracks in a video file."""

    video_path: str
    streams: list[SubtitleStream] = field(default_factory=list)
    has_english_text: bool = False
    has_portuguese_text: bool = False
    has_image_subtitles: bool = False

    def has_language(self, lang_key: str) -> bool:
        return any(s.is_text and s.canonical_language == lang_key for s in self.streams)

    def text_streams(self) -> list[SubtitleStream]:
        return [s for s in self.streams if s.is_text]

    def pgs_streams(self, languages: set[str] | None = None) -> list[SubtitleStream]:
        result = [s for s in self.streams if s.codec_name == "hdmv_pgs_subtitle"]
        if languages:
            result = [s for s in result if s.canonical_language in languages]
        return result


def check_ffmpeg_installed() -> bool:
    """Return True if both ffmpeg and ffprobe are available on PATH."""
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=True)
        subprocess.run(["ffprobe", "-version"], capture_output=True, text=True, check=True)
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


def ensure_ffmpeg_installed() -> None:
    """Exit with an informative message if ffmpeg or ffprobe is missing."""
    if not check_ffmpeg_installed():
        print("ERROR: ffmpeg or ffprobe was not found in PATH.")
        print("Install FFmpeg and add its 'bin' folder to your system PATH:")
        print("  https://ffmpeg.org/download.html")
        sys.exit(1)


def get_processed_output_path(movie_path: str | Path) -> Path:
    """Return the standard 'SRT-<name><ext>' output path next to the source movie."""
    p = Path(movie_path)
    if p.name.startswith("SRT-"):
        return p
    return p.with_name(f"SRT-{p.name}")


def probe_streams(video_path: str | Path) -> list[dict[str, Any]]:
    """Run ffprobe and return the list of stream dictionaries for a video file."""
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_entries",
        "stream=index,codec_type,codec_name,channels:stream_tags=language,title,handler_name:stream_disposition=attached_pic,default,forced",
        str(video_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
        data = json.loads(result.stdout or "{}")
        return data.get("streams", [])
    except (subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError):
        return []


def inspect_video_subtitles(video_path: str | Path, config: dict[str, Any]) -> VideoSubtitleInfo:
    """Inspect a video file with ffprobe and classify its subtitle streams."""
    text_codecs = {c.lower() for c in config.get("text_codecs", DEFAULT_CONFIG["text_codecs"])}
    image_codecs = {c.lower() for c in config.get("image_codecs", DEFAULT_CONFIG["image_codecs"])}

    info = VideoSubtitleInfo(video_path=str(video_path))
    streams = probe_streams(video_path)

    for stream in streams:
        if stream.get("codec_type") != "subtitle":
            continue
        codec = str(stream.get("codec_name") or "").lower()
        tags = stream.get("tags") or {}
        lang_raw = str(tags.get("language") or tags.get("LANGUAGE") or "").strip()
        title_raw = str(
            tags.get("title")
            or tags.get("TITLE")
            or tags.get("handler_name")
            or tags.get("HANDLER_NAME")
            or ""
        ).strip()

        canonical = match_language_tag(lang_raw, config) or match_language_tag(title_raw, config)
        is_text = codec in text_codecs
        is_image = codec in image_codecs or (not is_text and ("pgs" in codec or "dvd" in codec or "dvb" in codec))

        sub = SubtitleStream(
            index=int(stream["index"]),
            codec_name=codec,
            language_raw=lang_raw,
            title_raw=title_raw,
            canonical_language=canonical,
            is_text=is_text,
            is_image=is_image,
        )
        info.streams.append(sub)
        if is_image:
            info.has_image_subtitles = True
        if is_text and canonical == "english":
            info.has_english_text = True
        if is_text and canonical == "portuguese":
            info.has_portuguese_text = True

    return info


def decode_subtitle_bytes(raw_bytes: bytes) -> str:
    """Decode subtitle bytes reliably into a Unicode string without corrupting accents."""
    if not raw_bytes:
        return ""

    # 1. Handle explicit BOMs first
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        return raw_bytes.decode("utf-8-sig", errors="replace")
    if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw_bytes.decode("utf-16", errors="replace")

    # 2. Strict UTF-8 check
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        pass

    # 3. Statistical detection via charset-normalizer, preferring cp1252 for Western/Portuguese 8-bit subs
    matches = from_bytes(raw_bytes)
    best = matches.best()
    if best is not None:
        enc = best.encoding.lower()
        # Single-byte Eastern/Central European guesses on short Portuguese/English SRTs often corrupt ã/ê/ç
        western_8bit_confusables = {
            "cp1250", "cp1254", "cp1257", "iso8859_2", "iso8859_3", "iso8859_4",
            "iso8859_9", "iso8859_10", "iso8859_13", "iso8859_14", "iso8859_15",
            "iso8859_16", "latin_1", "iso8859_1", "cp1252", "mac_latin2", "mac_roman",
        }
        if enc in western_8bit_confusables:
            try:
                cp1252_text = raw_bytes.decode("cp1252")
                # Prefer cp1252 when it contains standard Portuguese/Western Latin accents
                if any(ch in cp1252_text for ch in "ãõçêôáéíóúâàÃÕÇÊÔÁÉÍÓÚÂÀ"):
                    return cp1252_text
            except UnicodeDecodeError:
                pass
        return str(best)

    # 4. Safe fallback for Western European / Portuguese subtitles
    for encoding in ("cp1252", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def normalize_subtitle_to_utf8(src_path: str | Path, dst_path: str | Path) -> Path:
    """Read a subtitle file in any encoding and write a clean UTF-8 copy."""
    raw = Path(src_path).read_bytes()
    text = decode_subtitle_bytes(raw).replace("\x00", "")
    # Normalize line endings to \n for clean ffmpeg ingestion
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out = Path(dst_path)
    out.write_text(text, encoding="utf-8", newline="\n")
    return out


def embed_subtitles(
    source_video_path: str | Path,
    external_subtitles: dict[str, str | Path],
    config: dict[str, Any],
    *,
    output_path: str | Path | None = None,
    keep_existing_text: bool = True,
    dry_run: bool = False,
) -> Path | None:
    """Embed one or more external text subtitles into a TV-compatible SRT-* video.

    - Preserves all non-cover-art video streams (`-c:v copy`) and audio streams (`-c:a copy`).
    - Removes image-based subtitles (e.g. PGS/VobSub).
    - Preserves existing text subtitle streams from `source_video_path` whose language is not
      being replaced by `external_subtitles`.
    - Normalizes external subtitle files to UTF-8 before muxing so Portuguese accents render properly.
    - Writes atomically via a temporary file so interrupted runs never corrupt existing outputs.
    """
    src = Path(source_video_path)
    if not src.is_file():
        print(f"ERROR: Source video not found: {src}")
        return None

    ext = src.suffix.lower()
    if ext not in SUPPORTED_VIDEO_EXTENSIONS:
        print(f"WARNING: Unsupported video format '{ext}' for {src.name}. Supported: .mp4, .mkv")
        return None

    out = Path(output_path) if output_path else get_processed_output_path(src)
    clean_title_stem = out.stem

    # Probe source streams so we map video, audio, and eligible text subtitles accurately
    all_streams = probe_streams(src)
    video_indices = [
        int(s["index"])
        for s in all_streams
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")
    ]
    audio_indices = [int(s["index"]) for s in all_streams if s.get("codec_type") == "audio"]

    sub_info = inspect_video_subtitles(src, config)

    # Filter valid external subtitles in deterministic language order (portuguese, english, then any others)
    preferred_order = ["english", "portuguese"]
    ordered_external: list[tuple[str, Path]] = []
    for lang_key in preferred_order:
        if lang_key in external_subtitles and external_subtitles[lang_key]:
            sub_p = Path(external_subtitles[lang_key])
            if sub_p.is_file():
                ordered_external.append((lang_key, sub_p))
    for lang_key, sub_path in external_subtitles.items():
        if lang_key not in preferred_order and sub_path:
            sub_p = Path(sub_path)
            if sub_p.is_file():
                ordered_external.append((lang_key, sub_p))

    replacing_langs = {lang for lang, _ in ordered_external}

    kept_internal_subs: list[SubtitleStream] = []
    if keep_existing_text:
        seen_langs: set[str] = set()
        for stream in sub_info.text_streams():
            if stream.canonical_language and stream.canonical_language in replacing_langs:
                continue
            # Avoid duplicating multiple identical canonical language streams unless distinct
            if stream.canonical_language and stream.canonical_language in seen_langs:
                continue
            if stream.canonical_language:
                seen_langs.add(stream.canonical_language)
            kept_internal_subs.append(stream)

    if not kept_internal_subs and not ordered_external:
        print(f"Skipping {src.name}: no text subtitles available to embed.")
        return None

    sub_codec = "mov_text" if ext == ".mp4" else "srt"

    if dry_run:
        kept_desc = [f"{s.canonical_language or s.language_raw or 'und'}(internal)" for s in kept_internal_subs]
        ext_desc = [f"{lang}({p.name})" for lang, p in ordered_external]
        print(f"[DRY RUN] Would mux {src.name} -> {out.name} | tracks: {', '.join(kept_desc + ext_desc)}")
        return out

    tmp_dir = Path(tempfile.mkdtemp(prefix="addsub_"))
    tmp_output = out.with_name(f".{out.stem}.tmp{ext}")

    try:
        ffmpeg_cmd: list[str] = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-stats", "-i", str(src)]

        # Normalize external subtitle files to clean UTF-8 temp files
        for idx, (lang_key, sub_path) in enumerate(ordered_external, start=1):
            sub_ext = sub_path.suffix.lower() if sub_path.suffix.lower() in SUPPORTED_SUBTITLE_EXTENSIONS else ".srt"
            norm_path = tmp_dir / f"sub_{idx}_{lang_key}{sub_ext}"
            normalize_subtitle_to_utf8(sub_path, norm_path)
            ffmpeg_cmd.extend(["-sub_charenc", "UTF-8", "-i", str(norm_path)])

        # Map video streams
        if video_indices:
            for v_idx in video_indices:
                ffmpeg_cmd.extend(["-map", f"0:{v_idx}"])
        else:
            ffmpeg_cmd.extend(["-map", "0:v"])

        # Map audio streams (optional so silent clips still succeed)
        if audio_indices:
            for a_idx in audio_indices:
                ffmpeg_cmd.extend(["-map", f"0:{a_idx}"])
        else:
            ffmpeg_cmd.extend(["-map", "0:a?"])

        # Map kept internal text subtitles + external subtitles, assigning clean sequential metadata
        out_sub_idx = 0
        metadata_args: list[str] = []

        for stream in kept_internal_subs:
            ffmpeg_cmd.extend(["-map", f"0:{stream.index}"])
            meta = LANGUAGE_METADATA.get(stream.canonical_language or "")
            if meta:
                metadata_args.extend([
                    f"-metadata:s:s:{out_sub_idx}", f"language={meta['iso639_2']}",
                    f"-metadata:s:s:{out_sub_idx}", f"title={meta['title']}",
                    f"-metadata:s:s:{out_sub_idx}", f"handler_name={meta['title']}",
                ])
            elif stream.language_raw:
                metadata_args.extend([f"-metadata:s:s:{out_sub_idx}", f"language={stream.language_raw}"])
            out_sub_idx += 1

        for input_idx, (lang_key, _sub_path) in enumerate(ordered_external, start=1):
            ffmpeg_cmd.extend(["-map", f"{input_idx}:0"])
            meta = LANGUAGE_METADATA.get(lang_key)
            if meta:
                metadata_args.extend([
                    f"-metadata:s:s:{out_sub_idx}", f"language={meta['iso639_2']}",
                    f"-metadata:s:s:{out_sub_idx}", f"title={meta['title']}",
                    f"-metadata:s:s:{out_sub_idx}", f"handler_name={meta['title']}",
                ])
            else:
                metadata_args.extend([
                    f"-metadata:s:s:{out_sub_idx}", f"language={lang_key[:3]}",
                    f"-metadata:s:s:{out_sub_idx}", f"title={lang_key.title()}",
                    f"-metadata:s:s:{out_sub_idx}", f"handler_name={lang_key.title()}",
                ])
            out_sub_idx += 1

        ffmpeg_cmd.extend([
            "-c:v", "copy",
            "-c:a", "copy",
            "-c:s", sub_codec,
            "-metadata", f"title={clean_title_stem}",
            *metadata_args,
            "-y",
            str(tmp_output),
        ])

        print(f"Muxing -> {out.name} ({out_sub_idx} text subtitle track(s))...")
        subprocess.run(ffmpeg_cmd, check=True)
        os.replace(tmp_output, out)
        print(f"Done: {out}")
        return out
    except subprocess.CalledProcessError as exc:
        print(f"ERROR: FFmpeg failed with exit code {exc.returncode} for {src.name}")
        return None
    finally:
        if tmp_output.exists():
            try:
                tmp_output.unlink()
            except OSError:
                pass
        for item in tmp_dir.glob("*"):
            try:
                item.unlink()
            except OSError:
                pass
        try:
            tmp_dir.rmdir()
        except OSError:
            pass


def extract_pgs_subtitles(
    target_path: str | Path,
    config: dict[str, Any],
    *,
    languages: set[str] | None = None,
) -> list[Path]:
    """Extract PGS (hdmv_pgs_subtitle) tracks from a video file or folder into .sup files."""
    target = Path(target_path)
    if target.is_file():
        video_files = [target]
    elif target.is_dir():
        video_files = [
            Path(root) / f
            for root, dirs, files in os.walk(target)
            for f in sorted(files)
            if f.lower().endswith(SUPPORTED_VIDEO_EXTENSIONS) and not f.startswith("SRT-")
        ]
    else:
        print(f"ERROR: Path not found: {target}")
        return []

    target_langs = languages if languages is not None else set(config.get("target_languages", ["english", "portuguese"]))
    extracted: list[Path] = []

    for video in video_files:
        info = inspect_video_subtitles(video, config)
        pgs_tracks = info.pgs_streams(target_langs) if target_langs else info.pgs_streams()
        if not pgs_tracks:
            print(f"No matching PGS subtitle streams found in {video.name}.")
            continue
        for track in pgs_tracks:
            lang_label = track.canonical_language or track.language_raw or "und"
            out_sup = video.with_name(f"{video.stem}_{lang_label}_pgs_{track.index}.sup")
            cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "warning",
                "-i",
                str(video),
                "-map",
                f"0:{track.index}",
                "-c:s",
                "copy",
                "-y",
                str(out_sup),
            ]
            try:
                subprocess.run(cmd, check=True)
                print(f"Extracted PGS subtitle -> {out_sup}")
                extracted.append(out_sup)
            except subprocess.CalledProcessError as exc:
                print(f"ERROR: Failed to extract stream {track.index} from {video.name} (code {exc.returncode})")

    return extracted
