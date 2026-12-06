import os
import re
import time
import uuid
from datetime import datetime
from typing import Dict, List, Optional

import certifi
import edge_tts
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse

from higgsfield_mcp.tools import register as register_higgsfield

# edge-tts only trusts certifi's CAs. Behind a TLS-inspecting proxy, use the system bundle.
if os.environ.get("SSL_CERT_FILE"):
    certifi.where = lambda: os.environ["SSL_CERT_FILE"]

# Remote mode: set PORT (hosting platforms such as Render do this) to serve over HTTP.
PORT = os.environ.get("PORT")
REMOTE = bool(PORT)
# Public address of the server, used to build audio download links in remote mode.
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
# Optional secret put in the MCP address so that only people who know it can use the server.
SECRET = os.environ.get("MCP_SECRET", "").strip("/")

if REMOTE:
    server = FastMCP(
        "TTS Server",
        host="0.0.0.0",
        port=int(PORT),
        stateless_http=True,
        streamable_http_path=f"/{SECRET}/mcp" if SECRET else "/mcp",
    )
else:
    server = FastMCP("TTS Server")

# Where audio and subtitle files are written. Override with EDGE_TTS_OUTPUT_DIR.
OUTPUT_DIR = os.path.abspath(
    os.path.expanduser(os.environ.get("EDGE_TTS_OUTPUT_DIR", "~/edge-tts-output"))
)
# In remote mode, generated files are deleted after this many seconds.
KEEP_SECONDS = int(os.environ.get("EDGE_TTS_KEEP_SECONDS", "3600"))

# edge-tts does not pick up the proxy for its WebSocket connection on its own.
PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None

_voices: Optional[List[dict]] = None
_FILE_NAME = re.compile(r"^tts_\d{8}_\d{6}_[0-9a-f]{6}\.(mp3|srt)$")


async def _get_voices() -> List[dict]:
    """Fetch the voice list once and cache it."""
    global _voices
    if _voices is None:
        _voices = await edge_tts.list_voices(proxy=PROXY)
    return _voices


def _cleanup_old_files() -> None:
    """Remove generated files older than KEEP_SECONDS (remote mode only)."""
    limit = time.time() - KEEP_SECONDS
    for name in os.listdir(OUTPUT_DIR):
        path = os.path.join(OUTPUT_DIR, name)
        if _FILE_NAME.match(name) and os.path.getmtime(path) < limit:
            os.remove(path)


def _link(path: str) -> str:
    return f"{PUBLIC_URL}/audio/{os.path.basename(path)}"


@server.custom_route("/audio/{name}", methods=["GET"])
async def download(request: Request):
    """Serve a generated file (remote mode)."""
    name = request.path_params["name"]
    path = os.path.join(OUTPUT_DIR, name)
    if not _FILE_NAME.match(name) or not os.path.exists(path):
        return PlainTextResponse("Not found", status_code=404)
    media_type = "audio/mpeg" if name.endswith(".mp3") else "text/plain; charset=utf-8"
    return FileResponse(path, media_type=media_type)


@server.custom_route("/", methods=["GET"])
async def health(request: Request):
    return PlainTextResponse("edge-tts-mcp is running")


@server.tool(name="list_voice", description="Get available voices, optionally filtered")
async def list_voice(locale: str = "", gender: str = "") -> List[Dict[str, str]]:
    """
    Get available voices.

    Args:
        locale: Optional language or locale prefix, e.g. "fr" or "fr-FR".
        gender: Optional "Male" or "Female".

    Returns:
        Voices with ShortName (use it as the `voice` of `tts`), Gender and Locale.
    """
    try:
        voices = await _get_voices()
    except Exception as e:
        raise ValueError(f"Failed to get voice list: {e}")

    result = []
    for v in voices:
        if locale and not v["Locale"].lower().startswith(locale.lower()):
            continue
        if gender and v["Gender"].lower() != gender.lower():
            continue
        result.append(
            {"ShortName": v["ShortName"], "Gender": v["Gender"], "Locale": v["Locale"]}
        )
    return result


@server.tool(name="tts", description="Convert text to speech and return the audio file")
async def tts(
    text: str,
    voice: str,
    srt_enable: bool = False,
    rate: str = "+0%",
    volume: str = "+0%",
    pitch: str = "+0Hz",
) -> Dict[str, str]:
    """
    Convert text to speech. Call list_voice first to choose a voice that matches
    the text's language.

    Args:
        text: Text to convert (required).
        voice: Voice ShortName from list_voice, e.g. "fr-FR-DeniseNeural" (required).
        srt_enable: Also make an .srt subtitle file. Default False.
        rate: Speaking speed change, e.g. "-20%" or "+10%".
        volume: Volume change, e.g. "-50%" or "+20%".
        pitch: Pitch change, e.g. "-5Hz" or "+10Hz".

    Returns:
        Local mode: {"audio_path", "subtitle_path"?}.
        Remote mode: {"audio_url", "subtitle_url"?} links to download the files
        (give these links to the user; they expire after about an hour).
    """
    if not text or not text.strip():
        raise ValueError("Text content cannot be empty")
    if not voice or not voice.strip():
        raise ValueError("Voice name cannot be empty")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if REMOTE:
        _cleanup_old_files()
    # Timestamp plus a random suffix so calls in the same second don't collide.
    filename = f"tts_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
    mp3_path = os.path.join(OUTPUT_DIR, f"{filename}.mp3")
    srt_path = os.path.join(OUTPUT_DIR, f"{filename}.srt")

    try:
        communicate = edge_tts.Communicate(
            text, voice, rate=rate, volume=volume, pitch=pitch, proxy=PROXY
        )
        submaker = edge_tts.SubMaker() if srt_enable else None

        with open(mp3_path, "wb") as f:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif submaker and chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                    submaker.feed(chunk)

        if submaker:
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(submaker.get_srt())
    except Exception as e:
        for path in (mp3_path, srt_path):
            if os.path.exists(path):
                os.remove(path)
        raise ValueError(f"TTS conversion failed: {e}")

    if REMOTE:
        result = {"audio_url": _link(mp3_path)}
        if srt_enable:
            result["subtitle_url"] = _link(srt_path)
    else:
        result = {"audio_path": mp3_path}
        if srt_enable:
            result["subtitle_path"] = srt_path
    return result


# Higgsfield image and video generation tools (key: HF_API_KEY, server-side only).
register_higgsfield(server, remote=REMOTE, state_dir=OUTPUT_DIR)


def main():
    """Run the MCP server: over HTTP when PORT is set, otherwise over stdio."""
    server.run(transport="streamable-http" if REMOTE else "stdio")


if __name__ == "__main__":
    main()
