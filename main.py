import os
import uuid
from datetime import datetime
from typing import Dict, List, Optional

import edge_tts
from mcp.server.fastmcp import FastMCP

server = FastMCP("TTS Server")

# Where audio and subtitle files are written. Override with EDGE_TTS_OUTPUT_DIR.
OUTPUT_DIR = os.path.abspath(
    os.path.expanduser(os.environ.get("EDGE_TTS_OUTPUT_DIR", "~/edge-tts-output"))
)

# edge-tts does not pick up the proxy for its WebSocket connection on its own.
PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None

_voices: Optional[List[dict]] = None


async def _get_voices() -> List[dict]:
    """Fetch the voice list once and cache it."""
    global _voices
    if _voices is None:
        _voices = await edge_tts.list_voices(proxy=PROXY)
    return _voices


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


@server.tool(name="tts", description="Convert text to speech and return audio file path")
async def tts(
    text: str,
    voice: str,
    srt_enable: bool = False,
    rate: str = "+0%",
    volume: str = "+0%",
    pitch: str = "+0Hz",
) -> Dict[str, str]:
    """
    Convert text to speech and return the audio file path (and subtitle path).
    Call list_voice first to choose a voice that matches the text's language.

    Args:
        text: Text to convert (required).
        voice: Voice ShortName from list_voice, e.g. "fr-FR-DeniseNeural" (required).
        srt_enable: Also write an .srt subtitle file. Default False.
        rate: Speaking speed change, e.g. "-20%" or "+10%".
        volume: Volume change, e.g. "-50%" or "+20%".
        pitch: Pitch change, e.g. "-5Hz" or "+10Hz".

    Returns:
        {"audio_path": ..., "subtitle_path": ... (only if srt_enable)}
    """
    if not text or not text.strip():
        raise ValueError("Text content cannot be empty")
    if not voice or not voice.strip():
        raise ValueError("Voice name cannot be empty")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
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

        result = {"audio_path": mp3_path}
        if submaker:
            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(submaker.get_srt())
            result["subtitle_path"] = srt_path
        return result
    except Exception as e:
        for path in (mp3_path, srt_path):
            if os.path.exists(path):
                os.remove(path)
        raise ValueError(f"TTS conversion failed: {e}")


def main():
    """Main entry point: run the MCP server over stdio."""
    server.run()


if __name__ == "__main__":
    main()
