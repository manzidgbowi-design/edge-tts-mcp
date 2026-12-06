"""Appels REST à l'API Higgsfield, côté serveur uniquement.

La clé API n'est jamais journalisée ni renvoyée à l'appelant, et elle n'est envoyée
qu'à HF_API_BASE_URL : jamais au stockage des uploads ni au CDN des résultats.
"""

import asyncio
import json
import logging
import os
import random
import time
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import httpx
from mcp.server.fastmcp.exceptions import ToolError

# httpx logs every request URL at INFO level: that would write signed upload URLs
# (and result URLs) to the server logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

TERMINAL = {"completed", "failed", "nsfw", "canceled"}
KEY_HELP = (
    "Créez une clé sur https://open.higgsfield.ai/api-keys et collez-la telle quelle, "
    "complète, dans la variable d'environnement HF_API_KEY du serveur."
)

# Content types accepted by POST /files/generate-upload-url (documentation, "File uploads").
UPLOAD_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".wav": "audio/wav",
    ".mp4": "video/mp4",
}


def base_url() -> str:
    url = (os.environ.get("HF_API_BASE_URL") or "https://api.higgsfield.ai").rstrip("/")
    if urlparse(url).scheme != "https":
        raise ToolError("HF_API_BASE_URL doit être une adresse https.")
    return url


def api_key() -> str:
    """The complete copied key, as-is. A pasted "Key " prefix is tolerated and removed."""
    key = (os.environ.get("HF_API_KEY") or "").strip()
    if key[:4].lower() == "key ":
        key = key[4:].strip()
    if not key:
        raise ToolError(f"Aucune clé API Higgsfield n'est configurée. {KEY_HELP}")
    return key


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail", "")
    except (ValueError, AttributeError):
        detail = response.text[:300]
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("code") or json.dumps(detail)
    elif isinstance(detail, list):
        parts = []
        for item in detail[:5]:
            if isinstance(item, dict):
                loc = ".".join(str(p) for p in item.get("loc", []) if p != "body")
                parts.append(f"{loc}: {item.get('msg', '')}" if loc else str(item.get("msg", "")))
            else:
                parts.append(str(item))
        detail = " ; ".join(parts)
    return str(detail)[:500]


def error_for(response: httpx.Response, action: str) -> ToolError:
    """Turn an HTTP error into a French message, following the documented status codes."""
    code = response.status_code
    detail = _detail(response)
    correlation = response.headers.get("X-Correlation-ID")
    messages = {
        400: "Paramètres refusés par l'API.",
        401: f"Clé API manquante ou invalide. {KEY_HELP}",
        403: "Accès refusé : solde insuffisant, ou clé désactivée ou expirée.",
        404: "Introuvable pour ce compte (requête ou modèle inexistant, ou modèle non accessible).",
        409: "La requête est encore en cours.",
        422: "Paramètres invalides.",
        423: "Ce modèle est temporairement bloqué. Réessayez plus tard.",
        429: "File de génération du compte pleine ou limite atteinte.",
        503: "Modèle indisponible ou file temporairement fermée. Réessayez plus tard.",
    }
    text = messages.get(code, "Erreur du serveur Higgsfield." if code >= 500 else "Erreur.")
    if code == 403 and "not_enough_credits" in detail:
        text = (
            "Crédits insuffisants sur le compte Higgsfield : rechargez le solde sur "
            "https://open.higgsfield.ai puis relancez. Rien n'a été créé ni facturé."
        )
    if code == 429 and response.headers.get("Retry-After"):
        text += f" Réessayez dans {response.headers['Retry-After']} s."
    msg = f"{action} : HTTP {code}. {text}"
    if detail and code != 401:
        msg += f" Détail : {detail}"
    if correlation:
        msg += f" (X-Correlation-ID : {correlation})"
    return ToolError(msg)


def _client(timeout: float = 30.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url(),
        headers={"Authorization": f"Key {api_key()}"},
        timeout=timeout,
    )


def safe_api_url(url: Optional[str], fallback_path: str) -> str:
    """Use a status_url/cancel_url from the API only if it points to HF_API_BASE_URL,
    so that the key is never sent to another host."""
    base = urlparse(base_url())
    if url:
        parsed = urlparse(url)
        if parsed.scheme == base.scheme and parsed.netloc == base.netloc:
            return parsed.path
    return fallback_path


async def submit(model: str, params: Dict[str, Any], idempotency_key: str) -> Dict[str, Any]:
    """POST a generation. On a network error or a 5xx the same request is sent again
    with the same Idempotency-Key, which the API documents as safe: it returns the
    original request instead of creating a second one."""
    last: Optional[Exception] = None
    async with _client(timeout=60.0) as client:
        for attempt in range(3):
            try:
                response = await client.post(
                    f"/{model}",
                    json=params,
                    headers={"Idempotency-Key": idempotency_key},
                )
            except httpx.TransportError as exc:
                last = exc
            else:
                if response.status_code in (500, 502, 504) or (
                    response.status_code == 503 and "admission_control_unavailable" in response.text
                ):
                    last = error_for(response, "Soumission")
                elif response.is_success:
                    return response.json()
                else:
                    raise error_for(response, "Soumission")
            await asyncio.sleep(2 * (attempt + 1) + random.uniform(0, 1))
    if isinstance(last, ToolError):
        raise last
    raise ToolError(
        "Soumission : pas de réponse de l'API après 3 tentatives "
        f"({type(last).__name__}). Aucune génération en double n'a été créée "
        "(même Idempotency-Key). Réessayez plus tard."
    )


async def estimate(model: str, params: Dict[str, Any]) -> Dict[str, Any]:
    async with _client() as client:
        try:
            response = await client.post(f"/estimate/{model}", json=params)
        except httpx.TransportError as exc:
            raise ToolError(f"Estimation : erreur réseau ({type(exc).__name__}).") from None
    if not response.is_success:
        raise error_for(response, "Estimation")
    return response.json()


async def get_status(path: str) -> Dict[str, Any]:
    """GET status, retried with backoff on network errors and 5xx (documented as safe)."""
    delay = 1.0
    async with _client() as client:
        for attempt in range(4):
            try:
                response = await client.get(path)
            except httpx.TransportError as exc:
                if attempt == 3:
                    raise ToolError(f"Statut : erreur réseau ({type(exc).__name__}).") from None
            else:
                if response.is_success:
                    return response.json()
                if response.status_code < 500 or attempt == 3:
                    raise error_for(response, "Statut")
            await asyncio.sleep(delay + random.uniform(0, 0.5))
            delay *= 2
    raise ToolError("Statut : échec.")  # pragma: no cover


async def poll(path: str, wait_seconds: float) -> Dict[str, Any]:
    """Poll until a terminal status or until wait_seconds: 2 s, then up to 10 s, with jitter."""
    deadline = time.monotonic() + max(0.0, wait_seconds)
    delay = 2.0
    while True:
        result = await get_status(path)
        if result.get("status") in TERMINAL:
            return result
        pause = delay + random.uniform(0, 0.5)
        if time.monotonic() + pause > deadline:
            return result
        await asyncio.sleep(pause)
        delay = min(delay * 1.5, 10.0)


async def cancel(path: str) -> int:
    async with _client() as client:
        try:
            response = await client.post(path)
        except httpx.TransportError as exc:
            raise ToolError(
                f"Annulation : erreur réseau ({type(exc).__name__}). "
                "Vérifiez le statut avant de réessayer."
            ) from None
    if response.status_code == 202 or response.is_success:
        return response.status_code
    if response.status_code == 400:
        raise ToolError(
            "Annulation impossible : la génération a déjà démarré. "
            "Seules les requêtes encore en file (queued) peuvent être annulées."
        )
    raise error_for(response, "Annulation")


async def upload_file(path: str, content_type: str) -> Dict[str, Any]:
    """Request a signed URL, PUT the file with exactly the returned headers and no API
    credentials, and return public_url only once the PUT has succeeded. The signed URL
    is never logged nor returned."""
    async with _client() as client:
        try:
            response = await client.post(
                "/files/generate-upload-url", json={"content_type": content_type}
            )
        except httpx.TransportError as exc:
            raise ToolError(f"Upload : erreur réseau ({type(exc).__name__}).") from None
    if not response.is_success:
        raise error_for(response, "Upload (URL signée)")
    data = response.json()
    upload_url = data.get("upload_url")
    public_url = data.get("public_url")
    headers = {str(k): str(v) for k, v in (data.get("upload_headers") or {}).items()}
    if not upload_url or not public_url:
        raise ToolError("Upload : réponse inattendue de l'API (upload_url ou public_url manquant).")

    size = os.path.getsize(path)
    headers["Content-Length"] = str(size)
    # A separate client: no Authorization header goes to the storage URL.
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, write=600.0, read=120.0)) as storage:
        try:
            # Streamed with an explicit Content-Length, so the body is not chunked.
            put = await storage.put(upload_url, content=_chunks(path), headers=headers)
        except httpx.TransportError as exc:
            raise ToolError(f"Upload : envoi du fichier échoué ({type(exc).__name__}).") from None
    if not put.is_success:
        raise ToolError(f"Upload : le stockage a refusé le fichier (HTTP {put.status_code}).")
    return {"public_url": public_url, "content_type": content_type, "size_bytes": size}


async def _chunks(path: str, size: int = 1 << 20):
    with open(path, "rb") as f:
        while chunk := f.read(size):
            yield chunk


async def download(url: str, dest: str) -> int:
    """Download a result from the CDN (no API credentials)."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=300.0), follow_redirects=True) as cdn:
        async with cdn.stream("GET", url) as response:
            if not response.is_success:
                raise ToolError(f"Téléchargement : HTTP {response.status_code}.")
            total = 0
            with open(dest, "wb") as f:
                async for chunk in response.aiter_bytes():
                    f.write(chunk)
                    total += len(chunk)
    return total
