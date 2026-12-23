"""Configuration management with automatic migration from legacy config.txt."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "default_folder_path": "",
    "target_languages": ["english", "portuguese"],
    "portuguese_variant": "pt-BR",
    "text_codecs": ["subrip", "ass", "ssa", "webvtt", "mov_text", "srt"],
    "image_codecs": ["hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "pgssub"],
    "languages": {
        "english": ["eng", "en", "en-us", "en-gb", "english", "inglês", "ingles"],
        "portuguese": [
            "por",
            "pt",
            "pt-br",
            "pt-pt",
            "pob",
            "pb",
            "portuguese",
            "português",
            "portugues",
            "brazilian",
            "brazil",
        ],
    },
    "providers": {
        "subliminal_providers": ["podnapisi", "bsplayer", "gestdown", "tvsubtitles"],
        "opensubtitles_api_key": "",
        "opensubtitles_username": "",
        "opensubtitles_password": "",
        "subdl_api_key": "",
    },
}

LANGUAGE_METADATA: dict[str, dict[str, str]] = {
    "english": {"iso639_2": "eng", "iso639_1": "en", "title": "English"},
    "portuguese": {"iso639_2": "por", "iso639_1": "pt", "title": "Portuguese"},
}


def get_config_dir() -> Path:
    """Return the platform-appropriate configuration directory."""
    if sys.platform == "win32":
        appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(appdata) / "AddSubToMovies"
    xdg_config = os.getenv("XDG_CONFIG_HOME")
    if xdg_config:
        return Path(xdg_config) / "AddSubToMovies"
    return Path.home() / ".config" / "AddSubToMovies"


def get_config_file_path() -> Path:
    """Return the path to config.json."""
    return get_config_dir() / "config.json"


def get_legacy_config_file_path() -> Path:
    """Return the path to legacy config.txt."""
    return get_config_dir() / "config.txt"


def get_cache_dir() -> Path:
    """Return the cache directory for subtitle provider caches."""
    cache_dir = get_config_dir() / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def _deep_merge(defaults: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge overrides into a deep copy of defaults."""
    result = copy.deepcopy(defaults)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        elif value is not None:
            result[key] = value
    return result


def _parse_maybe_double_encoded_json(raw: str) -> Any:
    """Parse JSON that may have been accidentally double-encoded in legacy config.txt."""
    val: Any = raw.strip()
    for _ in range(2):
        if isinstance(val, str):
            try:
                val = json.loads(val)
            except json.JSONDecodeError:
                break
    return val


def _migrate_legacy_config() -> dict[str, Any] | None:
    """Read legacy key=value config.txt if present and convert to structured dict."""
    legacy_path = get_legacy_config_file_path()
    if not legacy_path.is_file():
        return None

    migrated: dict[str, Any] = {}
    try:
        with legacy_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or "=" not in line:
                    continue
                key, raw_val = line.split("=", 1)
                key = key.strip()
                raw_val = raw_val.strip()
                if key == "default_folder_path":
                    migrated["default_folder_path"] = os.path.normpath(raw_val) if raw_val else ""
                elif key == "text_codecs":
                    parsed = _parse_maybe_double_encoded_json(raw_val)
                    if isinstance(parsed, list):
                        migrated["text_codecs"] = [str(c).lower() for c in parsed]
                elif key == "languages":
                    parsed = _parse_maybe_double_encoded_json(raw_val)
                    if isinstance(parsed, dict):
                        merged_langs = copy.deepcopy(DEFAULT_CONFIG["languages"])
                        for lang_key, tags in parsed.items():
                            if isinstance(tags, list):
                                existing = {t.lower() for t in merged_langs.get(lang_key, [])}
                                for tag in tags:
                                    existing.add(str(tag).lower())
                                merged_langs[lang_key] = sorted(existing)
                        migrated["languages"] = merged_langs
    except OSError:
        return None

    return migrated if migrated else None


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load configuration from config.json, migrating from config.txt if needed."""
    path = config_path or get_config_file_path()
    if path.is_file():
        try:
            with path.open("r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                return _deep_merge(DEFAULT_CONFIG, raw)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Warning: Could not parse config at {path} ({exc}). Using defaults.")
            return copy.deepcopy(DEFAULT_CONFIG)

    # Attempt one-time migration from legacy config.txt when using default path
    if config_path is None:
        migrated = _migrate_legacy_config()
        if migrated:
            merged = _deep_merge(DEFAULT_CONFIG, migrated)
            save_config(merged, path)
            print(f"Migrated legacy config.txt -> {path}")
            return merged

    config = copy.deepcopy(DEFAULT_CONFIG)
    save_config(config, path)
    return config


def save_config(config: dict[str, Any], config_path: Path | None = None) -> Path:
    """Persist configuration to config.json."""
    path = config_path or get_config_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(config, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    return path


def get_default_folder(config: dict[str, Any] | None = None) -> str:
    """Return the configured default movies folder path (or empty string)."""
    cfg = config if config is not None else load_config()
    return str(cfg.get("default_folder_path") or "").strip()


def set_default_folder(folder_path: str, config: dict[str, Any] | None = None, config_path: Path | None = None) -> dict[str, Any]:
    """Update and save the default movies folder path."""
    cfg = config if config is not None else load_config(config_path)
    normalized = os.path.normpath(folder_path.strip().strip('"').strip("'"))
    cfg["default_folder_path"] = normalized
    save_config(cfg, config_path)
    return cfg


def get_provider_credentials(config: dict[str, Any]) -> dict[str, str]:
    """Return provider API keys/credentials, preferring environment variables when set."""
    providers = config.get("providers", {})
    return {
        "opensubtitles_api_key": os.getenv("OPENSUBTITLES_API_KEY") or str(providers.get("opensubtitles_api_key") or "").strip(),
        "opensubtitles_username": os.getenv("OPENSUBTITLES_USERNAME") or str(providers.get("opensubtitles_username") or "").strip(),
        "opensubtitles_password": os.getenv("OPENSUBTITLES_PASSWORD") or str(providers.get("opensubtitles_password") or "").strip(),
        "subdl_api_key": os.getenv("SUBDL_API_KEY") or str(providers.get("subdl_api_key") or "").strip(),
    }


def match_language_tag(tag: str | None, config: dict[str, Any]) -> str | None:
    """Normalize a stream language/title tag to a canonical key ('english', 'portuguese', or None)."""
    if not tag:
        return None
    cleaned = tag.strip().lower()
    if not cleaned:
        return None

    languages_map: dict[str, list[str]] = config.get("languages", DEFAULT_CONFIG["languages"])
    for lang_key, aliases in languages_map.items():
        normalized_aliases = {a.lower() for a in aliases}
        if cleaned in normalized_aliases:
            return lang_key
    # Check partial matches on descriptive track titles (e.g. "Brazilian Portuguese", "English (SDH)")
    for lang_key, aliases in languages_map.items():
        for alias in aliases:
            alias_low = alias.lower()
            if len(alias_low) >= 4 and alias_low in cleaned:
                return lang_key
    return None
