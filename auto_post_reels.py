import hashlib
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import urlparse
import pytz
from composio import Composio

COMPOSIO_API_KEY = os.environ["COMPOSIO_API_KEY"]
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
SOURCE_FOLDER_ID = os.getenv("DRIVE_FOLDER_ID", "1mEYFqrq18OvMLZTtiG0K2bdz06WBStBN")
IG_USER_ID = os.getenv("IG_USER_ID", "29455266274094650")

COMPOSIO_USER_ID = "pg-test-d665fafa-830d-43fe-a613-35a6d65989c0"
DRIVE_CONNECTED_ACCOUNT_ID = "ca_1MOnQOO1itBC"
IG_CONNECTED_ACCOUNT_ID = "ca_dZSI29d1CgqX"
YT_CONNECTED_ACCOUNT_ID = "ca_SuaVDi5Q5QhP"
PUBLISHED_FOLDER_NAME = "Published"

# Initialize the current Composio client
composio = Composio(api_key=COMPOSIO_API_KEY)


def run_tool(slug: str, arguments: dict) -> dict:
    """Routes Google Drive, Instagram, and YouTube calls to their respective connected accounts."""
    if slug.startswith("GOOGLEDRIVE_"):
        connected_account_id = DRIVE_CONNECTED_ACCOUNT_ID
    elif slug.startswith("YOUTUBE_"):
        connected_account_id = YT_CONNECTED_ACCOUNT_ID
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


def resolve_cloud_s3key(s3_url: str | None, s3_key: str | None) -> str:
    """Returns a cloud s3key without writing anything to disk."""
    if s3_key:
        print(f"Using s3key from Drive download: {s3_key}")
        return s3_key

    if s3_url:
        parsed_path = urlparse(s3_url).path.lstrip("/")
        if parsed_path:
            print(f"Derived s3key from s3url path: {parsed_path}")
            return parsed_path

    raise RuntimeError("No cloud s3key available from Google Drive download response.")


def build_video_file_payload(local_path: str, file_name: str, mime_type: str = "video/mp4"):
    """Wraps a local MP4 path into a valid FileUploadable or dict accepted by Composio."""
    try:
        from composio.core.models._files import FileUploadable

        return FileUploadable.from_path(
            file=local_path,
            tool="YOUTUBE_MULTIPART_UPLOAD_VIDEO",
            toolkit="youtube",
        )
    except Exception as e:
        print(f"FileUploadable.from_path unavailable ({e}); trying Composio client file upload...")

    # Fallback: upload via Composio's presigned file API with required md5 checksum
    client = getattr(composio, "client", None)
    if client is not None and hasattr(client, "files"):
        with open(local_path, "rb") as f:
            data = f.read()
        md5_hex = hashlib.md5(data).hexdigest()

        upload_res = client.files.create_presigned_url(
            filename=os.path.basename(local_path),
            mimetype=mime_type,
            md5=md5_hex,
            tool_slug="YOUTUBE_MULTIPART_UPLOAD_VIDEO",
            toolkit_slug="youtube",
        )
        presigned_url = getattr(upload_res, "new_presigned_url", None) or (
            upload_res.get("new_presigned_url") if isinstance(upload_res, dict) else None
        )
        key = getattr(upload_res, "key", None) or (
            upload_res.get("key") if isinstance(upload_res, dict) else None
        )
        if presigned_url and key:
            req = urllib.request.Request(
                presigned_url,
                data=data,
                headers={"Content-Type": mime_type},
                method="PUT",
            )
            with urllib.request.urlopen(req, timeout=120):
                pass
            print(f"Uploaded converted YouTube Short to Composio storage: {key}")
            return {
                "name": file_name,
                "mimetype": mime_type,
                "s3key": key,
            }

    raise RuntimeError(
        "Unable to construct a FileUploadable or upload converted video to Composio storage."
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

    # 1. Publish to Instagram Reels (@artiah_c) — untouched cloud-to-cloud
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

    # 2. Publish to YouTube Shorts (@indianartwrq) — auto-converted to 9:16 if needed
    cleanup_files: list[str] = []
    try:
        if s3_url:
            yt_local_path, cleanup_files = prepare_youtube_short_file(s3_url, file_name)
            yt_video_arg = build_video_file_payload(
                yt_local_path,
                os.path.basename(yt_local_path),
                "video/mp4",
            )
        else:
            resolved_key = resolve_cloud_s3key(s3_url, s3_key)
            yt_video_arg = {
                "name": file_name,
                "mimetype": mime_type,
                "s3key": resolved_key,
            }

        yt_res = run_tool(
            "YOUTUBE_MULTIPART_UPLOAD_VIDEO",
            {
                "title": meta["yt_title"],
                "description": meta["yt_description"],
                "tags": meta["yt_tags"],
                "categoryId": "24",
                "privacyStatus": "public",
                "videoFile": yt_video_arg,
            },
        )
        print(f"YouTube raw response: {json.dumps(yt_res, default=str)[:1500]}")
        yt_data = yt_res.get("data", {}) if isinstance(yt_res, dict) else {}
        yt_video_id = (
            (yt_data.get("response_data", {}) or {}).get("id")
            or yt_data.get("id")
            or (yt_data.get("video", {}) or {}).get("id")
        )
        if not yt_res.get("successful", False) or not yt_video_id:
            raise RuntimeError(f"YouTube upload did not return a valid video ID: {yt_res}")

        print(f"Published YouTube Short! Video ID: {yt_video_id}")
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
