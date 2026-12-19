import json
import os
import urllib.request
from datetime import datetime
import pytz
from composio import Composio

COMPOSIO_API_KEY = os.environ["COMPOSIO_API_KEY"]
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
SOURCE_FOLDER_ID = os.getenv("DRIVE_FOLDER_ID", "0AEu19S3lGTQPUk9PVA")
IG_USER_ID = os.getenv("IG_USER_ID", "29455266274094650")

COMPOSIO_USER_ID = "pg-test-d665fafa-830d-43fe-a613-35a6d65989c0"
DRIVE_CONNECTED_ACCOUNT_ID = "ca_1MOnQOO1itBC"
IG_CONNECTED_ACCOUNT_ID = "ca_dZSI29d1CgqX"
PUBLISHED_FOLDER_NAME = "Published"

# Initialize the current Composio client
composio = Composio(api_key=COMPOSIO_API_KEY)


def run_tool(slug: str, arguments: dict) -> dict:
    """Routes Google Drive and Instagram calls to their respective connected accounts."""
    connected_account_id = (
        DRIVE_CONNECTED_ACCOUNT_ID
        if slug.startswith("GOOGLEDRIVE_")
        else IG_CONNECTED_ACCOUNT_ID
    )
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


def build_caption(filename: str) -> str:
    clean_title = os.path.splitext(filename)[0].replace("_", " ").replace("-", " ").strip()
    fallback_caption = (
        f"{clean_title} ✨\n\n"
        f"Follow @artiah_c for more stories and art!\n\n"
        f"#ArtiahC #IndianArt #Storytelling #ReelsIndia #Heritage"
    )

    if not GEMINI_API_KEY:
        print("GEMINI_API_KEY not set; using default caption template.")
        return fallback_caption

    prompt = (
        f"Write a short, engaging Instagram Reel caption for the video titled '{clean_title}' "
        f"for the account @artiah_c (Indian art, heritage, and storytelling). "
        f"Include a catchy opening hook (1 line), a brief intriguing description (1-2 lines), "
        f"a natural call-to-action mentioning @artiah_c, and 8-12 relevant hashtags on the last line. "
        f"Return only the ready-to-post caption text with no quotes or markdown."
    )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    )
    payload = json.dumps(
        {"contents": [{"parts": [{"text": prompt}]}]}
    ).encode("utf-8")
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
        if text:
            print("Generated caption using Gemini API.")
            return text
    except Exception as e:
        print(f"Gemini caption generation failed ({e}); using fallback caption.")

    return fallback_caption


def move_file_to_published(file_id: str, published_folder_id: str):
    run_tool(
        "GOOGLEDRIVE_MOVE_FILE",
        {
            "file_id": file_id,
            "add_parents": published_folder_id,
            "remove_parents": SOURCE_FOLDER_ID,
        },
    )


def post_one_video():
    ist = pytz.timezone("Asia/Kolkata")
    print(f"[{datetime.now(ist).strftime('%Y-%m-%d %H:%M:%S IST')}] Starting job...")

    video = get_next_video()
    if not video:
        print("No unposted videos found. Skipping.")
        return

    file_id, file_name = video["id"], video["name"]
    print(f"Selected: {file_name} ({file_id})")

    dl_res = run_tool(
        "GOOGLEDRIVE_DOWNLOAD_FILE",
        {"fileId": file_id},
    )
    dl_content = dl_res.get("data", {}).get("downloaded_file_content", {})
    s3_url = dl_content.get("s3url")
    s3_key = dl_content.get("s3key")

    if not s3_url and not s3_key:
        raise RuntimeError(f"Download failed for {file_name}: {dl_res}")

    caption = build_caption(file_name)
    container_params = {
        "ig_user_id": IG_USER_ID,
        "media_type": "REELS",
        "caption": caption,
        "share_to_feed": True,
    }
    if s3_url:
        container_params["video_url"] = s3_url
    else:
        container_params["video_file"] = {
            "name": file_name,
            "mimetype": video.get("mimeType", "video/mp4"),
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

    print(f"Published Reel! Media ID: {published_id}")

    published_folder_id = get_or_create_published_folder()
    move_file_to_published(file_id, published_folder_id)
    print(f"Moved {file_name} to '{PUBLISHED_FOLDER_NAME}'.")


if __name__ == "__main__":
    post_one_video()
