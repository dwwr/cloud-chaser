#!/usr/bin/env python3
"""Pull audio from a music streaming link for tracks you own or have rights to download."""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError


BANNER = """
cloud-chaser pull — recover audio from a music streaming link

Only use this for tracks you uploaded or otherwise have the right to download.
Terms restrict downloading other people's content without permission.
""".strip()


class DownloadFailed(Exception):
    """Raised when yt-dlp cannot download or resolve a track."""


_SPOTIFY_URI = re.compile(
    r"spotify:(track|album|playlist|artist):([A-Za-z0-9]+)",
    re.IGNORECASE,
)
_SPOTIFY_PATH = re.compile(
    r"/(?:intl-[^/]+/)?(?:embed/)?(track|album|playlist|artist)/([A-Za-z0-9]+)",
    re.IGNORECASE,
)
_SPOTIFY_HOSTS = {"open.spotify.com", "play.spotify.com"}
_PAGE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html",
}


UPLOAD_AUDIO = (
    (".wav", "WAV"),
    (".mp3", "MP3"),
    (".m4a", "M4A"),
    (".flac", "FLAC"),
    (".ogg", "OGG"),
    (".opus", "Opus"),
    (".aac", "AAC"),
    (".mp4", "MP4"),
    (".webm", "WebM"),
)


def upload_type_error() -> str:
    labels = [label for _suffix, label in UPLOAD_AUDIO]
    listed = ", ".join(labels[:-1])
    return f"Use a {listed}, or {labels[-1]} file."


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cloud-chaser pull",
        description="Download your audio from a music streaming link (profile, playlist, or single URL).",
        epilog=(
            "Examples:\n"
            "  cloud-chaser pull \"music streaming link\"\n"
            "  cloud-chaser pull -o ./recovered \"music streaming link\"\n"
            "  cloud-chaser pull --cookies cookies.txt \"music streaming link\"\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "url",
        help="music streaming link for a profile, playlist, or single track",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default="./downloads",
        help="Directory to save files (default: ./downloads)",
    )
    parser.add_argument(
        "--format",
        choices=("best", "wav", "mp3", "m4a", "opus"),
        default="best",
        help="Preferred audio format (default: best available)",
    )
    parser.add_argument(
        "--cookies",
        metavar="FILE",
        help="Netscape cookies file for private / geo-restricted tracks (export from your browser)",
    )
    parser.add_argument(
        "--cookies-from-browser",
        metavar="BROWSER",
        help="Load cookies from a local browser (e.g. chrome, firefox, brave) for private tracks",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Only download the first N items from a profile or playlist",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List what would be downloaded without writing files",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Less verbose output",
    )
    return parser


def output_template(output_dir: Path) -> str:
    # Artist / title when available; fall back to id so names stay unique.
    return str(
        output_dir
        / "%(uploader|Unknown)s"
        / "%(title)s [%(id)s].%(ext)s"
    )


def build_ydl_opts(
    *,
    output_dir: Path,
    audio_format: str,
    cookies: str | None,
    cookies_from_browser: str | None,
    limit: int | None,
    dry_run: bool,
    quiet: bool,
) -> dict:
    opts: dict = {
        "outtmpl": output_template(output_dir),
        "noplaylist": False,
        "ignoreerrors": False,
        "retries": 3,
        "fragment_retries": 3,
        "quiet": quiet,
        "no_warnings": quiet,
        "writethumbnail": False,
        "writeinfojson": True,
        "overwrites": False,
        "continue_dl": True,
        # Prefer original / highest quality progressive streams when the host exposes them.
        "format": "bestaudio/best",
    }

    if dry_run:
        opts["simulate"] = True
        opts["skip_download"] = True

    if cookies and cookies_from_browser:
        raise ValueError("Use either --cookies or --cookies-from-browser, not both.")

    if cookies:
        cookie_path = Path(cookies)
        if not cookie_path.is_file():
            raise FileNotFoundError(f"Cookies file not found: {cookie_path}")
        opts["cookiefile"] = str(cookie_path)

    if cookies_from_browser:
        # yt-dlp expects a tuple like ("chrome",) or ("chrome", "Profile 1", None)
        opts["cookiesfrombrowser"] = (cookies_from_browser.strip().lower(),)

    if limit is not None:
        if limit < 1:
            raise ValueError("--limit must be at least 1")
        opts["playlistend"] = limit

    if audio_format != "best":
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": audio_format,
                "preferredquality": "0",
            }
        ]
        # Keep original if extract fails rather than aborting the whole run.
        opts["keepvideo"] = False

    return opts


def source_host(value: str) -> str:
    text = value.strip()
    if "://" not in text:
        text = "https://" + text
    host = (urlparse(text).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def spotify_uri(value: str) -> tuple[str, str] | None:
    match = _SPOTIFY_URI.fullmatch(value.strip().split("?", 1)[0].strip())
    if not match:
        return None
    return match.group(1).lower(), match.group(2)


def spotify_short(value: str) -> bool:
    if spotify_uri(value):
        return False
    host = source_host(value)
    return host == "spotify.link" or host.endswith(".spotify.link")


def spotify_resource(value: str) -> tuple[str, str] | None:
    found = spotify_uri(value)
    if found:
        return found
    text = value.strip()
    if "://" not in text:
        text = "https://" + text
    host = source_host(text)
    if host not in _SPOTIFY_HOSTS and not spotify_short(text):
        return None
    match = _SPOTIFY_PATH.search(urlparse(text).path or "")
    if not match:
        return None
    return match.group(1).lower(), match.group(2)


def is_spotify_url(value: str) -> bool:
    if spotify_uri(value):
        return True
    host = source_host(value)
    return host in _SPOTIFY_HOSTS or host == "spotify.link" or host.endswith(".spotify.link")


def is_supported_url(value: str) -> bool:
    if is_spotify_url(value):
        return True
    host = source_host(value)
    if host in {"youtu.be", "on.soundcloud.com"}:
        return True
    return (
        host == "soundcloud.com"
        or host.endswith(".soundcloud.com")
        or host == "youtube.com"
        or host.endswith(".youtube.com")
    )


def validate_source_url(url: str) -> None:
    if is_spotify_url(url):
        if spotify_uri(url) or spotify_resource(url) or spotify_short(url):
            return
        raise ValueError("Pass a track, album, playlist, or artist link.")
    if not is_supported_url(url):
        raise ValueError(
            "URL does not look like a music streaming link. "
            "Pass a music streaming link."
        )


def read_spotify_page(url: str) -> tuple[str, str]:
    request = urllib.request.Request(url, headers=_PAGE_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", "replace"), response.geturl()
    except urllib.error.HTTPError as exc:
        raise DownloadFailed(f"Could not read that link ({exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise DownloadFailed(f"Could not read that link ({exc.reason}).") from exc


def resolve_spotify_resource(value: str) -> tuple[str, str]:
    if not spotify_short(value):
        found = spotify_resource(value)
        if found:
            return found
    else:
        text = value.strip()
        if "://" not in text:
            text = "https://" + text
        _body, final = read_spotify_page(text)
        found = spotify_resource(final)
        if found:
            return found
    raise ValueError("Pass a track, album, playlist, or artist link.")


def positive_duration(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def track_record(title: object, artist: object, duration: object) -> dict:
    name = title.strip() if isinstance(title, str) and title.strip() else "Unknown"
    by = artist.strip() if isinstance(artist, str) else ""
    return {"title": name, "artist": by, "duration": positive_duration(duration)}


def track_from_entity(entity: dict) -> dict:
    artists = entity.get("artists") or []
    names = [
        item.get("name")
        for item in artists
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("name").strip()
    ]
    artist = ", ".join(names) if names else entity.get("subtitle")
    return track_record(entity.get("name") or entity.get("title"), artist, entity.get("duration"))


def track_from_row(row: dict) -> dict | None:
    if row.get("entityType") not in (None, "track"):
        return None
    if row.get("isPlayable") is False:
        return None
    title = row.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    return track_record(title, row.get("subtitle"), row.get("duration"))


def read_spotify_entity(kind: str, spotify_id: str) -> dict:
    body, _final = read_spotify_page(f"https://open.spotify.com/embed/{kind}/{spotify_id}")
    match = re.search(
        r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>',
        body,
    )
    if not match:
        raise DownloadFailed("Could not read that link.")
    try:
        entity = json.loads(match.group(1))["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise DownloadFailed("Could not read that link.") from exc
    if not isinstance(entity, dict):
        raise DownloadFailed("Could not read that link.")
    return entity


def load_spotify(value: str) -> tuple[str, list[dict]]:
    kind, spotify_id = resolve_spotify_resource(value)
    entity = read_spotify_entity(kind, spotify_id)
    if kind == "track":
        return kind, [track_from_entity(entity)]
    tracks: list[dict] = []
    for row in entity.get("trackList") or []:
        if not isinstance(row, dict):
            continue
        item = track_from_row(row)
        if item:
            tracks.append(item)
    if not tracks:
        raise DownloadFailed("Nothing found at that URL.")
    return kind, tracks


def youtube_url_for_track(track: dict, opts: dict | None = None) -> str:
    artist = (track.get("artist") or "").strip()
    title = (track.get("title") or "").strip()
    query = f"{artist} - {title}" if artist else title
    if not query or query == "Unknown":
        raise DownloadFailed("Nothing found at that URL.")
    search_opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": "in_playlist",
        "skip_download": True,
        "noplaylist": True,
    }
    if opts and opts.get("cookiefile"):
        search_opts["cookiefile"] = opts["cookiefile"]
    if opts and opts.get("cookiesfrombrowser"):
        search_opts["cookiesfrombrowser"] = opts["cookiesfrombrowser"]
    with YoutubeDL(search_opts) as ydl:
        try:
            info = ydl.extract_info(f"ytsearch5:{query}", download=False)
        except DownloadError as exc:
            raise DownloadFailed(str(exc)) from exc
    entries = [
        entry
        for entry in ((info or {}).get("entries") or [])
        if entry and entry.get("id")
    ]
    if not entries:
        raise DownloadFailed(f"No matching audio found for {query}.")
    chosen = entries[0]
    duration = track.get("duration")
    if isinstance(duration, int) and duration > 0:
        target = duration / 1000
        for entry in entries:
            length = entry.get("duration")
            if isinstance(length, (int, float)) and abs(length - target) <= 5:
                chosen = entry
                break
    return f"https://www.youtube.com/watch?v={chosen['id']}"


def resolve_downloaded_path(ydl: YoutubeDL, info: dict) -> Path:
    """Resolve the on-disk path for a single downloaded (or simulated) entry."""
    requested = info.get("requested_downloads") or []
    if requested:
        filepath = requested[0].get("filepath")
        if filepath:
            return Path(filepath)

    filepath = info.get("filepath") or info.get("_filename")
    if filepath:
        return Path(filepath)

    prepared = Path(ydl.prepare_filename(info))
    # After FFmpegExtractAudio the extension may have changed.
    if not prepared.is_file():
        for candidate in prepared.parent.glob(prepared.stem + ".*"):
            if candidate.suffix.lower() not in {".json", ".description", ".jpg", ".png", ".webp"}:
                return candidate
    return prepared


def download_one(url: str, opts: dict) -> Path:
    """Download a single track and return its file path.

    Raises DownloadFailed on network/extract errors, ValueError for playlists/profiles.
    """
    if is_spotify_url(url):
        kind, tracks = load_spotify(url)
        if kind != "track" or len(tracks) != 1:
            raise ValueError(
                "Expected a single track URL, but got a profile or playlist. "
                "Pass one track or video link."
            )
        url = youtube_url_for_track(tracks[0], opts)

    single_opts = dict(opts)
    # Prefer failing early on multi-item pages when a single track is required.
    single_opts["noplaylist"] = True

    with YoutubeDL(single_opts) as ydl:
        try:
            info = ydl.extract_info(url, download=not single_opts.get("simulate"))
        except DownloadError as exc:
            raise DownloadFailed(str(exc)) from exc

        if info is None:
            raise DownloadFailed("Nothing found at that URL.")

        entries = info.get("entries")
        if entries is not None:
            items = [e for e in entries if e]
            if len(items) == 0:
                raise DownloadFailed("Nothing found at that URL.")
            if len(items) > 1:
                raise ValueError(
                    "Expected a single track URL, but got a profile or playlist. "
                    "Pass one track or video link."
                )
            info = items[0]
            if not single_opts.get("simulate"):
                # When noplaylist still yields one entry dict without a download, fetch it.
                if not info.get("requested_downloads") and not info.get("filepath"):
                    info = ydl.extract_info(
                        info.get("webpage_url") or info.get("url") or url,
                        download=True,
                    )

        path = resolve_downloaded_path(ydl, info)
        if not single_opts.get("simulate") and not path.is_file():
            raise DownloadFailed(f"Download finished but file not found: {path}")
        return path


def print_download_failure(exc: BaseException) -> None:
    print(f"Download failed: {exc}", file=sys.stderr)
    print(
        "\nTips:\n"
        "  • Confirm the URL opens in your browser while logged in.\n"
        "  • For private tracks, export cookies and pass --cookies.\n"
        "  • Install ffmpeg if you requested --format wav/mp3/m4a/opus.",
        file=sys.stderr,
    )


def download_spotify(url: str, opts: dict) -> int:
    try:
        kind, tracks = load_spotify(url)
    except DownloadFailed as exc:
        print(f"Download failed: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    limit = opts.get("playlistend")
    if isinstance(limit, int):
        tracks = tracks[:limit]
    if not tracks:
        print("Nothing found at that URL.", file=sys.stderr)
        return 1

    collection = kind != "track"
    if collection:
        print(f"Found {len(tracks)} item(s).")
    if opts.get("simulate"):
        if collection:
            for index, track in enumerate(tracks, start=1):
                artist = track.get("artist") or "?"
                print(f"  {index}. {artist} — {track.get('title')}")
        else:
            print(f"Would download: {tracks[0].get('title')}")
        return 0

    try:
        for track in tracks:
            download_one(youtube_url_for_track(track, opts), opts)
    except DownloadFailed as exc:
        print_download_failure(exc)
        return 1
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not collection:
        print(f"Downloaded: {tracks[0].get('title')}")
    return 0


def download(url: str, opts: dict) -> int:
    if is_spotify_url(url):
        return download_spotify(url, opts)
    with YoutubeDL(opts) as ydl:
        try:
            info = ydl.extract_info(url, download=not opts.get("simulate"))
        except DownloadError as exc:
            print_download_failure(exc)
            return 1

        if info is None:
            print("Nothing found at that URL.", file=sys.stderr)
            return 1

        entries = info.get("entries")
        if entries is not None:
            # Materialize generator so we can count without consuming twice.
            items = [e for e in entries if e]
            print(f"Found {len(items)} item(s).")
            if opts.get("simulate"):
                for i, entry in enumerate(items, start=1):
                    title = entry.get("title") or entry.get("id") or "unknown"
                    uploader = entry.get("uploader") or "?"
                    print(f"  {i}. {uploader} — {title}")
        else:
            title = info.get("title") or info.get("id") or "unknown"
            if opts.get("simulate"):
                print(f"Would download: {title}")
            else:
                print(f"Downloaded: {title}")

    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.quiet:
        print(BANNER)
        print()

    try:
        validate_source_url(args.url)
        output_dir = Path(args.output_dir).expanduser().resolve()
        if not args.dry_run:
            output_dir.mkdir(parents=True, exist_ok=True)

        opts = build_ydl_opts(
            output_dir=output_dir,
            audio_format=args.format,
            cookies=args.cookies,
            cookies_from_browser=args.cookies_from_browser,
            limit=args.limit,
            dry_run=args.dry_run,
            quiet=args.quiet,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if not args.quiet:
        mode = "Dry run" if args.dry_run else "Saving to"
        print(f"{mode}: {output_dir}")
        print(f"URL: {args.url}\n")

    return download(args.url, opts)


if __name__ == "__main__":
    raise SystemExit(main())
