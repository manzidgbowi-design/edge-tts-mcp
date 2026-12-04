# edge-tts-mcp

This is a Text-to-Speech (TTS) service based on Model Context Protocol (MCP), using Microsoft Edge TTS engine.

## Features

This service provides two main tools:

1. `list_voice(locale="", gender="")`: Get available voices, optionally filtered by locale prefix (e.g. `fr` or `fr-FR`) and gender (`Male`/`Female`)
2. `tts(text, voice, srt_enable=False, rate="+0%", volume="+0%", pitch="+0Hz")`: Convert text to speech and return generated audio file and subtitle file paths

## Requirements

- Python >= 3.11
- Internet connection (for accessing Microsoft Edge TTS service)

**Note: TTS service uses Microsoft TTS engine, poor network connectivity will affect service calls.**

## Installation

**Runtime environment requires [Python](https://python.org) and [UV](https://docs.astral.sh/uv/getting-started/installation/) to be installed first**

Add the following content to the MCP configuration:


```json
{
    "mcpServers": {
        "edge-tts-mcp": {
            "command": "uvx",
            "args": [
                "edge_tts_mcp"
            ]
        }
    }
}
```

## Configuration

| Environment variable | Default | Purpose |
|---|---|---|
| `EDGE_TTS_OUTPUT_DIR` | `~/edge-tts-output` | Folder where `.mp3` and `.srt` files are written |
| `HTTPS_PROXY` | none | Proxy used for the connection to Microsoft's service |
| `PORT` | none | When set, serve over HTTP (remote mode) instead of stdio |
| `MCP_SECRET` | none | Remote mode: the MCP address becomes `/<MCP_SECRET>/mcp` |
| `PUBLIC_URL` | `RENDER_EXTERNAL_URL` | Remote mode: public address used in audio links |
| `EDGE_TTS_KEEP_SECONDS` | `3600` | Remote mode: how long generated files are kept |

Example with a custom output folder:

```json
{
    "mcpServers": {
        "edge-tts-mcp": {
            "command": "uvx",
            "args": ["edge_tts_mcp"],
            "env": {"EDGE_TTS_OUTPUT_DIR": "/path/to/audio"}
        }
    }
}
```

## Remote mode (claude.ai connector)

With `PORT` set, the server speaks MCP over HTTP, and `tts` returns download links
(`audio_url`, `subtitle_url`) instead of local paths.

Deploy on [Render](https://render.com): **New → Blueprint**, pick this repository
(it uses `render.yaml`). When it is live, copy the generated `MCP_SECRET` from the
service's **Environment** tab. The connector address is:

```
https://<your-app>.onrender.com/<MCP_SECRET>/mcp
```

In claude.ai: **Settings → Connectors → Add custom connector**, paste that address.

