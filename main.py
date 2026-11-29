import hmac
import os
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).parent
app = FastAPI(
    title="GRFN Engine",
    version="0.2.0",
    description="GRFN image and video generation gateway",
    docs_url="/docs",
)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

# Lightweight per-process abuse protection. Use a shared store before scaling to
# multiple instances; this is intentionally not presented as distributed limiting.
_REQUESTS: dict[str, deque[float]] = defaultdict(deque)
RATE_LIMIT = 8
RATE_WINDOW = 60


class ImageRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=4000)
    size: Literal["1024x1024", "1536x1024", "1024x1536"] = "1024x1024"
    quality: Literal["low", "medium", "high"] = "medium"


class VideoRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=4000)
    duration: int = Field(default=5, ge=2, le=15)
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"


def require_owner(
    request: Request,
    access_key: str | None = Header(default=None, alias="X-GRFN-Access-Key"),
) -> str:
    expected = os.getenv("GRFN_ACCESS_TOKEN", "")
    if len(expected) < 24:
        raise HTTPException(
            503,
            "Owner access is not configured. Set a long GRFN_ACCESS_TOKEN in Render before enabling generation.",
        )
    if not access_key or not hmac.compare_digest(access_key, expected):
        raise HTTPException(401, "Access key is missing or invalid.")
    client_ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    bucket = _REQUESTS[client_ip]
    while bucket and now - bucket[0] > RATE_WINDOW:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT:
        raise HTTPException(429, "Too many generation requests. Wait one minute and try again.")
    bucket.append(now)
    return expected


@app.get("/")
async def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "GRFN", "version": app.version}


@app.get("/api/status")
async def status():
    image_ready = bool(os.getenv("OPENAI_API_KEY"))
    video_ready = bool(os.getenv("REPLICATE_API_TOKEN") and os.getenv("REPLICATE_VIDEO_MODEL"))
    access_ready = len(os.getenv("GRFN_ACCESS_TOKEN", "")) >= 24
    return {
        "service": "GRFN",
        "version": app.version,
        "image_provider": "OpenAI" if image_ready else None,
        "video_provider": "Replicate" if video_ready else None,
        "access_protected": access_ready,
        "ready": access_ready and (image_ready or video_ready),
        "note": "Configure GRFN_ACCESS_TOKEN and provider credentials in Render environment variables.",
    }


@app.post("/api/images/generate")
async def generate_image(body: ImageRequest, request: Request, _: str = Header(default="", alias="X-GRFN-Access-Key")):
    # Authenticate before making any paid upstream request.
    require_owner(request, _)
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(503, "Image generation is not configured. Add OPENAI_API_KEY in Render.")
    payload = {
        "model": os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1"),
        "prompt": body.prompt,
        "size": body.size,
        "quality": body.quality,
        "n": 1,
    }
    async with httpx.AsyncClient(timeout=180) as client:
        try:
            response = await client.post(
                "https://api.openai.com/v1/images/generations",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"Image provider connection failed: {exc.__class__.__name__}")
    if response.is_error:
        raise HTTPException(502, f"Image provider rejected the request (HTTP {response.status_code}). Check provider settings and account limits.")
    data = response.json().get("data", [])
    if not data:
        raise HTTPException(502, "The image provider returned no image.")
    item = data[0]
    return {
        "provider": "OpenAI",
        "image_base64": item.get("b64_json"),
        "image_url": item.get("url"),
        "revised_prompt": item.get("revised_prompt"),
    }


@app.post("/api/videos/generate")
async def generate_video(body: VideoRequest, request: Request, access_key: str | None = Header(default=None, alias="X-GRFN-Access-Key")):
    require_owner(request, access_key)
    token = os.getenv("REPLICATE_API_TOKEN")
    model = os.getenv("REPLICATE_VIDEO_MODEL")
    if not token or not model:
        raise HTTPException(503, "Video generation is not configured. Add REPLICATE_API_TOKEN and REPLICATE_VIDEO_MODEL in Render.")
    if "/" not in model or len(model.split("/", 1)[0]) == 0 or len(model.split("/", 1)[1]) == 0:
        raise HTTPException(500, "REPLICATE_VIDEO_MODEL must use owner/model format.")
    owner, name = model.split("/", 1)
    payload: dict[str, Any] = {
        "input": {
            "prompt": body.prompt,
            "duration": body.duration,
            "aspect_ratio": body.aspect_ratio,
        }
    }
    async with httpx.AsyncClient(timeout=90) as client:
        try:
            response = await client.post(
                f"https://api.replicate.com/v1/models/{owner}/{name}/predictions",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"Video provider connection failed: {exc.__class__.__name__}")
    if response.is_error:
        raise HTTPException(502, f"Video provider rejected the request (HTTP {response.status_code}). Verify the selected model's input schema.")
    return response.json()


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str, request: Request, access_key: str | None = Header(default=None, alias="X-GRFN-Access-Key")):
    require_owner(request, access_key)
    if not job_id or len(job_id) > 128 or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in job_id):
        raise HTTPException(400, "Invalid job ID.")
    token = os.getenv("REPLICATE_API_TOKEN")
    if not token:
        raise HTTPException(503, "Video provider is not configured.")
    async with httpx.AsyncClient(timeout=45) as client:
        try:
            response = await client.get(
                f"https://api.replicate.com/v1/predictions/{job_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"Video provider connection failed: {exc.__class__.__name__}")
    if response.is_error:
        raise HTTPException(502, f"Video provider status lookup failed (HTTP {response.status_code}).")
    return response.json()
