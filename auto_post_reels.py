import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
import pytz
from composio import Composio
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

COMPOSIO_API_KEY = os.environ["COMPOSIO_API_KEY"]
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
SOURCE_FOLDER_ID = os.getenv("DRIVE_FOLDER_ID", "1mEYFqrq18OvMLZTtiG0K2bdz06WBStBN")
IG_USER_ID = os.getenv("IG_USER_ID", "29455266274094650")

YT_CLIENT_ID = os.getenv("YT_CLIENT_ID")
YT_CLIENT_SECRET = os.getenv("YT_CLIENT_SECRET")
YT_REFRESH_TOKEN = os.getenv("YT_REFRESH_TOKEN")

COMPOSIO_USER_ID = "pg-test-d665fafa-830d-43fe-a613-35a6d65989c0"
DRIVE_CONNECTED_ACCOUNT_ID = "ca_1MOnQOO1itBC"
IG_CONNECTED_ACCOUNT_ID = "ca_dZSI29d1CgqX"
PUBLISHED_FOLDER_NAME = "Published"

# Initialize Composio client for Google Drive and Instagram
composio = Composio(api_key=COMPOSIO_API_KEY)


def run_tool(slug: str, arguments: dict) -> dict:
    """Routes Google Drive and Instagram calls to their respective connected accounts."""
    if slug.startswith("GOOGLEDRIVE_"):
        connected_account_id = DRIVE_CONNECTED_ACCOUNT_ID
    else:
        connected_account_id = IG_CONNECTED_ACCOUNT_ID

    res = composio.tools.execute(
        slug=slug,
        arguments=arguments,
        user_id=COMPOSIO_USER_ID,
        connected_account_id=connected_account_id,
        dangerously_skip_version_check=True,
    )
    if isinstance(res, dict):
        return res
    return getattr(res, "model_dump", lambda: res.__dict__)()


def get_or_create_published_folder() -> str:
    query = (
        f"name = '{PUBLISHED_FOLDER_NAME}' "
        f"and mimeType = 'application/vnd.google-apps.folder' "
        f"and '{SOURCE_FOLDER_ID}' in parents "
        f"and trashed = false"
    )
    res = run_tool(
        "GOOGLEDRIVE_FIND_FILE",
        {"q": query, "fields": "files(id,name)"},
    )
    files = res.get("data", {}).get("files", [])
    if files:
        return files[0]["id"]

    create_res = run_tool(
        "GOOGLEDRIVE_CREATE_FOLDER",
        {"name": PUBLISHED_FOLDER_NAME, "parent_id": SOURCE_FOLDER_ID},
    )
    return create_res["data"]["id"]


def get_next_video() -> dict | None:
    query = (
        f"'{SOURCE_FOLDER_ID}' in parents "
        f"and mimeType contains 'video/' "
        f"and trashed = false"
    )
    res = run_tool(
        "GOOGLEDRIVE_FIND_FILE",
        {
            "q": query,
            "orderBy": "createdTime",
            "pageSize": 1,
            "fields": "files(id,name,mimeType,parents)",
        },
    )
    files = res.get("data", {}).get("files", [])
    return files[0] if files else None


def build_metadata(filename: str) -> dict:
    """Generates both Instagram Reels and YouTube Shorts metadata in one Gemini call."""
    clean_title = os.path.splitext(filename)[0].replace("_", " ").replace("-", " ").strip()
    fallback = {
        "ig_caption": (
            f"{clean_title} ✨\n\n"
            f"Follow @artiah_c for more stories and art!\n\n"
            f"#ArtiahC #IndianArt #Storytelling #ReelsIndia #Heritage"
        ),
        "yt_title": f"{clean_title[:58]} #Shorts",
        "yt_description": (
            f"{clean_title} ✨\n\n"
            f"Subscribe to @indianartwrq for more Indian art, culture, and stories!\n\n"
            f"#Shorts #IndianArt #Storytelling #Heritage"
        ),
        "yt_tags": [
            "Indian Art",
            "Indian Heritage",
            "Storytelling",
            "Shorts",
            "Culture",
            "Art",
            clean_title,
        ],
    }

    if not GEMINI_API_KEY:
        print("GEMINI_API_KEY not set; using default metadata template.")
        return fallback

    prompt = (
        f"Generate social media metadata for a short vertical video titled '{clean_title}' "
        f"about Indian art, heritage, and storytelling. "
        f"Return a JSON object with exactly these keys:\n"
        f'- "ig_caption": Engaging Instagram Reel caption for @artiah_c (1-line hook, 1-2 line description, '
        f"CTA mentioning @artiah_c, and 8-12 relevant hashtags on the last line).\n"
        f'- "yt_title": Searchable, curiosity-driven YouTube Shorts title under 65 characters ending with #Shorts.\n'
        f'- "yt_description": YouTube Shorts description (2-line hook, brief context, subscribe CTA for @indianartwrq, '
        f"and 3-5 relevant hashtags at the end).\n"
        f'- "yt_tags": Array of 8-12 relevant keyword tag strings (no # symbol).\n'
        f"Return only valid JSON."
    )

    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
    ).encode("utf-8")

    last_error = None
    for model_name in ("gemini-3.8-flash", "gemini-2.0-flash"):
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        max_attempts = 2 if model_name == "gemini-3.8-flash" else 1
        for attempt in range(1, max_attempts + 1):
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                text = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                parsed = json.loads(text)
                if parsed.get("ig_caption") and parsed.get("yt_title"):
                    yt_title = parsed["yt_title"].strip()
                    if "#shorts" not in yt_title.lower():
                        yt_title = f"{yt_title[:85]} #Shorts"
                    parsed["yt_title"] = yt_title[:100]
                    parsed["yt_description"] = parsed.get("yt_description") or fallback["yt_description"]
                    parsed["yt_tags"] = parsed.get("yt_tags") or fallback["yt_tags"]
                    print(f"Generated Instagram and YouTube metadata using Gemini API ({model_name}).")
                    return parsed
            except urllib.error.HTTPError as e:
                last_error = e
                if e.code == 503 and attempt < max_attempts:
                    print(f"Gemini model {model_name} returned 503 (attempt {attempt}/{max_attempts}); retrying in 5s...")
                    time.sleep(5)
                    continue
                print(f"Gemini model {model_name} failed ({e}); trying next fallback if available.")
                break
            except Exception as e:
                last_error = e
                print(f"Gemini model {model_name} failed ({e}); trying next fallback if available.")
                break

    print(f"Gemini metadata generation failed ({last_error}); using fallback template.")
    return fallback


def move_file_to_published(file_id: str, published_folder_id: str):
    run_tool(
        "GOOGLEDRIVE_MOVE_FILE",
        {
            "file_id": file_id,
            "add_parents": published_folder_id,
            "remove_parents": SOURCE_FOLDER_ID,
        },
    )


def prepare_youtube_short_file(s3_url: str, file_name: str) -> tuple[str, list[str]]:
    """
    Downloads the video to the temporary GitHub Actions runner and converts it
    to a true 1080x1920 (9:16) vertical MP4 using ffmpeg ONLY for YouTube Shorts
    if it is not already vertical. Returns (final_video_path, files_to_cleanup).
    """
    tmp_dir = tempfile.gettempdir()
    in_path = os.path.join(tmp_dir, f"yt_in_{file_name}")
    out_path = os.path.join(tmp_dir, f"yt_short_{os.path.splitext(file_name)[0]}.mp4")
    cleanup = [in_path]

    urllib.request.urlretrieve(s3_url, in_path)
    in_size = os.path.getsize(in_path)
    print(f"Downloaded video for YouTube check ({in_size / (1024 * 1024):.2f} MB).")

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
            in_path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = json.loads(probe.stdout).get("streams", [])
    width = streams[0].get("width", 0) if streams else 0
    height = streams[0].get("height", 0) if streams else 0
    print(f"Source video dimensions: {width}x{height}")

    if height > width and width > 0:
        print("Video is already vertical (9:16 compatible); skipping ffmpeg conversion.")
        return in_path, cleanup

    print("Converting video to 1080x1920 vertical (9:16) with blurred background for YouTube Shorts...")
    filter_complex = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,boxblur=20:5[bg];"
        "[0:v]scale=1080:1920:force_original_aspect_ratio=decrease[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            in_path,
            "-filter_complex",
            filter_complex,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            out_path,
        ],
        check=True,
    )
    cleanup.append(out_path)
    out_size = os.path.getsize(out_path)
    print(f"Converted YouTube Short ready: {out_path} ({out_size / (1024 * 1024):.2f} MB).")
    return out_path, cleanup


def upload_youtube_short_direct(local_path: str, meta: dict) -> str:
    """Uploads a local MP4 directly to YouTube via YouTube Data API v3 using OAuth refresh token."""
    if not (YT_CLIENT_ID and YT_CLIENT_SECRET and YT_REFRESH_TOKEN):
        raise RuntimeError(
            "Missing YouTube OAuth secrets (YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN)."
        )

    creds = Credentials(
        token=None,
        refresh_token=YT_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YT_CLIENT_ID,
        client_secret=YT_CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    creds.refresh(Request())

    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)

    body = {
        "snippet": {
            "title": meta["yt_title"],
            "description": meta["yt_description"],
            "tags": meta["yt_tags"],
            "categoryId": "24",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(local_path, mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    while response is None:
        _, response = request.next_chunk()

    video_id = response.get("id")
    if not video_id:
        raise RuntimeError(f"YouTube API did not return a video ID: {response}")
    return video_id


def post_one_video():
    ist = pytz.timezone("Asia/Kolkata")
    print(f"[{datetime.now(ist).strftime('%Y-%m-%d %H:%M:%S IST')}] Starting job...")

    video = get_next_video()
    if not video:
        print("No unposted videos found. Skipping.")
        return

    file_id, file_name = video["id"], video["name"]
    mime_type = video.get("mimeType", "video/mp4")
    print(f"Selected: {file_name} ({file_id})")

    dl_res = run_tool(
        "GOOGLEDRIVE_DOWNLOAD_FILE",
        {"fileId": file_id},
    )
    dl_content = dl_res.get("data", {}).get("downloaded_file_content", {})
    print(f"Drive download keys: {list(dl_content.keys())}")
    s3_url = dl_content.get("s3url")
    s3_key = dl_content.get("s3key")

    if not s3_url and not s3_key:
        raise RuntimeError(f"Download failed for {file_name}: {dl_res}")

    meta = build_metadata(file_name)
    ig_ok = False
    yt_ok = False

    # 1. Publish to Instagram Reels (@artiah_c) — untouched cloud-to-cloud via Composio
    try:
        container_params = {
            "ig_user_id": IG_USER_ID,
            "media_type": "REELS",
            "caption": meta["ig_caption"],
            "share_to_feed": True,
        }
        if s3_url:
            container_params["video_url"] = s3_url
        else:
            container_params["video_file"] = {
                "name": file_name,
                "mimetype": mime_type,
                "s3key": s3_key,
            }

        container_res = run_tool(
            "INSTAGRAM_POST_IG_USER_MEDIA",
            container_params,
        )
        creation_id = container_res.get("data", {}).get("id")
        if not creation_id:
            raise RuntimeError(f"Container creation failed: {container_res}")

        publish_res = run_tool(
            "INSTAGRAM_POST_IG_USER_MEDIA_PUBLISH",
            {
                "ig_user_id": IG_USER_ID,
                "creation_id": creation_id,
                "max_wait_seconds": 120,
                "poll_interval_seconds": 5,
            },
        )
        published_id = publish_res.get("data", {}).get("id")
        if not published_id:
            raise RuntimeError(f"Publish failed: {publish_res}")

        print(f"Published Instagram Reel! Media ID: {published_id}")
        ig_ok = True
    except Exception as e:
        print(f"Instagram upload failed: {e}")

    # 2. Publish to YouTube Shorts (@indianartwrq) — direct YouTube Data API v3 upload
    cleanup_files: list[str] = []
    try:
        if not s3_url:
            raise RuntimeError("No downloadable s3url available for direct YouTube upload.")

        yt_local_path, cleanup_files = prepare_youtube_short_file(s3_url, file_name)
        yt_video_id = upload_youtube_short_direct(yt_local_path, meta)
        print(f"Published YouTube Short! Video ID: {yt_video_id}")
        print(f"YouTube URL: https://www.youtube.com/shorts/{yt_video_id}")
        yt_ok = True
    except Exception as e:
        print(f"YouTube upload failed: {e}")
    finally:
        for path in cleanup_files:
            if os.path.exists(path):
                os.remove(path)

    if ig_ok or yt_ok:
        published_folder_id = get_or_create_published_folder()
        move_file_to_published(file_id, published_folder_id)
        print(f"Moved {file_name} to '{PUBLISHED_FOLDER_NAME}' (IG={ig_ok}, YT={yt_ok}).")
    else:
        raise RuntimeError(f"Both Instagram and YouTube uploads failed for {file_name}.")


if __name__ == "__main__":
    post_one_video()
