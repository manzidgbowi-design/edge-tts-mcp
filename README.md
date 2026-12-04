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

