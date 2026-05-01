#!/usr/bin/env python3
"""Read-only duplicate scanner for local music libraries."""

from __future__ import annotations

import argparse
import csv
import hashlib
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

AUDIO_EXTENSIONS = {
    ".aac",
    ".alac",
    ".flac",
    ".m4a",
    ".mp3",
    ".wav",
}

CSV_FIELDS = [
    "group_id",
    "tier",
    "confidence",
    "is_suggested_keeper",
    "artist",
    "album",
    "title",
    "track_number",
    "disc_number",
    "duration_seconds",
    "bitrate",
    "file_size",
    "sha256",
    "path",
    "all_paths",
]


@dataclass(frozen=True)
class Song:
    path: Path
    artist: str
    album: str
    title: str
    track_number: str
    disc_number: str
    duration: float | None
    bitrate: int | None
    file_size: int
    sha256: str


@dataclass(frozen=True)
class DuplicateGroup:
    tier: str
    confidence: str
    songs: tuple[Song, ...]


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Safely scan a music library for likely duplicate songs.",
    )
    parser.add_argument(
        "--library",
        required=True,
        type=Path,
        help="Path to the music library folder to scan recursively.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("duplicate_report.csv"),
        help="CSV report path. Defaults to duplicate_report.csv.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Read-only scan mode. This is the default and only behavior.",
    )
    return parser.parse_args(argv)


def iter_audio_files(library: Path) -> Iterable[Path]:
    for path in library.rglob("*"):
        if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS:
            yield path


def first_tag(tags: object, names: Iterable[str]) -> str:
    if not tags:
        return ""

    for name in names:
        value = None
        try:
            value = tags.get(name)  # type: ignore[attr-defined]
        except AttributeError:
            value = None

        if value is None:
            continue
        if isinstance(value, list) and value:
            value = value[0]
        if hasattr(value, "text"):
            text = getattr(value, "text")
            if isinstance(text, list) and text:
                value = text[0]
        if value:
            return str(value)
    return ""


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_mutagen_file() -> Callable[[Path], object]:
    try:
        from mutagen import File as MutagenFile
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "mutagen is required to scan music files. Install it with: "
            "python3 -m pip install -r requirements.txt"
        ) from exc

    return MutagenFile


def read_song(path: Path, mutagen_file: Callable[[Path], object]) -> Song:
    audio = mutagen_file(path)
    info = getattr(audio, "info", None)
    tags = getattr(audio, "tags", None)

    duration = getattr(info, "length", None)
    bitrate = getattr(info, "bitrate", None)

    return Song(
        path=path,
        artist=first_tag(tags, ("artist", "TPE1", "\xa9ART", "Author")),
        album=first_tag(tags, ("album", "TALB", "\xa9alb", "WM/AlbumTitle")),
        title=first_tag(tags, ("title", "TIT2", "\xa9nam")),
        track_number=first_tag(tags, ("tracknumber", "TRCK", "trkn")),
        disc_number=first_tag(tags, ("discnumber", "TPOS", "disk")),
        duration=float(duration) if duration is not None else None,
        bitrate=int(bitrate) if bitrate is not None else None,
        file_size=path.stat().st_size,
        sha256=file_sha256(path),
    )


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = value.lower()
    value = re.sub(r"\b(the|a|an)\b", " ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def suggested_keeper(songs: Iterable[Song]) -> Song:
    return max(
        songs,
        key=lambda song: (
            song.bitrate or 0,
            song.file_size,
            -(len(str(song.path))),
        ),
    )


def exact_duplicate_groups(songs: Iterable[Song]) -> list[DuplicateGroup]:
    by_hash: dict[str, list[Song]] = defaultdict(list)
    for song in songs:
        by_hash[song.sha256].append(song)

    return [
        DuplicateGroup("exact_hash", "exact", tuple(group))
        for group in by_hash.values()
        if len(group) > 1
    ]


def likely_duplicate_groups(songs: Iterable[Song]) -> list[DuplicateGroup]:
    by_identity: dict[tuple[str, str], list[Song]] = defaultdict(list)
    for song in songs:
        artist = normalize(song.artist)
        title = normalize(song.title)
        if artist and title and song.duration is not None:
            by_identity[(artist, title)].append(song)

    groups: list[DuplicateGroup] = []
    for candidates in by_identity.values():
        groups.extend(cluster_by_duration(candidates))
    return groups


def cluster_by_duration(candidates: list[Song]) -> list[DuplicateGroup]:
    groups: list[DuplicateGroup] = []
    sorted_candidates = sorted(candidates, key=lambda song: song.duration or 0)
    current: list[Song] = []

    for song in sorted_candidates:
        if not current:
            current.append(song)
            continue

        durations = [item.duration or 0 for item in current]
        min_duration = min(durations)
        max_duration = max(durations)
        song_duration = song.duration or 0

        if abs(song_duration - min_duration) <= 3 and abs(song_duration - max_duration) <= 3:
            current.append(song)
        else:
            if len(current) > 1:
                groups.append(DuplicateGroup("artist_title_duration", "high", tuple(current)))
            current = [song]

    if len(current) > 1:
        groups.append(DuplicateGroup("artist_title_duration", "high", tuple(current)))

    return groups


def album_duplicate_groups(songs: Iterable[Song]) -> list[DuplicateGroup]:
    by_album_track: dict[tuple[str, str, str], list[Song]] = defaultdict(list)
    for song in songs:
        album = normalize(song.album)
        artist = normalize(song.artist)
        title = normalize(song.title)
        if album and artist and title:
            by_album_track[(album, artist, title)].append(song)

    return [
        DuplicateGroup("album_artist_title", "medium", tuple(group))
        for group in by_album_track.values()
        if len(group) > 1
    ]


def unique_groups(groups: Iterable[DuplicateGroup]) -> list[DuplicateGroup]:
    seen: set[tuple[str, tuple[str, ...]]] = set()
    unique: list[DuplicateGroup] = []

    for group in groups:
        paths = tuple(sorted(str(song.path) for song in group.songs))
        key = (group.tier, paths)
        if key not in seen:
            unique.append(group)
            seen.add(key)
    return unique


def write_report(path: Path, groups: Iterable[DuplicateGroup]) -> int:
    count = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()

        for index, group in enumerate(groups, start=1):
            group_id = f"{group.tier}-{index:04d}"
            keeper = suggested_keeper(group.songs)
            all_paths = " | ".join(str(song.path) for song in group.songs)

            for song in sorted(group.songs, key=lambda item: str(item.path)):
                writer.writerow(
                    {
                        "group_id": group_id,
                        "tier": group.tier,
                        "confidence": group.confidence,
                        "is_suggested_keeper": "yes" if song == keeper else "no",
                        "artist": song.artist,
                        "album": song.album,
                        "title": song.title,
                        "track_number": song.track_number,
                        "disc_number": song.disc_number,
                        "duration_seconds": f"{song.duration:.2f}" if song.duration is not None else "",
                        "bitrate": song.bitrate or "",
                        "file_size": song.file_size,
                        "sha256": song.sha256,
                        "path": song.path,
                        "all_paths": all_paths,
                    }
                )
            count += 1
    return count


def scan(library: Path) -> tuple[list[Song], list[Path]]:
    songs: list[Song] = []
    failed: list[Path] = []
    audio_files = list(iter_audio_files(library))
    if not audio_files:
        return songs, failed

    mutagen_file = load_mutagen_file()

    for path in audio_files:
        try:
            songs.append(read_song(path, mutagen_file))
        except Exception as exc:  # noqa: BLE001 - report and continue scanning other files.
            print(f"Warning: could not read {path}: {exc}", file=sys.stderr)
            failed.append(path)

    return songs, failed


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    library = args.library.expanduser().resolve()
    output = args.output.expanduser().resolve()

    if not library.exists() or not library.is_dir():
        print(f"Error: --library must be an existing directory: {library}", file=sys.stderr)
        return 2

    print(f"Scanning {library}")
    print("Mode: dry-run/read-only. No music files will be modified.")

    try:
        songs, failed = scan(library)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    groups = unique_groups(
        [
            *exact_duplicate_groups(songs),
            *likely_duplicate_groups(songs),
            *album_duplicate_groups(songs),
        ]
    )
    report_count = write_report(output, groups)

    print(f"Scanned audio files: {len(songs)}")
    print(f"Unreadable audio files skipped: {len(failed)}")
    print(f"Duplicate groups found: {report_count}")
    print(f"CSV report: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
