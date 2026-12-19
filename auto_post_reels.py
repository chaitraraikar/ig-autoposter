import os
from datetime import datetime
import pytz
from composio import Composio

COMPOSIO_API_KEY = os.environ["COMPOSIO_API_KEY"]
SOURCE_FOLDER_ID = os.getenv("DRIVE_FOLDER_ID", "0AEu19S3lGTQPUk9PVA")
IG_USER_ID = os.getenv("IG_USER_ID", "29455266274094650")
DRIVE_USER_ID = os.getenv("DRIVE_USER_ID", "default")
IG_USER_ID_COMPOSIO = os.getenv("IG_USER_ID_COMPOSIO", "default")
PUBLISHED_FOLDER_NAME = "Published"

# Initialize the current Composio client
composio = Composio(api_key=COMPOSIO_API_KEY)


def print_active_connected_accounts():
    """Temporary debug check to print exact connected account user IDs in this API key's project."""
    print("Listing active connected accounts in this Composio project...")
    try:
        accounts = composio.connected_accounts.list(statuses=["ACTIVE"])
        items = getattr(accounts, "items", []) or []
        if not items:
            print("NO ACTIVE CONNECTED ACCOUNTS FOUND in this project!")
        for acc in items:
            toolkit_slug = getattr(getattr(acc, "toolkit", None), "slug", "unknown")
            user_id = getattr(acc, "user_id", None)
            acc_id = getattr(acc, "id", None)
            print(f"FOUND -> toolkit={toolkit_slug}, user_id={user_id}, id={acc_id}")
    except Exception as e:
        print(f"Could not list connected accounts: {e}")


def run_tool(slug: str, arguments: dict) -> dict:
    """Routes Google Drive and Instagram calls to their respective Composio User IDs."""
    user_id = DRIVE_USER_ID if slug.startswith("GOOGLEDRIVE_") else IG_USER_ID_COMPOSIO
    res = composio.tools.execute(
        slug=slug,
        arguments=arguments,
        user_id=user_id,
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
    return (
        f"{clean_title} ✨\n\n"
        f"Follow @artiah_c for more stories and art!\n\n"
        f"#ArtiahC #IndianArt #Storytelling #ReelsIndia #Heritage"
    )


def move_file_to_published(file_id: str, published_folder_id: str):
    run_tool(
        "GOOGLEDRIVE_UPDATE_FILE",
        {
            "fileId": file_id,
            "addParents": published_folder_id,
            "removeParents": SOURCE_FOLDER_ID,
        },
    )


def post_one_video():
    ist = pytz.timezone("Asia/Kolkata")
    print(f"[{datetime.now(ist).strftime('%Y-%m-%d %H:%M:%S IST')}] Starting job...")

    print_active_connected_accounts()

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

    container_params = {
        "ig_user_id": IG_USER_ID,
        "media_type": "REELS",
        "caption": build_caption(file_name),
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
