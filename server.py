"""airtime: an MCP server that runs your own YouTube channel through the YouTube Data API v3.

The first tool call opens Google's sign-in in the browser; the token is kept for the next ones.
OAuth files live in ~/.airtime, outside any repository.
"""

import threading
from pathlib import Path
from typing import Literal

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

HOME = Path.home() / ".airtime"
CLIENT_SECRET = HOME / "client_secret.json"
TOKEN = HOME / "token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube"]

# Writable fields per the API reference. videos.update and channels.update clear any
# writable field left out of a part, so updates send the current values plus the changes.
SNIPPET_WRITABLE = ("title", "description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage")
STATUS_WRITABLE = ("privacyStatus", "publishAt", "license", "embeddable", "publicStatsViewable",
                   "selfDeclaredMadeForKids", "containsSyntheticMedia")
BRANDING_WRITABLE = ("description", "keywords", "country", "defaultLanguage", "unsubscribedTrailer",
                     "trackingAnalyticsAccountId")

mcp = MCPServer("airtime")
SIGN_IN = threading.Lock()


def _sign_in() -> Credentials:
    """Open Google's sign-in in the browser and wait for the user to allow access."""
    if not CLIENT_SECRET.exists():
        raise ToolError(f"No OAuth client yet: put the JSON from Google Cloud at {CLIENT_SECRET} (README, Set it up).")
    # No prompt message: stdout is the MCP channel.
    return InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES).run_local_server(
        port=0, authorization_prompt_message=None)


def _youtube():
    with SIGN_IN:  # parallel first calls share one sign-in instead of opening two
        creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES) if TOKEN.exists() else None
        if not creds:
            creds = _sign_in()
            TOKEN.write_text(creds.to_json())
        elif not creds.valid:
            try:
                creds.refresh(Request())
            except RefreshError:
                creds = _sign_in()  # expired or revoked
            TOKEN.write_text(creds.to_json())
    # A fresh client per call: httplib2 is not thread-safe and sync tools run on worker threads.
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _exec(request):
    """Run a request (execute() also drives resumable uploads); surface API errors to the model."""
    try:
        return request.execute(num_retries=3)
    except HttpError as e:
        raise ToolError(f"YouTube API error {e.status_code}: {e.reason}") from e


def _media(path: str) -> MediaFileUpload:
    if not Path(path).is_file():
        raise ToolError(f"File not found: {path}")
    return MediaFileUpload(path, resumable=True)


def _merge(current: dict, writable: tuple[str, ...], changes: dict) -> dict:
    """Current writable fields overlaid with the non-None changes."""
    return {k: current[k] for k in writable if k in current} | {k: v for k, v in changes.items() if v is not None}


def _status_body(current: dict, changes: dict) -> dict:
    status = _merge(current, STATUS_WRITABLE, changes)
    if status.get("publishAt") and status.get("privacyStatus") != "private":
        if changes.get("publishAt"):
            raise ToolError("publish_at (scheduling) requires privacy_status 'private'.")
        status.pop("publishAt")  # going public/unlisted now cancels the old schedule
    return status


def _my_channel(yt, part: str) -> dict:
    items = _exec(yt.channels().list(part=part, mine=True)).get("items", [])
    if not items:
        raise ToolError("This Google account has no YouTube channel.")
    return items[0]


@mcp.tool()
def get_channel() -> dict:
    """Read the signed-in user's channel: title, handle, description, branding settings, statistics."""
    return _my_channel(_youtube(), "snippet,brandingSettings,statistics,status,contentDetails")


@mcp.tool()
def list_my_videos(max_results: int = 25, page_token: str | None = None) -> dict:
    """List the channel's uploads, newest first, including private and scheduled ones.

    max_results is 1-50. Pass next_page_token back as page_token for the next page.
    """
    yt = _youtube()
    uploads = _my_channel(yt, "contentDetails")["contentDetails"]["relatedPlaylists"]["uploads"]
    page = _exec(yt.playlistItems().list(part="contentDetails", playlistId=uploads,
                                         maxResults=max(1, min(max_results, 50)), pageToken=page_token))
    ids = [i["contentDetails"]["videoId"] for i in page.get("items", [])]
    videos = _exec(yt.videos().list(part="snippet,status,contentDetails,statistics", id=",".join(ids))) if ids else {}
    return {
        "videos": [{
            "id": v["id"],
            "url": f"https://youtu.be/{v['id']}",
            "title": v["snippet"]["title"],
            "published_at": v["snippet"].get("publishedAt"),
            "privacy_status": v["status"]["privacyStatus"],
            "publish_at": v["status"].get("publishAt"),
            "upload_status": v["status"].get("uploadStatus"),
            "duration": v["contentDetails"].get("duration"),
            "views": v.get("statistics", {}).get("viewCount"),
        } for v in videos.get("items", [])],
        "next_page_token": page.get("nextPageToken"),
    }


@mcp.tool()
def upload_video(
    file_path: str,
    title: str,
    description: str,
    privacy_status: Literal["private", "unlisted", "public"],
    made_for_kids: bool,
    contains_synthetic_media: bool,
    tags: list[str] | None = None,
    category_id: str = "1",
    default_language: str = "pt-BR",
    publish_at: str | None = None,
    has_paid_product_placement: bool = False,
) -> dict:
    """Upload a local video file to the channel. Costs 1 call of the 100-uploads/day quota.

    privacy_status, made_for_kids and contains_synthetic_media are required on purpose: the API
    publishes as public when privacy is omitted, and the audience and altered/synthetic-content
    declarations are the creator's call. Ask the user rather than guess.
    publish_at schedules the release (RFC 3339, e.g. 2026-12-20T18:00:00-03:00) and needs 'private'.
    A vertical video of 3 minutes or less becomes a Short automatically; there is no Shorts flag.
    category_id 1 is Film & Animation. Set the thumbnail afterwards with set_thumbnail.
    """
    status = _status_body({}, {"privacyStatus": privacy_status, "publishAt": publish_at,
                               "selfDeclaredMadeForKids": made_for_kids,
                               "containsSyntheticMedia": contains_synthetic_media})
    body = {
        "snippet": {"title": title, "description": description, "tags": tags or [], "categoryId": category_id,
                    "defaultLanguage": default_language, "defaultAudioLanguage": default_language},
        "status": status,
        "paidProductPlacementDetails": {"hasPaidProductPlacement": has_paid_product_placement},
    }
    video = _exec(_youtube().videos().insert(part=",".join(body), body=body, media_body=_media(file_path)))
    return {"id": video["id"], "url": f"https://youtu.be/{video['id']}", "status": video.get("status")}


@mcp.tool()
def update_video(
    video_id: str,
    title: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    category_id: str | None = None,
    default_language: str | None = None,
    privacy_status: Literal["private", "unlisted", "public"] | None = None,
    publish_at: str | None = None,
    made_for_kids: bool | None = None,
    contains_synthetic_media: bool | None = None,
) -> dict:
    """Change an existing video's metadata. Only the fields passed change; the rest are kept.

    tags replaces the whole tag list. publish_at (RFC 3339) needs privacy 'private'; making a
    scheduled video public or unlisted cancels its schedule. Costs 51 quota units.
    """
    yt = _youtube()
    items = _exec(yt.videos().list(part="snippet,status", id=video_id)).get("items", [])
    if not items:
        raise ToolError(f"No video {video_id} on this channel.")
    snippet = {"title": title, "description": description, "tags": tags, "categoryId": category_id,
               "defaultLanguage": default_language}
    status = {"privacyStatus": privacy_status, "publishAt": publish_at,
              "selfDeclaredMadeForKids": made_for_kids, "containsSyntheticMedia": contains_synthetic_media}
    body = {"id": video_id}
    if any(v is not None for v in snippet.values()):
        body["snippet"] = _merge(items[0]["snippet"], SNIPPET_WRITABLE, snippet)
    if any(v is not None for v in status.values()):
        body["status"] = _status_body(items[0]["status"], status)
    if len(body) == 1:
        raise ToolError("Nothing to update: pass at least one field.")
    video = _exec(yt.videos().update(part=",".join(k for k in body if k != "id"), body=body))
    return {"id": video["id"], "snippet": video.get("snippet"), "status": video.get("status")}


@mcp.tool()
def set_thumbnail(video_id: str, image_path: str) -> dict:
    """Set a custom thumbnail (JPEG or PNG, up to 50 MB).

    Call only after the video finished processing (upload_status 'processed' in list_my_videos).
    The channel needs intermediate features (phone verification) for custom thumbnails. Costs 50 units.
    """
    return _exec(_youtube().thumbnails().set(videoId=video_id, media_body=_media(image_path)))


@mcp.tool()
def update_channel_branding(
    description: str | None = None,
    keywords: str | None = None,
    country: str | None = None,
    default_language: str | None = None,
    unsubscribed_trailer: str | None = None,
) -> dict:
    """Change the channel description, keywords, country, default language or trailer video ID.

    Only the fields passed change; the rest are kept. keywords is one space-separated string;
    put multi-word keywords in double quotes. country is ISO 3166 (BR). The channel name, handle,
    profile picture and links can't be changed through the API. Costs 51 units.
    """
    yt = _youtube()
    channel = _my_channel(yt, "brandingSettings")
    changes = {"description": description, "keywords": keywords, "country": country,
               "defaultLanguage": default_language, "unsubscribedTrailer": unsubscribed_trailer}
    if all(v is None for v in changes.values()):
        raise ToolError("Nothing to update: pass at least one field.")
    current = channel.get("brandingSettings", {}).get("channel", {})
    body = {"id": channel["id"], "brandingSettings": {"channel": _merge(current, BRANDING_WRITABLE, changes)}}
    return _exec(yt.channels().update(part="brandingSettings", body=body))["brandingSettings"]


@mcp.tool()
def set_banner(image_path: str) -> dict:
    """Upload a channel banner and apply it. 16:9, at least 2048x1152 (2560x1440 recommended),
    JPEG or PNG up to 6 MB. Costs 50 units."""
    return _exec(_youtube().channelBanners().insert(media_body=_media(image_path)))


if __name__ == "__main__":
    mcp.run()
