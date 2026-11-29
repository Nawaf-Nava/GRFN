# GRFN

**GRFN** is an Arabic-first AI creative workspace by NAWAF. It provides a web interface and a protected API gateway for image and video generation providers.

## Current capabilities

- Arabic RTL responsive web workspace.
- Image generation through the OpenAI Images API.
- Video generation through Replicate predictions, with job polling.
- Health, provider status, and interactive API documentation.
- Owner access key required before any paid generation request.
- Basic per-IP request throttling.
- Provider secrets remain server-side; the browser only holds the owner access key in the active page session.

## Deploy on Render

- Build: `pip install -r requirements.txt`
- Start: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Health check: `/health`

### Required environment variables

| Variable | Purpose |
|---|---|
| `GRFN_ACCESS_TOKEN` | Required owner key, at least 24 characters |
| `OPENAI_API_KEY` | Enables image generation |
| `OPENAI_IMAGE_MODEL` | Optional; defaults to `gpt-image-1` |
| `REPLICATE_API_TOKEN` | Enables Replicate video requests |
| `REPLICATE_VIDEO_MODEL` | Model in `owner/name` format |

Set secrets in Render Dashboard → GRFN → Environment. Do not commit them to GitHub or send them in chat. After setting environment variables, redeploy if Render does not do so automatically.

Generate a long random owner key locally:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Enter that key in the GRFN page when generating. It is not stored in localStorage or sent anywhere except your GRFN server.

## API

- `GET /health`
- `GET /api/status`
- `POST /api/images/generate`
- `POST /api/videos/generate`
- `GET /api/jobs/{job_id}`
- Interactive docs: `/docs`

Generation and job endpoints require the `X-GRFN-Access-Key` header. The in-memory rate limit is per server process and is not a substitute for a shared rate-limit store when scaling horizontally.

## Provider notes

Replicate model input schemas vary. The current video adapter sends `prompt`, `duration`, and `aspect_ratio`; verify that the selected model accepts those exact fields before relying on it. Provider inference and Render hosting may incur separate charges.

## ChatGPT integration

The HTTP API is the foundation, not an automatic ChatGPT tool. A supported custom connector or MCP server plus account-side configuration is still required before ChatGPT can invoke GRFN directly.
