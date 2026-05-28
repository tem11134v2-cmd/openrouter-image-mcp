"""OpenRouter Image MCP server.

Exposes one tool — `generate_image` — that calls Google's Nano Banana
(Gemini 3.1 Flash Image / Gemini 3 Pro Image) via OpenRouter's
OpenAI-compatible chat completions endpoint, decodes the base64 image
from the response and saves it to disk.

Env vars
--------
OPENROUTER_API_KEY  — required, your OpenRouter key (sk-or-v1-...)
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

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

MODEL_MAP: dict[str, str] = {
    # --- Google / Nano Banana ----------------------------------------
    "nb2":       "google/gemini-3.1-flash-image-preview",   # default,  ~$0.07/img
    "pro":       "google/gemini-3-pro-image-preview",       # ~$0.07/img — often returns 2 images per call
    "flash":     "google/gemini-2.5-flash-image",           # legacy NB1, cheapest Google option
    # --- OpenAI / GPT Image -----------------------------------------
    "gpt-mini":  "openai/gpt-5-image-mini",                 # ~$0.04/img — cheapest tested
    "gpt":       "openai/gpt-5-image",                      # mid-tier OpenAI
    "gpt-pro":   "openai/gpt-5.4-image-2",                  # top-tier OpenAI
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
        f"(e.g. 'google/gemini-3.1-flash-image-preview')."
    )


def _build_messages(
    prompt: str,
    aspect_ratio: str | None,
    input_image_path: str | None,
) -> list[dict[str, Any]]:
    """Build the OpenAI-style messages payload, optionally with an input image."""
    parts: list[dict[str, Any]] = []

    # Aspect ratio: Gemini through OpenRouter doesn't have a structured field,
    # so we prefix the prompt with an explicit instruction.
    text = prompt
    if aspect_ratio:
        text = f"Aspect ratio: {aspect_ratio}. {prompt}"

    parts.append({"type": "text", "text": text})

    if input_image_path:
        path = Path(input_image_path)
        if not path.is_file():
            raise FileNotFoundError(f"Input image not found: {path}")
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        parts.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{data}"},
            }
        )

    # OpenRouter accepts either string or list content; we always send list
    # so we can mix text + image consistently.
    return [{"role": "user", "content": parts}]


_MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _extract_images(payload: dict[str, Any]) -> list[tuple[bytes, str]]:
    """Pull (bytes, file_extension) tuples out of the OpenRouter response.

    OpenRouter returns images as data URLs in
    ``choices[0].message.images[*].image_url.url`` with a mime hint in the
    URL itself (e.g. ``data:image/jpeg;base64,...``). We honour that hint
    instead of hard-coding ``.png`` — Nano Banana 2 in practice often
    returns JPEG.
    """
    images_out: list[tuple[bytes, str]] = []
    choices = payload.get("choices") or []
    if not choices:
        return images_out

    message = choices[0].get("message") or {}
    images = message.get("images") or []

    for entry in images:
        url = (entry or {}).get("image_url", {}).get("url", "")
        if not url.startswith("data:"):
            continue
        try:
            header, b64 = url.split(",", 1)
        except ValueError:
            continue
        mime = header.split(";", 1)[0].removeprefix("data:") or "image/png"
        ext = _MIME_TO_EXT.get(mime.lower(), ".png")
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

    All listed models speak the same OpenAI-compatible chat-completions
    API with ``modalities=["image","text"]`` and accept image inputs for
    editing/conditioning.

    Quick decision tree
    -------------------
    * Hero/feature illustration for an article  → ``nb2`` (default)
    * Need 2 variations in one go               → ``pro`` (returns 2)
    * Throwaway draft / many iterations         → ``flash`` or ``gpt-mini``
    * Publication-grade photoreal final         → ``gpt-pro``
    * "ChatGPT-look" stylised illustration      → ``gpt``
    * Text rendered inside the image            → ``nb2`` or ``pro`` (best
      text engines; OpenAI models often distort small text)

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
        (observed cost per image as of May 2026):

          Google / Nano Banana
            * ``nb2``       — Gemini 3.1 Flash Image (DEFAULT, ~$0.07/img,
                              fast, good text rendering, supports grounding)
            * ``pro``       — Gemini 3 Pro Image (~$0.07/img per image,
                              but often returns 2 images per call → ~$0.14
                              total; best for complex compositions)
            * ``flash``     — Gemini 2.5 Flash Image (legacy NB1, cheapest
                              Google option, lower quality)

          OpenAI / GPT Image
            * ``gpt-mini``  — gpt-5-image-mini (~$0.04/img, cheapest tested)
            * ``gpt``       — gpt-5-image (mid tier)
            * ``gpt-pro``   — gpt-5.4-image-2 (top OpenAI quality)

        You can also pass any full OpenRouter model id (e.g.
        ``"openai/gpt-5-image"``) and it will be forwarded as-is.
    aspect_ratio:
        Optional aspect ratio hint — one of 1:1, 2:3, 3:2, 3:4, 4:3, 4:5,
        5:4, 9:16, 16:9, 21:9. Injected as a prefix into the prompt because
        the chat-completions API does not have a structured field for it.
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
    messages = _build_messages(prompt, aspect_ratio, input_image_path)

    body: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "modalities": ["image", "text"],
    }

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
        # Surface assistant text — useful when the model refuses or chatters.
        text_reply = (
            (payload.get("choices") or [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        raise RuntimeError(
            "OpenRouter returned no images. Assistant text: "
            f"{text_reply!r}"
        )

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
