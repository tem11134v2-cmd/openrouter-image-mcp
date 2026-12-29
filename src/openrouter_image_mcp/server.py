"""OpenRouter Image MCP server.

Exposes one tool — `generate_image` — that calls Google Nano Banana and
OpenAI GPT Image models via OpenRouter's images endpoint
(``POST /api/v1/images``), decodes the base64 image from the response and
saves it to disk.

Env vars
--------
OPENROUTER_API_KEY  — required, your OpenRouter key (sk-or-v1-...)
OPENROUTER_BASE_URL — optional, API base or your own proxy (default:
                      https://openrouter.ai/api/v1)
OUTPUT_DIR          — optional, where to save images (default:
                      ~/openrouter-images)
HTTP_REFERER        — optional, attribution header
X_TITLE             — optional, attribution header
"""

from __future__ import annotations

import base64
import datetime
import logging
import mimetypes
import os
import re
import sys
from pathlib import Path
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

logger = logging.getLogger("openrouter-image-mcp")
logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

OPENROUTER_URL = os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/") + "/images"

MODEL_MAP: dict[str, str] = {
    # --- Google / Nano Banana ----------------------------------------
    "nb2":       "google/gemini-nano-banana-2.1",           # default,  ~$0.045/img
    "pro":       "google/gemini-nano-banana-3",             # newest,   ~$0.04/img
    "flash":     "google/gemini-3.1-flash-lite-image",      # fastest and cheapest, ~$0.035/img
    # --- OpenAI / GPT Image -----------------------------------------
    "gpt-mini":  "openai/gpt-image-2.6-flare",              # ~$0.03-0.09/img (kept for old callers, same as gpt)
    "gpt":       "openai/gpt-image-2.6-flare",              # products, transparent background
    "gpt-pro":   "openai/gpt-image-2.6-sunburst",           # ~$0.05/img, slowest (~40 s)
    # Pass-through is also supported — any "provider/model-id" string is
    # forwarded as-is to OpenRouter.
}

VALID_ASPECT_RATIOS = {
    "1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4",
    "9:16", "16:9", "21:9",
}

DEFAULT_OUTPUT_DIR = Path(
    os.environ.get("OUTPUT_DIR")
    or (Path.home() / "openrouter-images")
).expanduser()


def _slugify(text: str, max_len: int = 40) -> str:
    """Turn a prompt into a filesystem-safe filename stem."""
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9_-]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return text[:max_len] or "image"


def _resolve_model(model_tier: str) -> str:
    """Map shorthand to OpenRouter model ID, or pass through if already full."""
    if model_tier in MODEL_MAP:
        return MODEL_MAP[model_tier]
    if "/" in model_tier:
        return model_tier
    raise ValueError(
        f"Unknown model_tier {model_tier!r}. "
        f"Use one of {list(MODEL_MAP)} or a full OpenRouter model id "
        f"(e.g. 'google/gemini-nano-banana-2.1')."
    )


def _build_body(
    model_id: str,
    prompt: str,
    aspect_ratio: str | None,
    input_image_path: str | None,
) -> dict[str, Any]:
    """Request body for the images endpoint, optionally with an input image."""
    body: dict[str, Any] = {"model": model_id, "prompt": prompt}
    if aspect_ratio:
        body["aspect_ratio"] = aspect_ratio
    if input_image_path:
        path = Path(input_image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Input image not found: {path}")
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        body["input_references"] = [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}}
        ]
    return body


_MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
}


def _extract_images(payload: dict[str, Any]) -> list[tuple[bytes, str]]:
    """Pull (bytes, file_extension) tuples out of ``data[*].b64_json``.

    The extension follows ``media_type``: Google models return JPEG, OpenAI
    models return PNG.
    """
    images_out: list[tuple[bytes, str]] = []
    for entry in payload.get("data") or []:
        b64 = (entry or {}).get("b64_json")
        if not b64:
            continue
        ext = _MIME_TO_EXT.get((entry.get("media_type") or "image/png").lower(), ".png")
        try:
            images_out.append((base64.b64decode(b64), ext))
        except (base64.binascii.Error, ValueError):
            logger.warning("Skipping malformed base64 image entry")
    return images_out


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------

mcp = FastMCP("openrouter-image")


@mcp.tool()
def generate_image(
    prompt: str,
    model: str = "nb2",
    aspect_ratio: str | None = None,
    output_path: str | None = None,
    filename_prefix: str | None = None,
    input_image_path: str | None = None,
) -> dict[str, Any]:
    """Generate (or edit) an image via OpenRouter image-gen models.

    All listed models use the same images endpoint and accept an input image
    for editing/conditioning.

    Quick decision tree
    -------------------
    * Hero/feature illustration for an article  → ``nb2`` (default)
    * Throwaway draft / many iterations         → ``flash``
    * Newest Google model                       → ``pro``
    * Product shot, transparent background      → ``gpt``
    * Polished photoreal final                  → ``gpt-pro`` (slowest)

    Prompt tips
    -----------
    * Nano Banana favours *concrete* prompts: name the subject, the style,
      the lighting, and the composition. Vague prompts return generic stock.
    * For consistent characters across multiple calls, pass the previous
      output as ``input_image_path`` plus an explicit instruction
      ("same character, new pose: …").
    * Keep aspect_ratio explicit — Gemini does not auto-detect intent.
    * Avoid asking for "no text" — sometimes triggers watermark behaviour.
      Instead: "clean composition, no captions, no labels".

    Parameters
    ----------
    prompt:
        Image description, or an editing instruction when ``input_image_path``
        is also provided.
    model:
        Short alias or a full OpenRouter model id. Supported aliases
        (observed cost per image, December 2026):

          Google / Nano Banana
            * ``nb2``       — Nano Banana 2.1 (DEFAULT, ~$0.045)
            * ``pro``       — Nano Banana 3 (~$0.04)
            * ``flash``     — Gemini 3.1 Flash Lite Image (~$0.035, fastest)

          OpenAI / GPT Image
            * ``gpt``       — GPT Image 2.6 Flare (~$0.03–0.09)
            * ``gpt-mini``  — same model as ``gpt``
            * ``gpt-pro``   — GPT Image 2.6 Sunburst (~$0.05, ~40 s)

        You can also pass any full OpenRouter image model id and it will be
        forwarded as-is.
    aspect_ratio:
        Optional aspect ratio hint — one of 1:1, 2:3, 3:2, 3:4, 4:3, 4:5,
        5:4, 9:16, 16:9, 21:9.
    output_path:
        Where to save. Three modes:
          * Full file path with extension → exact location (multiple images
            get ``_2``, ``_3`` suffixes).
          * Directory path (trailing slash or existing dir) → auto-named
            file inside that directory.
          * ``None`` → uses OUTPUT_DIR env var or ~/openrouter-images.
    filename_prefix:
        Optional prefix for auto-generated filenames. Defaults to a slug of
        the prompt.
    input_image_path:
        Optional local path to an existing image to edit/condition on.
        Works with all listed models.

    Returns
    -------
    dict with: file_paths, model_id, prompt, aspect_ratio, image_count,
    usage (token counts and cost) when provided by the upstream.
    """
    api_key = os.environ.get("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENROUTER_API_KEY env var is not set. "
            "Add it to the MCP server config in ~/.claude.json."
        )

    if aspect_ratio is not None and aspect_ratio not in VALID_ASPECT_RATIOS:
        raise ValueError(
            f"Invalid aspect_ratio {aspect_ratio!r}. "
            f"Use one of {sorted(VALID_ASPECT_RATIOS)}."
        )

    model_id = _resolve_model(model)
    body = _build_body(model_id, prompt, aspect_ratio, input_image_path)

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if referer := os.environ.get("HTTP_REFERER"):
        headers["HTTP-Referer"] = referer
    if title := os.environ.get("X_TITLE"):
        headers["X-Title"] = title

    logger.info("Calling OpenRouter model=%s ratio=%s prompt_len=%d",
                model_id, aspect_ratio, len(prompt))

    try:
        with httpx.Client(timeout=180.0) as client:
            resp = client.post(OPENROUTER_URL, headers=headers, json=body)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Network error calling OpenRouter: {exc}") from exc

    if resp.status_code == 401:
        raise RuntimeError(
            "OpenRouter rejected the API key (401). Make sure the key starts "
            "with 'sk-or-v1-' and that it's set as OPENROUTER_API_KEY."
        )
    if resp.status_code == 402:
        raise RuntimeError(
            "OpenRouter says insufficient credits (402). Top up at "
            "https://openrouter.ai/credits."
        )
    if resp.status_code == 429:
        raise RuntimeError(
            "Rate-limited by OpenRouter or the upstream model (429). "
            "Try again in a few seconds."
        )
    if resp.status_code >= 400:
        raise RuntimeError(
            f"OpenRouter returned HTTP {resp.status_code}: {resp.text[:500]}"
        )

    payload = resp.json()
    images = _extract_images(payload)
    if not images:
        raise RuntimeError(f"OpenRouter returned no images: {resp.text[:500]}")

    # ---- Save to disk ---------------------------------------------------
    out_paths = _write_images(
        images,
        prompt=prompt,
        output_path=output_path,
        filename_prefix=filename_prefix,
    )

    result: dict[str, Any] = {
        "file_paths": [str(p) for p in out_paths],
        "model_id": model_id,
        "prompt": prompt,
        "aspect_ratio": aspect_ratio,
        "image_count": len(out_paths),
    }
    if usage := payload.get("usage"):
        result["usage"] = usage
    return result


def _write_images(
    images: list[tuple[bytes, str]],
    *,
    prompt: str,
    output_path: str | None,
    filename_prefix: str | None,
) -> list[Path]:
    """Save image bytes to disk using the per-image extension from the API.

    ``images`` is a list of ``(bytes, extension)`` tuples.
    """
    if output_path:
        target = Path(output_path).expanduser()
        # Treat as a directory when it has a trailing separator, already exists
        # as a directory, or has no extension.
        is_dir = (
            output_path.endswith(("/", "\\"))
            or (target.exists() and target.is_dir())
            or target.suffix == ""
        )
    else:
        target = DEFAULT_OUTPUT_DIR
        is_dir = True

    if is_dir:
        target.mkdir(parents=True, exist_ok=True)
        stem = filename_prefix or _slugify(prompt)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_paths = []
        for i, (blob, ext) in enumerate(images):
            suffix = "" if i == 0 else f"_{i + 1}"
            path = target / f"{stem}_{ts}{suffix}{ext}"
            path.write_bytes(blob)
            out_paths.append(path)
        return out_paths

    # Single file path — caller picked an explicit name; honour their suffix
    # but if they left it empty, fall back to the API's mime hint.
    target.parent.mkdir(parents=True, exist_ok=True)
    out_paths = []
    for i, (blob, ext) in enumerate(images):
        suffix = target.suffix or ext
        if i == 0:
            path = target.with_suffix(suffix)
        else:
            path = target.with_name(f"{target.stem}_{i + 1}{suffix}")
        path.write_bytes(blob)
        out_paths.append(path)
    return out_paths


def main() -> None:
    """Entry point used by the installed console script."""
    mcp.run()


if __name__ == "__main__":
    main()
