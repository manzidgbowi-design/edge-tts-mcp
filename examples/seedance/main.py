"""Seedance 2.5 text-to-video example using the official Higgsfield Python SDK.

Credentials: put HF_KEY=<key-id>:<key-secret> in .env.local at the repository
root (git-ignored). The value is loaded into the process environment at runtime
and is never printed.

Run from the repository root:
    uv run python examples/seedance/main.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

import higgsfield_client
from higgsfield_client import Cancelled, Completed, Failed, NSFW, Status
from higgsfield_client.exceptions import CredentialsMissedError, HiggsfieldClientError

MODEL = "bytedance/seedance-2.5/text-to-video"
ARGUMENTS = {
    "prompt": "A cinematic scene at sunset",
    "duration": 5,
    "resolution": "720p",
    "aspect_ratio": "16:9",
}

REPO_ROOT = Path(__file__).resolve().parents[2]


def find_video_url(result: Any) -> str | None:
    """Return the first video URL in the completed response, if any."""
    if not isinstance(result, dict):
        return None
    video = result.get("video")
    if isinstance(video, dict) and isinstance(video.get("url"), str):
        return video["url"]
    for key in ("videos", "outputs", "output"):
        items = result.get(key)
        if isinstance(items, dict):
            items = [items]
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("url"), str):
                    return item["url"]
    url = result.get("url")
    return url if isinstance(url, str) else None


def main() -> int:
    # Load .env.local without overriding variables already set in the environment.
    load_dotenv(REPO_ROOT / ".env.local", override=False)

    final_status: list[Status] = []

    def on_enqueue(request_id: str) -> None:
        print(f"Request enqueued: {request_id}", flush=True)

    def on_queue_update(status: Status) -> None:
        final_status[:] = [status]
        print(f"Status: {type(status).__name__}", flush=True)

    try:
        # subscribe() waits for a terminal status, but returns the response
        # JSON for failed / nsfw / canceled requests too, so check it below.
        result = higgsfield_client.subscribe(
            MODEL,
            arguments=ARGUMENTS,
            on_enqueue=on_enqueue,
            on_queue_update=on_queue_update,
        )
    except CredentialsMissedError:
        print("Error: HF_KEY is not set. Add HF_KEY=<key-id>:<key-secret> to .env.local.", file=sys.stderr)
        return 2
    except HiggsfieldClientError as exc:
        print(f"Error: Higgsfield API request failed: {exc}", file=sys.stderr)
        return 1

    status = final_status[-1] if final_status else None
    response_status = result.get("status") if isinstance(result, dict) else None

    if isinstance(status, NSFW) or response_status == "nsfw":
        print("Generation was blocked by content moderation (nsfw). No video was produced.", file=sys.stderr)
        return 1
    if isinstance(status, Cancelled) or response_status == "canceled":
        print("Generation was canceled. No video was produced.", file=sys.stderr)
        return 1
    if isinstance(status, Failed) or response_status == "failed":
        print(f"Generation failed. Response: {result}", file=sys.stderr)
        return 1
    if not isinstance(status, Completed) and response_status != "completed":
        print(f"Unexpected final status ({response_status!r}). Response: {result}", file=sys.stderr)
        return 1

    url = find_video_url(result)
    if not url:
        print(f"Request completed but no video URL was found. Response: {result}", file=sys.stderr)
        return 1

    print(f"Video URL: {url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
