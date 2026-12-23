"""Local subtitle discovery, language classification (EN/PT), and automatic downloading."""

from __future__ import annotations

import base64
import io
import logging
import re
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

from .config import (
    DEFAULT_CONFIG,
    get_cache_dir,
    get_provider_credentials,
)
from .media import SUPPORTED_SUBTITLE_EXTENSIONS, decode_subtitle_bytes

logger = logging.getLogger(__name__)

_SUBLIMINAL_CACHE_CONFIGURED = False

# High-frequency stopwords for distinguishing Portuguese vs English SRT dialogue
_ENGLISH_STOPWORDS = {
    "the", "and", "you", "that", "was", "for", "are", "with", "his", "they",
    "this", "have", "from", "not", "but", "what", "were", "when", "your", "can",
    "there", "which", "their", "will", "would", "about", "just", "know", "here",
    "she", "him", "her", "out", "who", "all", "don", "didn", "can't", "don't",
    "it's", "i'm", "you're", "we're", "that's", "they're", "yeah", "okay", "right",
}

_PORTUGUESE_STOPWORDS = {
    "que", "não", "nao", "para", "com", "uma", "você", "voce", "está", "esta",
    "isso", "como", "mais", "por", "mas", "muito", "aqui", "meu", "minha", "ele",
    "ela", "eles", "elas", "são", "sao", "tudo", "agora", "também", "tambem",
    "então", "entao", "onde", "quem", "quando", "porque", "fazer", "pode", "vai",
    "vou", "estou", "tem", "foi", "era", "sim", "bem", "seu", "sua", "dos", "das",
    "nos", "pelos", "pelas", "esse", "essa", "este", "acho", "quero", "obrigado",
}

_FILENAME_PT_PATTERNS = [
    r"(?:^|[\.\-_\s\[\(])(pt[\-_]?br|pt[\-_]?pt|por|pob|portuguese|portugu[eê]s|brazilian|pt)(?:$|[\.\-_\s\]\)])",
]

_FILENAME_EN_PATTERNS = [
    r"(?:^|[\.\-_\s\[\(])(en[\-_]?us|en[\-_]?gb|eng|english|ingl[eê]s|en)(?:$|[\.\-_\s\]\)])",
]


def detect_language_from_filename(filename: str) -> str | None:
    """Detect whether a subtitle filename explicitly specifies English or Portuguese."""
    stem = Path(filename).stem.lower()
    # Check Portuguese first so strings like "english-portuguese" or "pt-br" match reliably
    for pattern in _FILENAME_PT_PATTERNS:
        if re.search(pattern, stem, flags=re.IGNORECASE):
            return "portuguese"
    for pattern in _FILENAME_EN_PATTERNS:
        if re.search(pattern, stem, flags=re.IGNORECASE):
            return "english"
    return None


def detect_language_from_content(srt_path: str | Path) -> str | None:
    """Classify an SRT/VTT/ASS subtitle file as 'english' or 'portuguese' from its dialogue text."""
    try:
        raw = Path(srt_path).read_bytes()[:65536]
    except OSError:
        return None

    text = decode_subtitle_bytes(raw)
    # Strip timestamps, sequence numbers, HTML/ASS tags
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.isdigit() or "-->" in stripped:
            continue
        cleaned = re.sub(r"<[^>]+>|\{[^}]+\}", " ", stripped)
        lines.append(cleaned)
        if len(lines) >= 250:
            break

    sample = " ".join(lines).lower()
    if len(sample) < 20:
        return None

    words = re.findall(r"[a-zà-ÿ']+", sample)
    if not words:
        return None

    en_score = sum(1 for w in words if w in _ENGLISH_STOPWORDS)
    pt_score = sum(1 for w in words if w in _PORTUGUESE_STOPWORDS)
    # Portuguese-distinctive diacritics (ã, õ, ç, ê, ô, á, é, í, ó, ú) are strong signals
    pt_diacritics = sum(sample.count(ch) for ch in ("ã", "õ", "ç", "ê", "ô"))
    pt_score += pt_diacritics * 2

    if pt_score == 0 and en_score == 0:
        return None
    if pt_score > en_score * 1.15:
        return "portuguese"
    if en_score > pt_score * 1.15:
        return "english"
    return None


def detect_srt_language(srt_path: str | Path) -> str | None:
    """Detect subtitle language using filename hints first, then dialogue content."""
    p = Path(srt_path)
    by_name = detect_language_from_filename(p.name)
    if by_name:
        return by_name
    return detect_language_from_content(p)


def find_local_subtitles(movie_path: str | Path) -> dict[str, Path | None]:
    """Find best local English and Portuguese subtitle files for a movie.

    Searches the movie's directory as well as immediate 'Subs' / 'Subtitles' subfolders.
    Prefers .srt files and files sharing the movie's filename stem.
    """
    movie = Path(movie_path)
    folder = movie.parent
    movie_stem = movie.stem.lower()
    if movie_stem.startswith("srt-"):
        movie_stem = movie_stem[4:]

    search_dirs = [folder]
    for sub_dir_name in ("Subs", "subs", "Subtitles", "subtitles"):
        candidate_dir = folder / sub_dir_name
        if candidate_dir.is_dir():
            search_dirs.append(candidate_dir)
            # Also check 1 level nested (common in RARBG: Subs/<MovieName>/*.srt)
            for child in candidate_dir.iterdir():
                if child.is_dir():
                    search_dirs.append(child)

    candidates: dict[str, list[tuple[int, Path]]] = {"english": [], "portuguese": []}

    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for item in sorted(directory.iterdir()):
            if not item.is_file() or item.suffix.lower() not in SUPPORTED_SUBTITLE_EXTENSIONS:
                continue
            lang = detect_srt_language(item)
            if lang not in candidates:
                continue

            # Rank candidate: prefer same directory, matching stem, .srt extension, pt-BR over generic pt, non-SDH
            score = 0
            name_low = item.name.lower()
            if item.parent == folder:
                score += 40
            if movie_stem and movie_stem in name_low:
                score += 30
            if item.suffix.lower() == ".srt":
                score += 20
            if lang == "portuguese" and ("pt-br" in name_low or "pt_br" in name_low or "pob" in name_low or "brazil" in name_low):
                score += 10
            if "forced" in name_low:
                score -= 25
            candidates[lang].append((score, item))

    result: dict[str, Path | None] = {"english": None, "portuguese": None}
    for lang, items in candidates.items():
        if items:
            items.sort(key=lambda pair: (-pair[0], pair[1].name.lower()))
            result[lang] = items[0][1]

    return result


def _ensure_subliminal_cache() -> None:
    """Configure subliminal's dogpile cache once per process."""
    global _SUBLIMINAL_CACHE_CONFIGURED
    if _SUBLIMINAL_CACHE_CONFIGURED:
        return
    try:
        from subliminal import region

        cache_file = get_cache_dir() / "subliminal_cache.dbm"
        region.configure("dogpile.cache.dbm", arguments={"filename": str(cache_file)})
        _SUBLIMINAL_CACHE_CONFIGURED = True
    except Exception as exc:
        logger.debug("Subliminal cache setup skipped: %s", exc)


def _save_subtitle_bytes_utf8(content: bytes, dest_path: Path) -> Path:
    """Decode downloaded subtitle bytes and write clean UTF-8 .srt to disk."""
    text = decode_subtitle_bytes(content).replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    dest_path.write_text(text, encoding="utf-8", newline="\n")
    return dest_path


def _target_srt_path(movie_path: Path, lang_key: str, pt_variant: str = "pt-BR") -> Path:
    """Return the canonical filename for a downloaded subtitle next to the movie."""
    suffix = "en" if lang_key == "english" else (pt_variant if lang_key == "portuguese" else lang_key[:2])
    return movie_path.with_name(f"{movie_path.stem}.{suffix}.srt")


def _download_via_subliminal(
    movie_path: Path,
    missing_languages: list[str],
    config: dict[str, Any],
) -> dict[str, Path]:
    """Download missing subtitles using subliminal across configured providers."""
    try:
        from babelfish import Language
        from subliminal import download_best_subtitles, scan_video
    except ImportError:
        print("WARNING: 'subliminal' is not installed. Run: pip install -r requirements.txt")
        return {}

    _ensure_subliminal_cache()

    providers_cfg = config.get("providers", DEFAULT_CONFIG["providers"])
    provider_names: list[str] = list(providers_cfg.get("subliminal_providers", ["podnapisi", "bsplayer", "gestdown", "tvsubtitles"]))
    provider_configs: dict[str, dict[str, Any]] = {}

    creds = get_provider_credentials(config)
    if creds["opensubtitles_api_key"] or (creds["opensubtitles_username"] and creds["opensubtitles_password"]):
        if "opensubtitlescom" not in provider_names:
            provider_names.insert(0, "opensubtitlescom")
        os_cfg: dict[str, Any] = {}
        if creds["opensubtitles_api_key"]:
            os_cfg["apikey"] = creds["opensubtitles_api_key"]
        if creds["opensubtitles_username"]:
            os_cfg["username"] = creds["opensubtitles_username"]
        if creds["opensubtitles_password"]:
            os_cfg["password"] = creds["opensubtitles_password"]
        provider_configs["opensubtitlescom"] = os_cfg

    try:
        video = scan_video(movie_path)
    except Exception as exc:
        print(f"  Could not parse video metadata for {movie_path.name}: {exc}")
        return {}

    pt_variant = str(config.get("portuguese_variant", "pt-BR"))
    downloaded: dict[str, Path] = {}

    # Query English and preferred Portuguese variant first
    primary_lang_map: dict[Any, tuple[str, str]] = {}
    if "english" in missing_languages:
        primary_lang_map[Language("eng")] = ("english", "en")
    if "portuguese" in missing_languages:
        if pt_variant.lower() in ("pt-br", "pob", "br"):
            primary_lang_map[Language("por", "BR")] = ("portuguese", "pt-BR")
        else:
            primary_lang_map[Language("por")] = ("portuguese", "pt")

    if primary_lang_map:
        try:
            subs_by_video = download_best_subtitles(
                {video},
                set(primary_lang_map.keys()),
                providers=provider_names,
                provider_configs=provider_configs,
            )
            for sub in subs_by_video.get(video, []):
                if not sub.content:
                    continue
                matched = primary_lang_map.get(sub.language)
                if not matched:
                    # Fallback match by alpha3
                    if getattr(sub.language, "alpha3", None) == "eng" and "english" in missing_languages:
                        matched = ("english", "en")
                    elif getattr(sub.language, "alpha3", None) == "por" and "portuguese" in missing_languages:
                        matched = ("portuguese", pt_variant)
                if matched:
                    lang_key, tag = matched
                    if lang_key not in downloaded:
                        out_path = _target_srt_path(movie_path, lang_key, tag)
                        _save_subtitle_bytes_utf8(sub.content, out_path)
                        downloaded[lang_key] = out_path
                        print(f"  Downloaded {lang_key} subtitle via {sub.provider_name} -> {out_path.name}")
        except Exception as exc:
            print(f"  Warning: subliminal search error for {movie_path.name}: {exc}")

    # If pt-BR was requested and not found, fall back to generic Portuguese ('por') across all providers (e.g. bsplayer)
    if "portuguese" in missing_languages and "portuguese" not in downloaded and pt_variant.lower() in ("pt-br", "pob", "br"):
        try:
            fallback_lang = Language("por")
            subs_by_video = download_best_subtitles(
                {video},
                {fallback_lang},
                providers=provider_names,
                provider_configs=provider_configs,
            )
            for sub in subs_by_video.get(video, []):
                if sub.content:
                    out_path = _target_srt_path(movie_path, "portuguese", "pt")
                    _save_subtitle_bytes_utf8(sub.content, out_path)
                    downloaded["portuguese"] = out_path
                    print(f"  Downloaded portuguese (fallback) subtitle via {sub.provider_name} -> {out_path.name}")
                    break
        except Exception as exc:
            print(f"  Warning: subliminal Portuguese fallback failed for {movie_path.name}: {exc}")

    return downloaded


def _extract_title_and_year(movie_path: Path) -> tuple[str, int | None]:
    """Extract movie title and optional release year from filename/folder."""
    try:
        from guessit import guessit

        info = guessit(movie_path.name)
        title = str(info.get("title") or "").strip()
        year = info.get("year")
        if title:
            return title, int(year) if isinstance(year, int) else None
    except Exception:
        pass

    # Fallback regex extraction from folder or filename
    raw = movie_path.parent.name if movie_path.parent.name else movie_path.stem
    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", raw)
    year_val = int(year_match.group(1)) if year_match else None
    clean = re.split(r"[\(\[]|\b(?:19\d{2}|20\d{2})\b", raw)[0]
    clean = re.sub(r"[\._]+", " ", clean).strip()
    return clean or movie_path.stem, year_val


def _download_via_subdl(
    movie_path: Path,
    missing_languages: list[str],
    config: dict[str, Any],
) -> dict[str, Path]:
    """Download missing subtitles from SubDL REST API when SUBDL_API_KEY is configured."""
    creds = get_provider_credentials(config)
    api_key = creds["subdl_api_key"]
    if not api_key:
        return {}

    title, year = _extract_title_and_year(movie_path)
    pt_variant = str(config.get("portuguese_variant", "pt-BR"))
    downloaded: dict[str, Path] = {}

    lang_codes_to_try: dict[str, list[str]] = {
        "english": ["EN"],
        "portuguese": ["BR_PT", "PT"] if pt_variant.lower() in ("pt-br", "pob", "br") else ["PT", "BR_PT"],
    }

    for lang_key in missing_languages:
        codes = lang_codes_to_try.get(lang_key, [])
        for code in codes:
            params: dict[str, Any] = {
                "api_key": api_key,
                "film_name": title,
                "languages": code,
                "subs_per_page": 10,
            }
            if year:
                params["year"] = year
            try:
                resp = requests.get("https://api.subdl.com/api/v1/subtitles", params=params, timeout=15)
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:
                print(f"  Warning: SubDL query failed ({code}): {exc}")
                continue

            subtitles = payload.get("subtitles") or []
            if not subtitles:
                continue

            # Prefer subtitle whose release_name overlaps with movie filename tokens
            movie_tokens = set(re.findall(r"[a-z0-9]+", movie_path.stem.lower()))
            best_item = max(
                subtitles,
                key=lambda s: len(movie_tokens & set(re.findall(r"[a-z0-9]+", str(s.get("release_name") or "").lower()))),
            )
            dl_url = best_item.get("url")
            if not dl_url:
                continue
            full_url = dl_url if dl_url.startswith("http") else f"https://dl.subdl.com{dl_url}"

            try:
                dl_resp = requests.get(full_url, timeout=20)
                dl_resp.raise_for_status()
                srt_bytes = _extract_srt_from_zip_or_raw(dl_resp.content)
                if srt_bytes:
                    tag = "pt-BR" if code == "BR_PT" else ("pt" if code == "PT" else "en")
                    out_path = _target_srt_path(movie_path, lang_key, tag)
                    _save_subtitle_bytes_utf8(srt_bytes, out_path)
                    downloaded[lang_key] = out_path
                    print(f"  Downloaded {lang_key} subtitle via SubDL ({code}) -> {out_path.name}")
                    break
            except Exception as exc:
                print(f"  Warning: SubDL download failed ({code}): {exc}")

    return downloaded


def _extract_srt_from_zip_or_raw(data: bytes) -> bytes | None:
    """Extract the first .srt file from a ZIP archive, or return raw bytes if already text."""
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                srt_members = [m for m in zf.namelist() if m.lower().endswith(".srt") and not m.startswith("__MACOSX")]
                if not srt_members:
                    srt_members = [m for m in zf.namelist() if m.lower().endswith(SUPPORTED_SUBTITLE_EXTENSIONS)]
                if srt_members:
                    return zf.read(srt_members[0])
        except zipfile.BadZipFile:
            return None
        return None
    return data if data.strip() else None


def _download_via_yts_subs(
    movie_path: Path,
    missing_languages: list[str],
    config: dict[str, Any],
) -> dict[str, Path]:
    """Download missing movie subtitles from yts-subs.com (no API key required).

    Supports English, Brazilian Portuguese (pt-BR), and European Portuguese (pt),
    ranking candidates by community rating and release-name overlap.
    """
    title, year = _extract_title_and_year(movie_path)
    if not title:
        return {}

    headers = {"User-Agent": "Mozilla/5.0 (compatible; AddSubToMovie/2.0)"}
    search_url = f"https://yts-subs.com/search/{urllib.parse.quote(title)}"
    try:
        resp = requests.get(search_url, headers=headers, timeout=12)
        resp.raise_for_status()
    except Exception as exc:
        logger.debug("yts-subs search failed for %s: %s", title, exc)
        return {}

    soup = BeautifulSoup(resp.text, "html.parser")
    cards = soup.select("li.media-movie-clickable")
    if not cards:
        return {}

    # Score candidate movies by exact title match and exact year match
    norm_target = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
    best_href: str | None = None
    best_score = -1

    for card in cards:
        link = card.find("a", href=True)
        heading = card.select_one("h3.media-heading")
        if not link or not heading:
            continue
        href = str(link["href"])
        if "/movie-imdb/" not in href:
            continue

        cand_title = heading.get_text(strip=True)
        norm_cand = re.sub(r"[^a-z0-9]+", " ", cand_title.lower()).strip()

        meta_text = " ".join(s.get_text(" ", strip=True) for s in card.select("span.movinfo-section"))
        yr_match = re.search(r"\b(19\d{2}|20\d{2})\b", meta_text)
        cand_year = int(yr_match.group(1)) if yr_match else None

        score = 0
        if norm_cand == norm_target:
            score += 100
        elif norm_target in norm_cand or norm_cand in norm_target:
            score += 40
        else:
            # Skip unrelated titles
            target_words = set(norm_target.split())
            cand_words = set(norm_cand.split())
            overlap = len(target_words & cand_words) / max(len(target_words), 1)
            if overlap < 0.7:
                continue
            score += int(overlap * 30)

        if year is not None and cand_year is not None:
            if cand_year == year:
                score += 80
            elif abs(cand_year - year) == 1:
                score += 20
            else:
                # Wrong release year (e.g. 1957 vs 1997 remake)
                score -= 100

        if score > best_score:
            best_score = score
            best_href = href

    if not best_href or best_score < 20:
        return {}

    movie_page_url = best_href if best_href.startswith("http") else f"https://yts-subs.com{best_href}"
    try:
        page_resp = requests.get(movie_page_url, headers=headers, timeout=12)
        page_resp.raise_for_status()
    except Exception as exc:
        logger.debug("yts-subs movie page failed for %s: %s", movie_page_url, exc)
        return {}

    page_soup = BeautifulSoup(page_resp.text, "html.parser")
    rows = page_soup.select("table.other-subs tbody tr")
    if not rows:
        return {}

    pt_variant = str(config.get("portuguese_variant", "pt-BR")).lower()
    movie_tokens = set(re.findall(r"[a-z0-9]+", movie_path.stem.lower()))

    # Group subtitle rows by normalized yts-subs language label
    by_label: dict[str, list[tuple[int, str]]] = {}
    for row in rows:
        lang_el = row.select_one("span.sub-lang")
        if not lang_el:
            continue
        label = lang_el.get_text(strip=True).lower()
        sub_link = None
        for a_tag in row.find_all("a", href=True):
            if "/subtitles/" in str(a_tag["href"]):
                sub_link = str(a_tag["href"])
                break
        if not sub_link:
            continue

        rating_el = row.select_one("td.rating-cell")
        try:
            rating = int(re.sub(r"[^0-9\-]", "", rating_el.get_text(strip=True)) or "0") if rating_el else 0
        except ValueError:
            rating = 0

        row_text = row.get_text(" ", strip=True).lower()
        row_tokens = set(re.findall(r"[a-z0-9]+", row_text))
        overlap_score = len(movie_tokens & row_tokens) * 3
        hi_penalty = -5 if row.select_one("span.hi-subtitle") else 0
        total_score = rating * 10 + overlap_score + hi_penalty

        by_label.setdefault(label, []).append((total_score, sub_link))

    desired_labels: dict[str, list[tuple[str, str]]] = {
        "english": [("english", "en")],
        "portuguese": (
            [("brazilian portuguese", "pt-BR"), ("portuguese", "pt")]
            if pt_variant in ("pt-br", "pob", "br")
            else [("portuguese", "pt"), ("brazilian portuguese", "pt-BR")]
        ),
    }

    downloaded: dict[str, Path] = {}
    for lang_key in missing_languages:
        for label, file_tag in desired_labels.get(lang_key, []):
            candidates = by_label.get(label)
            if not candidates:
                continue
            candidates.sort(key=lambda item: -item[0])

            for _score, sub_href in candidates[:3]:
                sub_page_url = sub_href if sub_href.startswith("http") else f"https://yts-subs.com{sub_href}"
                try:
                    sub_page = requests.get(sub_page_url, headers=headers, timeout=12)
                    sub_page.raise_for_status()
                    sub_soup = BeautifulSoup(sub_page.text, "html.parser")
                    dl_btn = sub_soup.select_one("#btn-download-subtitle") or sub_soup.select_one("a.download-subtitle")
                    if not dl_btn:
                        continue
                    zip_url = dl_btn.get("href")
                    if not zip_url and dl_btn.get("data-link"):
                        zip_url = base64.b64decode(str(dl_btn["data-link"])).decode("utf-8", errors="ignore")
                    if not zip_url or not str(zip_url).startswith("http"):
                        continue

                    zip_resp = requests.get(str(zip_url), headers=headers, timeout=20)
                    zip_resp.raise_for_status()
                    srt_bytes = _extract_srt_from_zip_or_raw(zip_resp.content)
                    if srt_bytes:
                        out_path = _target_srt_path(movie_path, lang_key, file_tag)
                        _save_subtitle_bytes_utf8(srt_bytes, out_path)
                        downloaded[lang_key] = out_path
                        print(f"  Downloaded {lang_key} subtitle via yts-subs ({file_tag}) -> {out_path.name}")
                        break
                except Exception as exc:
                    logger.debug("yts-subs download attempt failed (%s): %s", sub_page_url, exc)

            if lang_key in downloaded:
                break

    return downloaded


def download_missing_subtitles(
    movie_path: str | Path,
    missing_languages: list[str],
    config: dict[str, Any],
    *,
    dry_run: bool = False,
) -> dict[str, Path]:
    """Attempt to download all missing target-language subtitles for a movie.

    Provider order:
      1. yts-subs.com (zero-config, supports EN + Brazilian Portuguese + Portuguese)
      2. subliminal (BSPlayer, Podnapisi, Gestdown, TVSubtitles, + OpenSubtitles.com if configured)
      3. SubDL REST API (if SUBDL_API_KEY is configured)
    """
    movie = Path(movie_path)
    requested = [lang for lang in missing_languages if lang in ("english", "portuguese")]
    if not requested:
        return {}

    if dry_run:
        print(f"  [DRY RUN] Would search/download {', '.join(requested)} subtitles for {movie.name}")
        return {}

    print(f"  Searching subtitles ({', '.join(requested)}) for {movie.name}...")
    found = _download_via_yts_subs(movie, requested, config)

    still_missing = [lang for lang in requested if lang not in found]
    if still_missing:
        subliminal_found = _download_via_subliminal(movie, still_missing, config)
        found.update(subliminal_found)

    still_missing = [lang for lang in requested if lang not in found]
    if still_missing:
        subdl_found = _download_via_subdl(movie, still_missing, config)
        found.update(subdl_found)

    final_missing = [lang for lang in requested if lang not in found]
    if final_missing:
        print(f"  Could not find subtitles for {movie.name}: {', '.join(final_missing)}")

    return found
