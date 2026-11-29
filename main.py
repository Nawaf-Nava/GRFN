import os
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).parent
app = FastAPI(title="GRFN Engine", version="0.1.0", description="GRFN image and video generation gateway")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class ImageRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=4000)
    size: str = "1024x1024"
    quality: str = "medium"


class VideoRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=4000)
    duration: int = Field(default=5, ge=2, le=15)
    aspect_ratio: str = "16:9"


@app.get("/")
async def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "GRFN", "version": app.version}


@app.get("/api/status")
async def status():
    return {
        "service": "GRFN",
        "image_provider": "OpenAI" if os.getenv("OPENAI_API_KEY") else None,
        "video_provider": "Replicate" if os.getenv("REPLICATE_API_TOKEN") and os.getenv("REPLICATE_VIDEO_MODEL") else None,
        "ready": bool(os.getenv("OPENAI_API_KEY") or (os.getenv("REPLICATE_API_TOKEN") and os.getenv("REPLICATE_VIDEO_MODEL"))),
        "note": "Add provider credentials in Render environment variables to enable generation."
    }


@app.post("/api/images/generate")
async def generate_image(body: ImageRequest):
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(503, "Image generation is not configured. Add OPENAI_API_KEY in Render environment variables.")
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
        detail = response.text[:1200]
        raise HTTPException(response.status_code if response.status_code < 500 else 502, detail)
    data = response.json().get("data", [])
    if not data:
        raise HTTPException(502, "The image provider returned no image.")
    item = data[0]
    return {"provider": "OpenAI", "image_base64": item.get("b64_json"), "image_url": item.get("url"), "revised_prompt": item.get("revised_prompt")}


@app.post("/api/videos/generate")
async def generate_video(body: VideoRequest):
    token = os.getenv("REPLICATE_API_TOKEN")
    model = os.getenv("REPLICATE_VIDEO_MODEL")
    if not token or not model:
        raise HTTPException(503, "Video generation is not configured. Add REPLICATE_API_TOKEN and REPLICATE_VIDEO_MODEL in Render environment variables.")
    if "/" not in model:
        raise HTTPException(500, "REPLICATE_VIDEO_MODEL must use owner/model format.")
    owner, name = model.split("/", 1)
    payload: dict[str, Any] = {"input": {"prompt": body.prompt, "duration": body.duration, "aspect_ratio": body.aspect_ratio}}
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
        raise HTTPException(response.status_code if response.status_code < 500 else 502, response.text[:1200])
    return response.json()


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    token = os.getenv("REPLICATE_API_TOKEN")
    if not token:
        raise HTTPException(503, "Video provider is not configured.")
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.get(
            f"https://api.replicate.com/v1/predictions/{job_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
    if response.is_error:
        raise HTTPException(response.status_code if response.status_code < 500 else 502, response.text[:1000])
    return response.json()
