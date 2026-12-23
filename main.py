
import os
import re
import uuid
import shutil
import tempfile
import base64
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import yt_dlp
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

app = FastAPI(title="PROFESSOR'S TOOL ENGINE")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

DOWNLOADS = {}

ALLOWED_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "instagram.com",
    "tiktok.com",
    "facebook.com",
    "fb.watch",
    "fb.com",
    "xhslink.com",
    "xiaohongshu.com",
)

YOUTUBE_COOKIE_FILE = "/tmp/professor-youtube-cookies.txt"


class VideoRequest(BaseModel):
    url: str


class DownloadRequest(BaseModel):
    url: str
    format_id: str


def setup_youtube_cookies(url):
    if platform_name(url) != "YouTube":
        return None

    encoded = os.environ.get(
        "YOUTUBE_COOKIES_BASE64", ""
    ).strip()

    if not encoded:
        return None

    try:
        cookie_data = base64.b64decode(
            encoded,
            validate=True
        ).decode("utf-8")

        if (
            "Netscape HTTP Cookie File" not in cookie_data
            and "HTTP Cookie File" not in cookie_data
        ):
            raise ValueError("Invalid cookie file.")

        with open(
            YOUTUBE_COOKIE_FILE,
            "w",
            encoding="utf-8"
        ) as file:
            file.write(cookie_data)

        os.chmod(YOUTUBE_COOKIE_FILE, 0o600)

        return YOUTUBE_COOKIE_FILE

    except Exception:
        raise Exception(
            "YouTube cookies are invalid. "
            "Check Render environment."
        )


def normalize_url(value):
    value = value.strip()

    if not value:
        return ""

    if not re.match(
        r"^https?://",
        value,
        re.IGNORECASE
    ):
        value = "https://" + value

    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()

    # Resolve RedNote short links
    if (
        host == "xhslink.com"
        or host.endswith(".xhslink.com")
    ):
        try:
            request = Request(
                value,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Linux; Android 14) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Mobile Safari/537.36"
                    )
                }
            )

            with urlopen(
                request,
                timeout=20
            ) as response:
                value = response.geturl()

        except Exception:
            # yt-dlp may still resolve the original link
            pass

    return value


def validate_url(value):
    try:
        parsed = urlparse(value.strip())
        host = (parsed.hostname or "").lower()

        return (
            parsed.scheme in ("https", "http")
            and any(
                host == domain
                or host.endswith("." + domain)
                for domain in ALLOWED_DOMAINS
            )
        )

    except Exception:
        return False


def platform_name(url):
    host = (
        urlparse(url).hostname or ""
    ).lower()

    if (
        "youtube.com" in host
        or host == "youtu.be"
    ):
        return "YouTube"

    if "instagram.com" in host:
        return "Instagram"

    if "tiktok.com" in host:
        return "TikTok"

    if (
        "facebook.com" in host
        or host.endswith(".fb.watch")
        or host == "fb.watch"
        or host == "fb.com"
        or host.endswith(".fb.com")
    ):
        return "Facebook"

    if (
        "xiaohongshu.com" in host
        or "xhslink.com" in host
    ):
        return "RedNote"

    return "Unknown"


def get_video_info(url):
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 3,
        "extractor_retries": 3,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            )
        },
    }

    cookie_file = setup_youtube_cookies(url)

    if cookie_file:
        options["cookiefile"] = cookie_file

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(
            url,
            download=False
        )

    formats = []

    for item in info.get("formats", []):
        if item.get("vcodec") == "none":
            continue

        format_id = item.get("format_id")

        if not format_id:
            continue

        height = item.get("height")

        quality = (
            f"{height}p"
            if height
            else item.get("format_note", "Available")
        )

        size = (
            item.get("filesize")
            or item.get("filesize_approx")
        )

        if item.get("acodec") == "none":
            download_format = (
                f"{format_id}+bestaudio/best"
            )
        else:
            download_format = str(format_id)

        formats.append({
            "format_id": download_format,
            "quality": str(quality),
            "ext": "mp4",
            "filesize_str": (
                f"{size / 1048576:.1f} MB"
                if size else "Unknown"
            ),
            "media_type": "video"
        })

    unique = {}

    for item in formats:
        unique[item["format_id"]] = item

    formats = list(unique.values())

    if not formats:
        raise Exception(
            "No downloadable video formats found."
        )

    return {
        "title": info.get("title", "Video"),
        "thumbnail": info.get("thumbnail", ""),
        "platform": platform_name(url),
        "uploader": info.get("uploader", ""),
        "duration_str": str(
            info.get("duration_string", "")
        ),
        "formats": formats
    }


def download_video(url, format_id, folder):
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": format_id,
        "merge_output_format": "mp4",
        "outtmpl": os.path.join(
            folder,
            "%(title).120B.%(ext)s"
        ),
        "socket_timeout": 40,
        "retries": 3,
        "fragment_retries": 3,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            )
        },
    }

    cookie_file = setup_youtube_cookies(url)

    if cookie_file:
        options["cookiefile"] = cookie_file

    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])

    files = [
        item
        for item in Path(folder).iterdir()
        if item.is_file()
        and item.suffix.lower() in (
            ".mp4",
            ".mkv",
            ".webm",
            ".mov"
        )
    ]

    if not files:
        raise Exception(
            "Video file was not created."
        )

    return max(
        files,
        key=lambda item: item.stat().st_size
    )


@app.get("/")
def home():
    return {
        "success": True,
        "message": "PROFESSOR'S TOOL Engine is running!"
    }


@app.get("/api/health")
def health():
    return {
        "success": True,
        "engine": "PROFESSOR'S TOOL",
        "status": "online"
    }


@app.post("/dl/info")
async def video_info(data: VideoRequest):
    url = normalize_url(data.url)

    if not validate_url(url):
        raise HTTPException(
            status_code=400,
            detail="Unsupported or invalid video URL."
        )

    try:
        result = await run_in_threadpool(
            get_video_info,
            url
        )

        return {
            "success": True,
            **result
        }

    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail=str(error)[:500]
        )


@app.post("/dl/download")
async def video_download(data: DownloadRequest):
    url = normalize_url(data.url)
    format_id = data.format_id.strip()

    if not validate_url(url):
        raise HTTPException(
            status_code=400,
            detail="Invalid video URL."
        )

    if (
        not format_id
        or len(format_id) > 150
        or not re.fullmatch(
            r"[A-Za-z0-9._+/-]+",
            format_id
        )
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid format selection."
        )

    folder = tempfile.mkdtemp(
        prefix="professor_"
    )

    try:
        file_path = await run_in_threadpool(
            download_video,
            url,
            format_id,
            folder
        )

        token = uuid.uuid4().hex

        DOWNLOADS[token] = {
            "path": str(file_path),
            "folder": folder
        }

        size = file_path.stat().st_size

        hostname = os.environ.get(
            "RENDER_EXTERNAL_HOSTNAME",
            "localhost"
        )

        return {
            "success": True,
            "file_url": (
                "https://"
                + hostname
                + "/files/"
                + token
            ),
            "filename": file_path.name,
            "size": size,
            "size_str": (
                f"{size / 1048576:.1f} MB"
            )
        }

    except Exception as error:
        shutil.rmtree(
            folder,
            ignore_errors=True
        )

        raise HTTPException(
            status_code=502,
            detail=str(error)[:500]
        )


@app.get("/files/{token}")
def get_file(token: str):
    item = DOWNLOADS.pop(token, None)

    if not item:
        raise HTTPException(
            status_code=404,
            detail="Download expired or not found."
        )

    file_path = item["path"]
    folder = item["folder"]

    if not os.path.isfile(file_path):
        shutil.rmtree(
            folder,
            ignore_errors=True
        )

        raise HTTPException(
            status_code=404,
            detail="File not found."
        )

    return FileResponse(
        file_path,
        filename=os.path.basename(file_path),
        media_type="video/mp4",
        background=BackgroundTask(
            shutil.rmtree,
            folder,
            ignore_errors=True
        )
    )
    
