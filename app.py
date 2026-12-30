import os
import shutil
import tempfile
import time
from collections import defaultdict
from urllib.parse import urlparse

import yt_dlp
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

BASE = os.path.dirname(os.path.abspath(__file__))
MAX_BYTES = 100 * 1024 * 1024
LIMIT = 10          # downloads per IP
WINDOW = 3600       # per hour (seconds)

app = FastAPI()
hits = defaultdict(list)

LABELS = {360: "360p", 720: "720p", 1080: "1080p", 1440: "2K (1440p)", 2160: "4K (2160p)"}


class Req(BaseModel):
    url: str
    height: int


def clean_url(raw):
    url = raw.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(400, "Enter a valid http or https link.")
    return url


def size_of(f):
    return f.get("filesize") or f.get("filesize_approx")


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE, "index.html"))


@app.get("/formats")
def formats(url: str):
    url = clean_url(url)
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "noplaylist": True}) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception:
        raise HTTPException(422, "Couldn't read this link. It may be unsupported or private.")

    fmts = info.get("formats") or []
    audio_sizes = [
        size_of(f) or 0 for f in fmts
        if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none")
    ]
    audio_size = max(audio_sizes) if audio_sizes else 0

    best = {}
    for f in fmts:
        h = f.get("height")
        if not h or f.get("vcodec") in (None, "none"):
            continue
        s = size_of(f)
        if s is not None and f.get("acodec") in (None, "none"):
            s += audio_size  # video-only stream: add the audio it will be merged with
        if h not in best or (s or 0) > (best[h]["size"] or 0):
            best[h] = {"height": h, "label": LABELS.get(h, f"{h}p"), "size": s}

    result = sorted(best.values(), key=lambda x: x["height"])
    for r in result:
        r["too_big"] = bool(r["size"] and r["size"] > MAX_BYTES)
    return {
        "title": info.get("title", ""),
        "max_mb": MAX_BYTES // (1024 * 1024),
        "formats": result,
    }


@app.post("/download")
def download(body: Req, request: Request):
    ip = request.client.host
    now = time.time()
    hits[ip] = [t for t in hits[ip] if now - t < WINDOW]
    if len(hits[ip]) >= LIMIT:
        raise HTTPException(429, "Limit reached: 10 downloads per hour.")

    url = clean_url(body.url)
    hits[ip].append(now)

    h = body.height
    tmp = tempfile.mkdtemp()
    opts = {
        "format": f"bv*[height={h}]+ba/b[height={h}]",
        "merge_output_format": "mp4",
        "outtmpl": os.path.join(tmp, "%(title).80s.%(ext)s"),
        "max_filesize": MAX_BYTES,
        "noplaylist": True,
        "quiet": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=True)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(422, "Couldn't download this quality. It may be over 100 MB or unavailable.")

    files = os.listdir(tmp)
    if not files:
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(422, "No video found at this link.")

    path = os.path.join(tmp, files[0])
    if os.path.getsize(path) > MAX_BYTES:
        shutil.rmtree(tmp, ignore_errors=True)
        raise HTTPException(422, "Video is over 100 MB.")

    return FileResponse(
        path,
        filename=files[0],
        background=BackgroundTask(shutil.rmtree, tmp, True),
    )
