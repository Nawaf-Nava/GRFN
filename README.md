# GRFN

**GRFN** is an Arabic-first AI creative workspace by NAWAF. It provides a web interface and API gateway for image and video generation providers.

## Current capabilities

- Arabic RTL web interface for image and video generation.
- Image generation through the OpenAI Images API.
- Video generation through Replicate model predictions.
- Job status polling for video tasks.
- Health and provider status endpoints.
- Provider secrets stay on the server, never in browser storage.

## Deploy on Render

Create a Python Web Service connected to this repository:

- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Health check path: `/health`

Set environment variables in Render:

| Variable | Purpose |
|---|---|
| `OPENAI_API_KEY` | Enables image generation |
| `OPENAI_IMAGE_MODEL` | Optional; defaults to `gpt-image-1` |
| `REPLICATE_API_TOKEN` | Enables video provider access |
| `REPLICATE_VIDEO_MODEL` | Replicate model in `owner/name` format |

Provider usage may incur charges. Render hosting does not include model inference or generation credits.

## API

- `GET /health`
- `GET /api/status`
- `POST /api/images/generate`
- `POST /api/videos/generate`
- `GET /api/jobs/{job_id}`

Interactive API docs: `/docs`

## ChatGPT integration

This service exposes ordinary HTTP API endpoints. Making it callable as a custom tool inside ChatGPT requires a separate supported connector or MCP integration and account-side configuration. Deploying this app alone does not automatically add tools to a ChatGPT conversation.
