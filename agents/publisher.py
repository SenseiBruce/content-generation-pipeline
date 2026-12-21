"""
agents/publisher.py

Uploads finished videos to YouTube via the Data API v3.
Schedules at India high-traffic time slots:
  7:30 AM IST | 12:30 PM IST | 6:30 PM IST | 9:00 PM IST
(change them with FINANCE_PUBLISH_SLOTS="08:00,13:00,20:30"; by default the first
slot is tomorrow's, FINANCE_PUBLISH_LEAD_HOURS=2 lets a video publish two hours
after its upload, while the news is fresh).

Slot collision detection: checks existing scheduled videos before assigning.
Takes the first free slot from tomorrow on; when the next LOOKAHEAD_DAYS are full
it keeps looking, up to MAX_QUEUE_DAYS, so a long queue never double-books a slot.

Authentication: uses youtube_token.json (OAuth2 offline credentials).

Other channels (run_channel.py) upload with their own token through
upload_channel_video(), at their own publish slots in their audience's time zone.
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv
from pydantic import ValidationError

from pipeline.logger import get_logger
from pipeline.openlens import SUMMARY_NAME, read_result
from pipeline.schemas import YouTubeUploadResponse
from pipeline.youtube_meta import clean_snippet

log = get_logger("publisher")

load_dotenv(Path(__file__).parent.parent / ".env")

TOKEN_FILE = Path(__file__).parent.parent / "youtube_token.json"
CLIENT_SECRETS_FILE = Path(__file__).parent.parent / "client_secret.json"

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

# India high-traffic publish slots (IST hours/minutes)
PREFERRED_SLOTS_IST = [
    (7, 30),  # 7:30 AM IST
    (12, 30),  # 12:30 PM IST
    (18, 30),  # 6:30 PM IST
    (21, 0),  # 9:00 PM IST
]

IST = "Asia/Kolkata"

# Days ahead a free slot is expected; past this the queue is logged as running long.
LOOKAHEAD_DAYS = 4
# Days ahead searched before giving up and reusing a slot (a backlog of uploads
# fills the first few days quickly; doubling up would publish two videos at once).
MAX_QUEUE_DAYS = 60

# Tags added to every upload for discoverability
DEFAULT_TAGS = [
    "#Shorts",
    "finance",
    "money",
    "india",
    "tax",
    "rbi",
    "sebi",
    "investment",
    "stockmarket",
    "personalfinance",
    "capitalarchitects",
]


def _get_youtube_client(token_file: Path = TOKEN_FILE):
    """
    Build and return an authenticated YouTube API client.
    Requires the token file to already exist (run auth_youtube.py first).
    """
    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError:
        raise RuntimeError(
            "google-api-python-client not installed. "
            "Run: pip install google-api-python-client google-auth-oauthlib"
        )

    if not token_file.exists():
        raise RuntimeError(
            f"YouTube token not found at {token_file}. Run auth_youtube.py to authenticate."
        )

    creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _ist_slot_to_utc(date: datetime, hour: int, minute: int) -> datetime:
    """
    Convert an IST hour:minute on a given date to timezone-aware UTC datetime.
    IST = UTC + 5:30
    """
    ist_dt = date.replace(hour=hour, minute=minute, second=0, microsecond=0)
    utc_dt = ist_dt - timedelta(hours=5, minutes=30)
    return utc_dt.replace(tzinfo=timezone.utc)


def slot_to_utc(date: datetime, hour: int, minute: int, tz: str = IST) -> datetime:
    """A wall-clock time on ``date`` in time zone ``tz`` (daylight saving included), in UTC."""
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("Unknown time zone '%s'; treating publish slots as UTC.", tz)
        zone = ZoneInfo("UTC")
    local = datetime(date.year, date.month, date.day, hour, minute, tzinfo=zone)
    return local.astimezone(timezone.utc)


def parse_slots(slots: Sequence[str]) -> list[Tuple[int, int]]:
    """``["12:00", "19:30"]`` -> ``[(12, 0), (19, 30)]``; malformed entries are skipped."""
    parsed: list[Tuple[int, int]] = []
    for slot in slots:
        try:
            hour, minute = (int(part) for part in str(slot).split(":", 1))
        except ValueError:
            log.warning("Ignoring publish slot '%s' (expected HH:MM)", slot)
            continue
        if 0 <= hour < 24 and 0 <= minute < 60:
            parsed.append((hour, minute))
        else:
            log.warning("Ignoring publish slot '%s' (no such time of day)", slot)
    return sorted(set(parsed))


FINANCE_SLOTS_ENV = "FINANCE_PUBLISH_SLOTS"
FINANCE_LEAD_ENV = "FINANCE_PUBLISH_LEAD_HOURS"


def finance_publish_slots(env: Optional[Mapping[str, str]] = None) -> list[Tuple[int, int]]:
    """The finance channel's publish times (IST): ``FINANCE_PUBLISH_SLOTS``, else the defaults.

    ``"08:00, 13:00,20:30"`` -> ``[(8, 0), (13, 0), (20, 30)]``. A value with no usable
    time logs a warning and keeps the default slots, so a typo never stops uploads.
    """
    env = os.environ if env is None else env
    raw = str(env.get(FINANCE_SLOTS_ENV, "") or "").strip()
    if not raw:
        return list(PREFERRED_SLOTS_IST)
    slots = parse_slots([part.strip() for part in raw.split(",") if part.strip()])
    if not slots:
        log.warning("%s=%r has no HH:MM time; using the default slots.", FINANCE_SLOTS_ENV, raw)
        return list(PREFERRED_SLOTS_IST)
    return slots


def finance_lead_hours(env: Optional[Mapping[str, str]] = None) -> Optional[float]:
    """Hours between upload and the earliest publish time (``FINANCE_PUBLISH_LEAD_HOURS``).

    None (unset or unusable) keeps the old rule: the first slot on tomorrow's date.
    """
    env = os.environ if env is None else env
    raw = str(env.get(FINANCE_LEAD_ENV, "") or "").strip()
    if not raw:
        return None
    try:
        hours = float(raw)
    except ValueError:
        hours = -1.0
    if not 0 <= hours <= MAX_QUEUE_DAYS * 24:  # NaN fails too
        log.warning(
            "%s=%r is not a number of hours from 0 to %d; publishing from tomorrow.",
            FINANCE_LEAD_ENV,
            raw,
            MAX_QUEUE_DAYS * 24,
        )
        return None
    return hours


def _fetch_occupied_slots(youtube) -> set[datetime]:
    """
    Retrieve all videos currently marked as scheduled (private + publishAt set).
    Returns a set of their publishAt datetimes (UTC, minute-precision).
    """
    occupied: set[datetime] = set()

    try:
        # Get uploads playlist
        channel_resp = youtube.channels().list(part="contentDetails", mine=True).execute()
        playlist_id = channel_resp["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]

        request = youtube.playlistItems().list(
            part="contentDetails", playlistId=playlist_id, maxResults=50
        )
        while request:
            resp = request.execute()
            video_ids = [item["contentDetails"]["videoId"] for item in resp.get("items", [])]

            if video_ids:
                status_resp = youtube.videos().list(part="status", id=",".join(video_ids)).execute()
                for item in status_resp.get("items", []):
                    status = item.get("status", {})
                    if status.get("privacyStatus") == "private" and status.get("publishAt"):
                        dt = datetime.fromisoformat(status["publishAt"].replace("Z", "+00:00"))
                        occupied.add(dt.replace(second=0, microsecond=0, tzinfo=timezone.utc))

            request = youtube.playlistItems().list_next(request, resp)

    except Exception as e:  # noqa: BLE001 - HttpError, network or a bad payload: never block an upload
        log.warning("Could not fetch scheduled videos for collision check: %s", e)

    return occupied


def _find_next_slot(
    youtube,
    start_from: datetime,
    slots: Sequence[Tuple[int, int]] = PREFERRED_SLOTS_IST,
    tz: str = IST,
    not_before: Optional[datetime] = None,
) -> str:
    """
    Find the next available publish slot after start_from.
    Slots are wall-clock times in ``tz`` (India by default). The search starts on
    start_from's date; ``not_before`` also skips that day's slots before it.
    Returns ISO 8601 UTC string (e.g. 2026-03-01T02:00:00Z).
    """
    occupied = _fetch_occupied_slots(youtube)
    log.debug("Found %d occupied slots", len(occupied))

    if start_from.tzinfo is None:
        search_base = start_from.replace(tzinfo=timezone.utc)
    else:
        search_base = start_from

    for day_offset in range(MAX_QUEUE_DAYS + 1):
        candidate_day = (search_base + timedelta(days=day_offset)).date()
        base = datetime(candidate_day.year, candidate_day.month, candidate_day.day)

        for hour, minute in slots:
            utc_slot = slot_to_utc(base, hour, minute, tz)
            # Must be at least 30 minutes in the future
            if utc_slot <= (datetime.now(timezone.utc) + timedelta(minutes=30)):
                continue
            if not_before is not None and utc_slot < not_before:
                continue
            # Check collision (within same hour bucket)
            slot_rounded = utc_slot.replace(second=0, microsecond=0)
            if slot_rounded not in occupied:
                if day_offset > LOOKAHEAD_DAYS:
                    log.warning(
                        "The next %d days of publish slots are full; queued %d days out.",
                        LOOKAHEAD_DAYS,
                        day_offset,
                    )
                log.info(
                    "Scheduled slot: %02d:%02d %s on %s (UTC: %s)",
                    hour,
                    minute,
                    tz,
                    candidate_day,
                    utc_slot.isoformat(),
                )
                return utc_slot.strftime("%Y-%m-%dT%H:%M:%S") + "Z"

    # Fallback: the last slot of the day after the search window opens
    hour, minute = slots[-1] if slots else (21, 0)
    fallback_day = datetime.now(timezone.utc) + timedelta(days=1)
    fallback_utc = slot_to_utc(fallback_day, hour, minute, tz)
    log.warning(
        "No free slot found in %d days — using fallback %02d:%02d %s next day",
        MAX_QUEUE_DAYS,
        hour,
        minute,
        tz,
    )
    return fallback_utc.strftime("%Y-%m-%dT%H:%M:%S") + "Z"


def _video_id_from_upload_response(response: dict) -> str:
    """Validate a YouTube videos.insert payload and return the video id."""
    return YouTubeUploadResponse.model_validate(response).id


def set_thumbnail(youtube, video_id: str, thumbnail_path: Path) -> bool:
    """
    Attach a custom thumbnail to an uploaded video.

    YouTube only allows custom thumbnails on verified channels, so a refusal is
    logged and ignored: the video itself is already uploaded.
    """
    if not Path(thumbnail_path).exists():
        log.warning("Thumbnail %s not found; leaving YouTube's default.", thumbnail_path)
        return False
    try:
        from googleapiclient.http import MediaFileUpload

        youtube.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg"),
        ).execute()
    except Exception as exc:  # noqa: BLE001 - never fail an upload over its thumbnail
        log.warning("Could not set thumbnail for %s: %s", video_id, exc)
        return False
    log.info("Thumbnail set for %s", video_id)
    return True


CAPTION_NAME = "English"


def _has_own_caption_track(youtube, video_id: str, language: str) -> bool:
    """True when the video already has a caption track we (or someone) uploaded in ``language``.

    YouTube's automatic captions (``trackKind`` ``asr``) don't count: they are often
    wrong on names and numbers, which is what an uploaded track fixes.
    """
    resp = youtube.captions().list(part="snippet", videoId=video_id).execute()
    for item in resp.get("items", []):
        snippet = item.get("snippet", {})
        kind = str(snippet.get("trackKind", "")).lower()
        lang = str(snippet.get("language", "")).lower()
        if kind != "asr" and lang.split("-")[0] == language.lower().split("-")[0]:
            return True
    return False


def add_caption_track(
    video_id: str,
    srt_path: Path,
    token_file: Path = TOKEN_FILE,
    language: str = "en",
    name: str = CAPTION_NAME,
    youtube=None,
) -> str:
    """
    Upload the video's own subtitles (an SRT made from the voice's word timings) to YouTube.

    Viewers then get exact closed captions instead of YouTube's automatic ones, and
    the words are readable by YouTube search. A video that already has an uploaded
    track in that language is left alone, so running this twice never adds a copy.

    Returns ``"added"``, ``"exists"`` or ``"failed"``. A failure is logged and never
    raises: the video itself is already up.
    """
    srt = Path(srt_path)
    if not srt.is_file() or not srt.read_text(encoding="utf-8").strip():
        log.warning("Captions %s missing or empty; YouTube keeps its automatic ones.", srt)
        return "failed"
    try:
        from googleapiclient.http import MediaFileUpload

        if youtube is None:
            youtube = _get_youtube_client(token_file)
        if _has_own_caption_track(youtube, video_id, language):
            log.info("Captions already on %s; not adding another track.", video_id)
            return "exists"
        youtube.captions().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "language": language,
                    "name": name,
                    "isDraft": False,
                }
            },
            media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream"),
        ).execute()
    except Exception as exc:  # noqa: BLE001 - never fail an upload over its captions
        log.warning("Could not add captions to %s: %s", video_id, exc)
        return "failed"
    log.info("Captions added to %s (%s)", video_id, language)
    return "added"


_OFF = {"0", "false", "no", "off"}


def captions_enabled() -> bool:
    """Finance uploads add their own captions unless ``UPLOAD_CAPTIONS`` is 0/false/no/off."""
    return os.environ.get("UPLOAD_CAPTIONS", "").strip().lower() not in _OFF


def finance_captions_for(video_path: Path) -> Optional[Path]:
    """
    The subtitles that match a finance render, or None.

    The stitcher writes ``<hash>_<name>_final.srt`` next to ``_final.mp4``. When the
    upload is OpenLens's cut instead (a ``*_openlens`` folder), only OpenLens's own
    subtitles fit it: the stitcher's would run ahead of the voice after every cut.
    """
    video = Path(video_path)
    if video.parent.name.endswith("_openlens"):
        summary = video.parent / SUMMARY_NAME
        result = read_result(summary) if summary.is_file() else None
        if result is not None and result.video.resolve() == video.resolve():
            return result.subtitles
        return None
    srt = video.with_suffix(".srt")
    return srt if srt.is_file() and srt.stat().st_size > 0 else None


def upload_video(
    video_path: Path, script: dict, thumbnail_path: Optional[Path] = None
) -> Optional[str]:
    """
    Upload a finished video to the Capital Architects YouTube channel.

    Args:
        video_path: Path to the final MP4 file.
        script:     Approved script dict (provides title, description, tags).
        thumbnail_path: Optional custom thumbnail, set after the upload succeeds.

    After the upload the video's own subtitles (see ``finance_captions_for``) go up
    as its English caption track, unless ``UPLOAD_CAPTIONS=0``. A missing file or a
    refused track only logs: the video is already up.

    Returns:
        YouTube video ID string on success, None on failure.
    """
    from googleapiclient.http import MediaFileUpload

    title = script.get("title", "Finance News Short")
    description = script.get("description", "#Shorts #Finance #India")
    project_name = script.get("project_name", "")

    log.info("=== Publisher: uploading '%s' ===", project_name)

    try:
        youtube = _get_youtube_client()
    except RuntimeError as e:
        log.error("YouTube auth error: %s", e)
        return None

    # Earliest free slot from tomorrow on, or FINANCE_PUBLISH_LEAD_HOURS from now
    lead = finance_lead_hours()
    now = datetime.now(timezone.utc)
    if lead is None:
        start_from, not_before = now + timedelta(days=1), None
    else:
        start_from = not_before = now + timedelta(hours=lead)
    publish_at = _find_next_slot(
        youtube, start_from, finance_publish_slots(), IST, not_before=not_before
    )

    ist_display = (
        datetime.fromisoformat(publish_at.replace("Z", "+00:00")) + timedelta(hours=5, minutes=30)
    ).strftime("%Y-%m-%d %H:%M IST")
    log.info("Publishing at: %s (%s)", publish_at, ist_display)

    # Tags: Use script-specific tags if available, else fallback to defaults
    script_tags = script.get("tags", [])
    if not isinstance(script_tags, list):
        script_tags = []

    # Script tags first, then the defaults, within YouTube's 500-character tag limit
    title, description, tags, notes = clean_snippet(
        title, description, script_tags + DEFAULT_TAGS, "Finance News Short"
    )
    for note in notes:
        log.warning("Upload metadata: %s", note)

    # Build the upload metadata body
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": "27",  # Education
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": "private",  # Private until scheduled time
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": False,
            "madeForKids": False,
        },
    }

    media = MediaFileUpload(str(video_path), chunksize=1024 * 1024, resumable=True)

    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    video_id = None
    try:
        from googleapiclient.errors import HttpError

        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                log.debug("Upload progress: %d%%", int(status.progress() * 100))

        video_id = _video_id_from_upload_response(response)
        log.info("✅ Uploaded: https://youtu.be/%s (scheduled %s)", video_id, ist_display)
        if thumbnail_path is not None:
            set_thumbnail(youtube, video_id, thumbnail_path)

    except HttpError as e:
        log.error("Upload failed for '%s': %s", project_name, e)
        return None
    except (OSError, ValueError, KeyError, ValidationError) as e:
        log.error("Upload failed for '%s': %s", project_name, e)
        return None

    if video_id and captions_enabled():
        captions = finance_captions_for(video_path)
        if captions is None:
            log.info("No captions file for %s; YouTube keeps its automatic ones.", video_path)
        else:
            add_caption_track(video_id, captions, youtube=youtube)
    return video_id


def upload_channel_video(
    video_path: Path,
    metadata: dict[str, Any],
    token_file: Path,
    thumbnail_path: Optional[Path] = None,
) -> Optional[dict[str, str]]:
    """
    Upload a video for one of the extra channels (run_channel.py), with that channel's token.

    ``metadata`` is the channel's metadata.json: title, description, tags, and
    ``timezone`` plus ``publish_slots`` ("HH:MM") for scheduling. The video goes up
    private and is set to publish at the next free slot from tomorrow on.

    Returns ``{"video_id", "publish_at"}`` on success, None on failure.
    """
    title, description, tags, notes = clean_snippet(
        metadata.get("title"), metadata.get("description"), metadata.get("tags") or []
    )
    for note in notes:
        log.warning("Upload metadata: %s", note)
    tz = str(metadata.get("timezone") or "UTC")
    slots = parse_slots(metadata.get("publish_slots") or []) or [(12, 0)]

    log.info("=== Publisher: uploading '%s' (%s) ===", title, metadata.get("channel", "channel"))
    try:
        youtube = _get_youtube_client(token_file)
    except RuntimeError as e:
        log.error("YouTube auth error: %s", e)
        return None

    publish_at = _find_next_slot(youtube, datetime.now(timezone.utc) + timedelta(days=1), slots, tz)
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": "27",  # Education
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": "private",  # Private until scheduled time
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": False,
            "madeForKids": False,
        },
    }

    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    media = MediaFileUpload(str(video_path), chunksize=1024 * 1024, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    try:
        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                log.debug("Upload progress: %d%%", int(status.progress() * 100))
        video_id = _video_id_from_upload_response(response)
    except (HttpError, OSError, ValueError, KeyError, ValidationError) as e:
        log.error("Upload failed for '%s': %s", title, e)
        return None

    log.info("✅ Uploaded: https://youtu.be/%s (publishes %s UTC)", video_id, publish_at)
    if thumbnail_path is not None:
        set_thumbnail(youtube, video_id, thumbnail_path)
    return {"video_id": video_id, "publish_at": publish_at}


if __name__ == "__main__":
    # Manual test: upload the first video in data/output/
    output_dir = Path(__file__).parent.parent / "data" / "output"
    videos = list(output_dir.glob("*_final.mp4"))
    if not videos:
        print("No videos in data/output/")
    else:
        # Load matching script from approved
        v = videos[0]
        story_hash = v.stem.split("_")[0]
        approved_dir = Path(__file__).parent.parent / "data" / "approved"
        script_file = approved_dir / f"approved_{story_hash}.json"
        if script_file.exists():
            script = json.loads(script_file.read_text())
            vid_id = upload_video(v, script)
            print(f"Uploaded: {vid_id}")
        else:
            print(f"No script found for hash {story_hash}")
