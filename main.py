import base64
import contextlib
import hmac
import uuid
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
from starlette.responses import JSONResponse
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).parent
mcp_server = FastMCP(
    "GRFN Creative Studio",
    instructions="Create images and videos through the user's GRFN creative engine. Use status first, then image or video tools. Video model parameters depend on the configured provider model.",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
)

@contextlib.asynccontextmanager
async def lifespan(app):
    async with mcp_server.session_manager.run():
        yield

app = FastAPI(
    title="GRFN Engine",
    version="0.3.0",
    description="GRFN image, video, graphics and MCP creative gateway",
    docs_url="/docs",
    lifespan=lifespan,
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



GENERATED_DIR = Path("/tmp/grfn_generated")
GENERATED_DIR.mkdir(parents=True, exist_ok=True)


class MCPBearerGuard:
    """Require a configured bearer token before accepting MCP traffic."""
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers", []))
            auth = headers.get(b"authorization", b"").decode("latin-1")
            expected = os.getenv("GRFN_MCP_BEARER_TOKEN") or os.getenv("GRFN_ACCESS_TOKEN", "")
            if len(expected) < 24 or not hmac.compare_digest(auth, f"Bearer {expected}"):
                response = JSONResponse({"error": "Valid MCP bearer authentication is required."}, status_code=401)
                await response(scope, receive, send)
                return
        await self.inner(scope, receive, send)


def consume_rate_limit(bucket_name: str):
    now = time.monotonic()
    bucket = _REQUESTS[bucket_name]
    while bucket and now - bucket[0] > RATE_WINDOW:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT:
        raise ValueError("Rate limit reached. Wait one minute before trying again.")
    bucket.append(now)


@mcp_server.tool()
async def grfn_status() -> dict:
    """Check GRFN service status and which image/video providers are configured."""
    return {
        "service": "GRFN",
        "version": app.version,
        "image_ready": bool(os.getenv("OPENAI_API_KEY")),
        "video_ready": bool(os.getenv("REPLICATE_API_TOKEN") and os.getenv("REPLICATE_VIDEO_MODEL")),
    }


@mcp_server.tool()
async def grfn_generate_image(
    prompt: str,
    size: Literal["1024x1024", "1536x1024", "1024x1536"] = "1024x1024",
    quality: Literal["low", "medium", "high"] = "medium",
) -> dict:
    """Generate one image through GRFN and return a temporary image URL."""
    if len(prompt.strip()) < 3 or len(prompt) > 4000:
        raise ValueError("Prompt must contain 3 to 4000 characters.")
    consume_rate_limit("mcp-image")
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("Image provider is not configured on GRFN.")
    payload = {
        "model": os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1"),
        "prompt": prompt,
        "size": size,
        "quality": quality,
        "n": 1,
    }
    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(
            "https://api.openai.com/v1/images/generations",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
    if response.is_error:
        raise ValueError(f"Image provider returned HTTP {response.status_code}. Check provider configuration and account limits.")
    items = response.json().get("data", [])
    if not items or not items[0].get("b64_json"):
        raise ValueError("The image provider returned no base64 image.")
    filename = f"{uuid.uuid4().hex}.png"
    (GENERATED_DIR / filename).write_bytes(base64.b64decode(items[0]["b64_json"]))
    base = os.getenv("PUBLIC_BASE_URL", "https://grfn.onrender.com").rstrip("/")
    return {
        "status": "succeeded",
        "image_url": f"{base}/generated/{filename}",
        "revised_prompt": items[0].get("revised_prompt"),
        "expires": "Temporary storage; the file may disappear after a service restart.",
    }


@mcp_server.tool()
async def grfn_start_video(
    prompt: str,
    duration: int = 5,
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9",
) -> dict:
    """Start a video generation job on the configured Replicate model."""
    if len(prompt.strip()) < 3 or len(prompt) > 4000:
        raise ValueError("Prompt must contain 3 to 4000 characters.")
    if duration < 2 or duration > 15:
        raise ValueError("Duration must be between 2 and 15 seconds.")
    consume_rate_limit("mcp-video")
    token = os.getenv("REPLICATE_API_TOKEN")
    model = os.getenv("REPLICATE_VIDEO_MODEL", "")
    if not token or "/" not in model:
        raise ValueError("Video provider or model is not configured on GRFN.")
    owner, name = model.split("/", 1)
    async with httpx.AsyncClient(timeout=90) as client:
        response = await client.post(
            f"https://api.replicate.com/v1/models/{owner}/{name}/predictions",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"input": {"prompt": prompt, "duration": duration, "aspect_ratio": aspect_ratio}},
        )
    if response.is_error:
        raise ValueError(f"Video provider returned HTTP {response.status_code}. Verify the selected model's input schema.")
    data = response.json()
    return {"id": data.get("id"), "status": data.get("status"), "message": "Use grfn_check_video_job with this id to retrieve the result."}


@mcp_server.tool()
async def grfn_check_video_job(job_id: str) -> dict:
    """Check a video job created through GRFN and return its current status and output URL when ready."""
    if not job_id or len(job_id) > 128 or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in job_id):
        raise ValueError("Invalid job ID.")
    token = os.getenv("REPLICATE_API_TOKEN")
    if not token:
        raise ValueError("Video provider is not configured on GRFN.")
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.get(
            f"https://api.replicate.com/v1/predictions/{job_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
    if response.is_error:
        raise ValueError(f"Video status lookup returned HTTP {response.status_code}.")
    data = response.json()
    return {"id": data.get("id"), "status": data.get("status"), "output": data.get("output"), "error": data.get("error")}


@app.get("/generated/{filename}")
async def generated_file(filename: str):
    if not filename.endswith(".png") or Path(filename).name != filename:
        raise HTTPException(404, "Image not found.")
    path = GENERATED_DIR / filename
    if not path.is_file():
        raise HTTPException(404, "Image expired or not found.")
    return FileResponse(path, media_type="image/png")


app.mount("/mcp", MCPBearerGuard(mcp_server.streamable_http_app()))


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
        "mcp_endpoint": "/mcp",
        "mcp_available": access_ready,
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
