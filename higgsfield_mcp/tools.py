"""Outils MCP Higgsfield : images, vidéos depuis un texte, animation d'images et
vidéos à partir de vidéos (rendus Blender, par exemple)."""

import asyncio
import difflib
import hashlib
import json
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional

from jsonschema import validators
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from . import client

CATALOG_PATH = os.path.join(os.path.dirname(__file__), "catalog.json")
# An identical submission (same model and parameters) within this window is treated as
# an accidental duplicate and returns the earlier request, unless repeat=True.
DUPLICATE_WINDOW = 600

_MEDIA_FIELDS = {
    "video": re.compile(r"^video_urls?$"),
    "image": re.compile(r"^(image_urls?|end_image_url|last_image_url|image_reference_url|first_frame_url|last_frame_url)$"),
    "audio": re.compile(r"^audio_urls?$"),
}


def _properties(schema: Any, found: set) -> None:
    if isinstance(schema, dict):
        for name, sub in (schema.get("properties") or {}).items():
            found.add(name)
            _properties(sub, found)
        for key in ("items", "if", "then", "else"):
            _properties(schema.get(key), found)
        for key in ("allOf", "anyOf", "oneOf"):
            for sub in schema.get(key) or []:
                _properties(sub, found)
        for key in ("$defs", "definitions"):
            for sub in (schema.get(key) or {}).values():
                _properties(sub, found)


def load_catalog() -> Dict[str, dict]:
    with open(CATALOG_PATH, encoding="utf-8") as f:
        models = json.load(f)["models"]
    catalog = {}
    for model in models:
        fields: set = set()
        _properties(model["schema"], fields)
        model["inputs"] = sorted(
            kind for kind, pattern in _MEDIA_FIELDS.items() if any(pattern.match(f) for f in fields)
        )
        model["fields"] = sorted(fields)
        catalog[model["endpoint"]] = model
    return catalog


class RequestStore:
    """The request_ids created through this server, with their last known state.

    Status, cancel and download only accept request_ids recorded here, so that the
    server's API key cannot be used to read or cancel other requests of the account.
    """

    def __init__(self, path: str):
        self.path = path
        self.lock = asyncio.Lock()
        self.items: Dict[str, dict] = {}
        try:
            with open(path, encoding="utf-8") as f:
                self.items = json.load(f)
        except (OSError, ValueError):
            self.items = {}

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = f"{self.path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def get(self, request_id: str) -> dict:
        item = self.items.get(request_id)
        if item is None:
            raise ToolError(
                f"La requête {request_id} n'a pas été créée par ce serveur : "
                "statut, annulation et téléchargement sont réservés aux requêtes créées ici."
            )
        return item

    async def put(self, request_id: str, **fields: Any) -> dict:
        async with self.lock:
            item = self.items.setdefault(request_id, {"request_id": request_id})
            item.update({k: v for k, v in fields.items() if v is not None})
            item["updated_at"] = int(time.time())
            self._save()
            return dict(item)

    def find_recent(self, model: str, params_hash: str) -> Optional[dict]:
        limit = time.time() - DUPLICATE_WINDOW
        for item in self.items.values():
            if (
                item.get("model") == model
                and item.get("params_hash") == params_hash
                and item.get("created_at", 0) >= limit
                and item.get("status") not in ("failed", "nsfw", "canceled")
            ):
                return item
        return None


def _params_hash(model: str, params: Dict[str, Any]) -> str:
    canonical = json.dumps([model, params], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _outputs(result: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if result.get("images"):
        out["images"] = [i.get("url") for i in result["images"] if i.get("url")]
    for key in ("video", "audio"):
        if isinstance(result.get(key), dict) and result[key].get("url"):
            out[key] = result[key]["url"]
    return out


_MESSAGES = {
    "queued": "En file d'attente. Elle peut encore être annulée avec higgsfield_cancel.",
    "in_progress": "Génération en cours (ne peut plus être annulée). Rappelez higgsfield_status plus tard.",
    "completed": "Terminée. Les fichiers sont conservés 7 jours par Higgsfield (voir expires_at).",
    "failed": "Échec de la génération. Elle n'est pas facturée.",
    "nsfw": "Refusée par la modération de contenu. Elle n'est pas facturée.",
    "canceled": "Annulée avant son démarrage ; le montant réservé est remboursé.",
}


def register(server: FastMCP, remote: bool, state_dir: str) -> None:
    """Add the Higgsfield tools to the MCP server."""
    catalog = load_catalog()
    store = RequestStore(os.path.join(state_dir, "higgsfield_requests.json"))
    submit_locks: Dict[str, asyncio.Lock] = {}

    def model_or_error(model: str) -> dict:
        model = model.strip().strip("/")
        if model.startswith("https://"):
            model = model.split("/", 3)[-1]
        if model in catalog:
            return catalog[model]
        close = difflib.get_close_matches(model, list(catalog), n=5, cutoff=0.4)
        hint = f" Modèles proches : {', '.join(close)}." if close else ""
        raise ToolError(
            f"Modèle inconnu : « {model} ».{hint} Utilisez higgsfield_list_models pour voir le catalogue."
        )

    def validate(model: dict, params: Dict[str, Any]) -> None:
        if not isinstance(params, dict):
            raise ToolError("params doit être un objet JSON.")
        schema = model["schema"]
        validator = validators.validator_for(schema)(schema)
        errors = sorted(validator.iter_errors(params), key=lambda e: list(e.absolute_path))
        if errors:
            lines = []
            for err in errors[:6]:
                where = ".".join(str(p) for p in err.absolute_path) or "(racine)"
                lines.append(f"- {where} : {err.message}")
            raise ToolError(
                f"Paramètres invalides pour {model['endpoint']} :\n" + "\n".join(lines)
                + "\nConsultez higgsfield_model_info pour le schéma complet."
            )

    def summary(item: dict) -> Dict[str, Any]:
        status = item.get("status", "queued")
        out = {
            "request_id": item["request_id"],
            "model": item.get("model"),
            "status": status,
            "message": _MESSAGES.get(status, ""),
        }
        for key in ("images", "video", "audio", "error", "expires_at", "files"):
            if item.get(key):
                out[key] = item[key]
        return out

    async def refresh(item: dict, wait_seconds: float) -> dict:
        path = client.safe_api_url(
            item.get("status_url"), f"/requests/{item['request_id']}/status"
        )
        result = await client.poll(path, wait_seconds)
        return await store.put(
            item["request_id"],
            status=result.get("status"),
            error=result.get("error"),
            expires_at=result.get("expires_at"),
            **_outputs(result),
        )

    @server.tool(
        name="higgsfield_list_models",
        description=(
            "Catalogue Higgsfield (images et vidéos) : liste les modèles avec leur endpoint, "
            "le type de sortie et les médias acceptés en entrée."
        ),
    )
    async def list_models(output: str = "", input: str = "", search: str = "") -> List[Dict[str, Any]]:
        """
        Liste les modèles du catalogue Higgsfield (tirés de la documentation officielle).

        Args:
            output: Filtre sur la sortie : "image" ou "video".
            input: Filtre sur un média d'entrée accepté : "image" (animer une image,
                références), "video" (vidéo source, par ex. un rendu Blender) ou "audio".
                "none" = texte seul (pas de champ média).
            search: Texte à chercher dans l'endpoint ou le titre (ex. "seedance", "kling").

        Returns:
            Pour chaque modèle : endpoint (à passer à higgsfield_generate), title,
            output, inputs, docs.
        """
        result = []
        for m in catalog.values():
            if output and m["output"] != output.lower():
                continue
            if input == "none" and m["inputs"]:
                continue
            if input and input != "none" and input.lower() not in m["inputs"]:
                continue
            if search and search.lower() not in (m["endpoint"] + " " + m["title"]).lower():
                continue
            result.append(
                {
                    "endpoint": m["endpoint"],
                    "title": m["title"],
                    "output": m["output"],
                    "inputs": m["inputs"],
                    "docs": m["docs"],
                }
            )
        return result

    @server.tool(
        name="higgsfield_model_info",
        description="Schéma d'entrée complet, notes d'usage et documentation d'un modèle Higgsfield.",
    )
    async def model_info(model: str) -> Dict[str, Any]:
        """
        Détail d'un modèle : à appeler avant higgsfield_generate pour connaître les
        champs requis, les valeurs permises et les limites.

        Args:
            model: Endpoint du modèle, ex. "bytedance/seedance-2.0/text-to-video".
        """
        m = model_or_error(model)
        return {
            "endpoint": m["endpoint"],
            "title": m["title"],
            "output": m["output"],
            "inputs": m["inputs"],
            "notes": m["notes"],
            "docs": m["docs"],
            "schema": m["schema"],
        }

    @server.tool(
        name="higgsfield_estimate",
        description="Estime le coût (USD) d'une génération Higgsfield sans la lancer.",
    )
    async def estimate(model: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Args:
            model: Endpoint du modèle.
            params: Les mêmes paramètres que pour higgsfield_generate.
        """
        m = model_or_error(model)
        validate(m, params)
        return {"model": m["endpoint"], **(await client.estimate(m["endpoint"], params))}

    @server.tool(
        name="higgsfield_generate",
        description=(
            "Lance une génération Higgsfield (image, vidéo depuis un texte, animation "
            "d'image, vidéo à partir d'une vidéo) et attend le résultat un moment."
        ),
    )
    async def generate(
        model: str,
        params: Dict[str, Any],
        wait_seconds: int = 45,
        repeat: bool = False,
    ) -> Dict[str, Any]:
        """
        Soumet une génération. Elle est facturée sur le compte Higgsfield, sauf
        échec, refus de modération ou annulation.

        Args:
            model: Endpoint du modèle, ex. "bytedance/seedance-2.0/text-to-video"
                (voir higgsfield_list_models).
            params: Paramètres JSON conformes au schéma du modèle (voir
                higgsfield_model_info). Les médias d'entrée sont des URL publiques
                (image_url, video_url…) : utilisez higgsfield_upload pour un fichier local.
            wait_seconds: Durée maximale d'attente du résultat (0 à 120 s). Si la
                génération n'est pas finie, utilisez higgsfield_status ensuite.
            repeat: Mettre True uniquement pour relancer volontairement une
                génération identique à une autre soumise il y a moins de 10 minutes.

        Returns:
            request_id, status et, une fois terminé, les URL des images/vidéo.
        """
        m = model_or_error(model)
        validate(m, params)
        wait_seconds = max(0, min(int(wait_seconds), 120))
        params_hash = _params_hash(m["endpoint"], params)

        lock = submit_locks.setdefault(params_hash, asyncio.Lock())
        async with lock:
            existing = None if repeat else store.find_recent(m["endpoint"], params_hash)
            if existing:
                item = existing
                duplicate = True
            else:
                duplicate = False
                # One key per intended generation, reused for retries of this same submission.
                accepted = await client.submit(m["endpoint"], params, str(uuid.uuid4()))
                request_id = accepted.get("request_id")
                if not request_id:
                    raise ToolError("Soumission : réponse inattendue (request_id manquant).")
                item = await store.put(
                    request_id,
                    model=m["endpoint"],
                    params_hash=params_hash,
                    prompt=str(params.get("prompt", ""))[:200],
                    created_at=int(time.time()),
                    status=accepted.get("status", "queued"),
                    status_url=accepted.get("status_url"),
                    cancel_url=accepted.get("cancel_url"),
                )

        if item.get("status") not in client.TERMINAL:
            item = await refresh(item, wait_seconds)
        out = summary(item)
        if duplicate:
            out["message"] = (
                "Génération identique déjà soumise il y a moins de 10 minutes : voici celle-ci, "
                "aucune nouvelle n'a été créée. Passez repeat=True pour en lancer une autre. "
                + out["message"]
            )
        return out

    @server.tool(
        name="higgsfield_status",
        description="Statut et résultats d'une génération Higgsfield créée par ce serveur.",
    )
    async def status(request_id: str, wait_seconds: int = 0) -> Dict[str, Any]:
        """
        Args:
            request_id: Identifiant renvoyé par higgsfield_generate.
            wait_seconds: Attendre jusqu'à ce nombre de secondes (0 à 120) qu'elle se termine.
        """
        item = store.get(request_id.strip())
        if item.get("status") not in client.TERMINAL:
            item = await refresh(item, max(0, min(int(wait_seconds), 120)))
        return summary(item)

    @server.tool(
        name="higgsfield_cancel",
        description="Annule une génération Higgsfield encore en file d'attente (et la rembourse).",
    )
    async def cancel(request_id: str) -> Dict[str, Any]:
        """
        Envoie l'annulation à l'API. Possible seulement tant que la requête est
        « queued » ; une génération déjà démarrée ne peut plus être annulée.

        Args:
            request_id: Identifiant renvoyé par higgsfield_generate.
        """
        item = store.get(request_id.strip())
        if item.get("status") in client.TERMINAL:
            return {**summary(item), "message": f"Déjà terminée ({item['status']}) : rien à annuler."}
        path = client.safe_api_url(item.get("cancel_url"), f"/requests/{item['request_id']}/cancel")
        try:
            await client.cancel(path)
        except ToolError:
            await refresh(item, 0)
            raise
        item = await refresh(item, 6)
        return summary(item)

    @server.tool(
        name="higgsfield_history",
        description="Dernières générations Higgsfield lancées par ce serveur, y compris échouées et annulées.",
    )
    async def history(limit: int = 20) -> List[Dict[str, Any]]:
        """
        Args:
            limit: Nombre maximal de générations (les plus récentes d'abord).
        """
        items = sorted(store.items.values(), key=lambda i: i.get("created_at", 0), reverse=True)
        return [
            {**summary(i), "prompt": i.get("prompt", ""), "created_at": i.get("created_at")}
            for i in items[: max(1, min(int(limit), 200))]
        ]

    if remote:
        # In remote mode the server must not read or write arbitrary files on its host.
        return

    @server.tool(
        name="higgsfield_upload",
        description=(
            "Envoie un fichier local (image, vidéo MP4 comme un rendu Blender, son WAV) "
            "à Higgsfield et renvoie son URL publique à utiliser dans params."
        ),
    )
    async def upload(file_path: str) -> Dict[str, Any]:
        """
        Formats acceptés : .jpg .jpeg .png .webp .gif (images), .mp4 (vidéo), .wav (audio).
        Depuis Blender, exportez la vidéo en FFmpeg > MPEG-4 / H.264 (.mp4).

        Args:
            file_path: Chemin du fichier sur cet ordinateur.

        Returns:
            public_url : à passer dans image_url, image_urls, video_url, video_urls…
        """
        path = os.path.abspath(os.path.expanduser(file_path.strip()))
        if not os.path.isfile(path):
            raise ToolError(f"Fichier introuvable : {path}")
        ext = os.path.splitext(path)[1].lower()
        content_type = client.UPLOAD_TYPES.get(ext)
        if not content_type:
            tip = ""
            if ext in (".mov", ".mkv", ".avi", ".webm", ".m4v", ".ogv"):
                tip = (
                    " Pour une vidéo Blender, réglez Sortie > Format de fichier : FFmpeg Video, "
                    "Conteneur : MPEG-4, Codec : H.264, puis refaites le rendu en .mp4."
                )
            raise ToolError(
                f"Format « {ext or 'sans extension'} » non accepté par Higgsfield. "
                f"Formats acceptés : {', '.join(sorted(client.UPLOAD_TYPES))}.{tip}"
            )
        result = await client.upload_file(path, content_type)
        return {**result, "file": os.path.basename(path)}

    @server.tool(
        name="higgsfield_download",
        description="Télécharge sur cet ordinateur les images ou la vidéo d'une génération terminée.",
    )
    async def download(request_id: str) -> Dict[str, Any]:
        """
        Les résultats sont supprimés par Higgsfield 7 jours après la fin : téléchargez-les
        pour les garder.

        Args:
            request_id: Identifiant d'une génération terminée créée par ce serveur.
        """
        item = store.get(request_id.strip())
        if item.get("status") != "completed":
            item = await refresh(item, 0)
        if item.get("status") != "completed":
            raise ToolError(f"Génération non terminée (statut : {item.get('status')}).")
        urls = list(item.get("images") or [])
        for key in ("video", "audio"):
            if item.get(key):
                urls.append(item[key])
        folder = os.path.join(state_dir, "higgsfield")
        os.makedirs(folder, exist_ok=True)
        files = []
        for n, url in enumerate(urls, 1):
            ext = os.path.splitext(url.split("?", 1)[0])[1].lower()
            if not re.fullmatch(r"\.[a-z0-9]{2,5}", ext):
                ext = ".bin"
            dest = os.path.join(folder, f"{item['request_id']}_{n}{ext}")
            await client.download(url, dest)
            files.append(dest)
        await store.put(item["request_id"], files=files)
        return {"request_id": item["request_id"], "files": files}
