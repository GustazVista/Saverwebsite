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


class Req(BaseModel):
    url: str


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE, "index.html"))


@app.post("/download")
def download(body: Req, request: Request):
    ip = request.client.host
    now = time.time()
    hits[ip] = [t for t in hits[ip] if now - t < WINDOW]
    if len(hits[ip]) >= LIMIT:
        raise HTTPException(429, "Limit reached: 10 downloads per hour.")

    url = body.url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(400, "Enter a valid http or https link.")
    hits[ip].append(now)

    tmp = tempfile.mkdtemp()
    opts = {
        "format": "bv*+ba/b",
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
        raise HTTPException(422, "Couldn't download this link. It may be unsupported, private, or over 100 MB.")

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
