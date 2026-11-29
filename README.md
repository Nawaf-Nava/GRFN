# GRFN

**GRFN** is an Arabic-first AI creative workspace by NAWAF. It combines an in-browser graphics editor with a protected image/video generation gateway and an MCP endpoint.

## Features

- Arabic RTL workspace with responsive layout.
- Graphics editor with Instagram square, Story/Reel, YouTube thumbnail and landscape presets.
- Add text, rectangles, circles, background colors and uploaded PNG/JPEG/WebP assets.
- Export artwork as PNG directly in the browser.
- Send AI-generated images into the graphics editor.
- Image generation through OpenAI Images API.
- Video generation through Replicate predictions and job polling.
- Protected generation endpoints and basic per-process rate limiting.
- Remote MCP tools for ChatGPT-compatible clients.

## Render deployment

- Build: `pip install -r requirements.txt`
- Start: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Health check: `/health`

### Environment variables

| Variable | Purpose |
|---|---|
| `GRFN_ACCESS_TOKEN` | Owner key for the web generation API; at least 24 characters |
| `GRFN_MCP_BEARER_TOKEN` | Optional separate Bearer token for MCP; defaults to `GRFN_ACCESS_TOKEN` |
| `OPENAI_API_KEY` | Enables image generation |
| `OPENAI_IMAGE_MODEL` | Optional; defaults to `gpt-image-1` |
| `REPLICATE_API_TOKEN` | Enables video generation |
| `REPLICATE_VIDEO_MODEL` | Replicate model in `owner/name` format |
| `PUBLIC_BASE_URL` | Optional public base URL for generated image links |

Generate an owner token locally:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Add secrets in Render Dashboard → GRFN → Environment. Do not commit secrets or send them in chat. Enter the owner key in the GRFN page to use the web generation API.

## MCP integration

MCP endpoint:
```
https://grfn.onrender.com/mcp
```

Tools exposed:
- `grfn_status`
- `grfn_generate_image`
- `grfn_start_video`
- `grfn_check_video_job`

The MCP endpoint requires HTTP Bearer authentication. Configure ChatGPT's custom MCP connection with the token stored in `GRFN_MCP_BEARER_TOKEN` (or `GRFN_ACCESS_TOKEN` when the separate token is unset). Never put the token in source control.

ChatGPT custom MCP availability depends on the user's plan and workspace permissions. The current help documentation describes full custom MCP connections for Business and Enterprise/Edu, and read/fetch-only access for Pro. Free accounts may not be eligible to connect a custom MCP server.

## Important provider limitations

Replicate model input schemas differ. GRFN currently sends `prompt`, `duration`, and `aspect_ratio`; verify the selected model accepts those fields before using it. Image files generated through the MCP tool are temporarily stored under the service's ephemeral filesystem and may disappear after a restart. The browser graphics editor runs locally in the page and exports PNG without a paid design API.

Provider inference and hosting can incur separate costs. The in-memory rate limit is per process, not a distributed quota manager.
