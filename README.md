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


## Génération d'images et de vidéos avec Higgsfield

Le serveur expose aussi des outils pour l'[API Higgsfield](https://docs.higgsfield.ai/docs/llms.txt) :
images, vidéos à partir d'un texte, animation d'une image, et vidéos à partir d'une vidéo
(un rendu Blender, par exemple : transfert de mouvement, restylisation, montage, prolongation).

### Clé API

1. Créez une clé sur [open.higgsfield.ai/api-keys](https://open.higgsfield.ai/api-keys).
2. Collez la clé copiée **telle quelle, complète**, dans la variable d'environnement `HF_API_KEY`
   du serveur (ne la découpez pas, n'ajoutez pas `Key` devant).

La clé reste côté serveur : elle n'est envoyée qu'à `https://api.higgsfield.ai`
(`Authorization: Key <clé>`), jamais renvoyée par un outil ni écrite dans les logs.

```json
{
    "mcpServers": {
        "edge-tts-mcp": {
            "command": "uv",
            "args": ["run", "--directory", "/chemin/vers/edge-tts-mcp", "main.py"],
            "env": {"HF_API_KEY": "collez-ici-la-clé-complète"}
        }
    }
}
```

Sur Render, renseignez `HF_API_KEY` dans l'onglet **Environment** du service (le blueprint la demande).

| Variable | Défaut | Rôle |
|---|---|---|
| `HF_API_KEY` | aucune | Clé Higgsfield complète, copiée telle quelle |
| `HF_API_BASE_URL` | `https://api.higgsfield.ai` | Adresse de l'API REST |

### Outils

| Outil | Rôle |
|---|---|
| `higgsfield_list_models(output, input, search)` | Catalogue : `output` = `image`/`video` ; `input` = `image`, `video`, `audio` ou `none` (texte seul) |
| `higgsfield_model_info(model)` | Schéma d'entrée complet, notes d'usage, lien vers la documentation |
| `higgsfield_estimate(model, params)` | Coût estimé, sans lancer la génération |
| `higgsfield_generate(model, params, wait_seconds=45, repeat=False)` | Lance une génération et attend le résultat jusqu'à `wait_seconds` |
| `higgsfield_status(request_id, wait_seconds=0)` | Statut et URL des résultats |
| `higgsfield_cancel(request_id)` | Annule auprès de l'API une génération encore en file (remboursée) |
| `higgsfield_history(limit=20)` | Générations lancées par ce serveur, y compris échouées et annulées |
| `higgsfield_upload(file_path)` | *Mode local* : envoie un fichier (.png, .jpg, .webp, .gif, .mp4, .wav) et renvoie son `public_url` |
| `higgsfield_download(request_id)` | *Mode local* : enregistre les résultats dans `EDGE_TTS_OUTPUT_DIR/higgsfield/` |

Exemples de demandes à Claude :

- « Génère une image d'une pomme rouge sur une table en bois avec Z-Image Turbo. »
- « Fais une vidéo de 5 s en 720p : travelling sur une route côtière ensoleillée (Seedance 2.0). »
- « Anime cette image ~/images/portrait.png avec Kling 3.0. »
- « Applique le mouvement de ~/blender/rendu.mp4 à ce personnage ~/images/perso.png (Genjutsu motion transfer). »

### Vidéos Blender

Higgsfield n'accepte que le MP4 pour les vidéos. Dans Blender : **Sortie → Format de fichier :
FFmpeg Video, Conteneur : MPEG-4, Codec : H.264**, puis rendez l'animation. Les modèles qui
acceptent une vidéo en entrée sont listés par `higgsfield_list_models(input="video")` :
Genjutsu (transfert de mouvement, remplacement d'objet, restylisation), Kling Motion Control,
Kling O3/Omni (montage, référence vidéo), Seedance 2.5 (montage, prolongation), Wan, MiniMax H3…
Respectez les limites de chaque modèle (`higgsfield_model_info`), par exemple pour Genjutsu
une vidéo source d'au moins 4 s (au-delà de 30 s, elle est coupée).

En mode distant (connecteur claude.ai), le serveur ne lit pas de fichiers : donnez aux modèles
des URL HTTPS publiques de vos images et vidéos.

### Fonctionnement

- **Catalogue** : `higgsfield_mcp/catalog.json` contient les 83 endpoints de génération documentés
  (16 image, 67 vidéo), avec le schéma JSON d'entrée de chaque page de modèle. Pour le mettre à jour :

  ```bash
  curl -sS https://docs.higgsfield.ai/docs/llms-full.txt -o /tmp/llms-full.txt
  python scripts/build_higgsfield_catalog.py /tmp/llms-full.txt higgsfield_mcp/catalog.json
  ```

- **Validation** : les paramètres sont vérifiés avec ce schéma avant tout envoi.
- **Doublons** : chaque génération est envoyée avec un `Idempotency-Key` ; en cas d'erreur réseau
  ou 5xx, elle est renvoyée avec la même clé, sans risque de double facturation. Une génération
  identique soumise il y a moins de 10 minutes renvoie la précédente, sauf `repeat=True`.
- **Suivi** : statut 2 s puis jusqu'à 10 s entre les vérifications. Les `request_id` créés sont enregistrés
  dans `EDGE_TTS_OUTPUT_DIR/higgsfield_requests.json` ; statut, annulation et téléchargement
  n'acceptent que ceux-là.
- **Conservation** : Higgsfield supprime les résultats 7 jours après la fin (`expires_at`).
  Sur Render (disque éphémère), l'historique local est perdu à chaque redémarrage.
