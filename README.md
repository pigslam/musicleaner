# musicleaner

A safe Python CLI for scanning an old iTunes or Music library and reporting likely duplicate songs.

The scanner is read-only. It does not delete, move, rename, retag, or modify music files. It writes a CSV report that marks duplicate groups and suggests a keeper based on highest bitrate, then largest file size.

## Install

```bash
python3 -m pip install -r requirements.txt
```

Or install the package locally:

```bash
python3 -m pip install .
```

## Usage

Run a read-only scan:

```bash
python3 musicleaner.py --library "/path/to/Music"
```

Choose a report path:

```bash
python3 musicleaner.py --library "/path/to/Music" --output duplicates.csv
```

The `--dry-run` flag is accepted for clarity and is the default behavior:

```bash
python3 musicleaner.py --library "/path/to/Music" --dry-run
```

If installed as a package:

```bash
musicleaner --library "/path/to/Music" --output duplicates.csv
```

## What It Scans

Supported file extensions:

- `.mp3`
- `.m4a`
- `.aac`
- `.flac`
- `.wav`
- `.alac`

Metadata is read with `mutagen` where available:

- artist
- album
- title
- track number
- disc number
- duration
- bitrate
- file size
- path
- SHA256 file hash

## Duplicate Tiers

The CSV report can include groups from these tiers:

1. `exact_hash`: exact duplicate files with the same SHA256 hash.
2. `artist_title_duration`: normalized artist and title with duration within 3 seconds.
3. `album_artist_title`: normalized album, artist, and title.

Confidence values are:

- `exact` for matching file hashes.
- `high` for artist/title/duration matches.
- `medium` for album/artist/title matches.

## Report Columns

Each duplicate file appears as one CSV row. Rows in the same group share a `group_id`.

Important columns:

- `tier`
- `confidence`
- `is_suggested_keeper`
- `artist`
- `album`
- `title`
- `duration_seconds`
- `bitrate`
- `file_size`
- `sha256`
- `path`
- `all_paths`

The suggested keeper is only marked in the report. No files are changed.
