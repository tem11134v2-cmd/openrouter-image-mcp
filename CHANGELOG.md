# Changelog

All notable changes to this project will be documented in this file.

The format is loosely based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.0] — 2026-12-29

### Changed
- Models updated: the previous Gemini preview and GPT-5 image ids were
  removed from OpenRouter and returned 404. Aliases are unchanged and now
  point to Nano Banana 2.1 (`nb2`), Nano Banana 3 (`pro`), Gemini 3.1 Flash
  Lite Image (`flash`), GPT Image 2.6 Flare (`gpt`, `gpt-mini`) and
  GPT Image 2.6 Sunburst (`gpt-pro`).
- Requests go to `POST /api/v1/images` instead of chat completions: GPT
  Image 2.6 is only served there. `aspect_ratio` is now a real request field
  instead of a prompt prefix.

### Added
- `OPENROUTER_BASE_URL` — optional API base, for example your own proxy.

## [0.3.0] — 2026-05-28

### Added
- New companion **`image-generation` skill** shipping under `skills/`.
  Teaches Claude when to pick which model, prompt-engineering tips for
  Nano Banana / GPT Image, aspect-ratio guidance per use case, and image
  editing workflows. Installable into any Claude Code instance by copying
  the folder into `~/.claude/skills/`.
- Tool docstring now includes a quick decision tree (which model for
  which job) and core prompt tips. Same content is always visible to
  any Claude calling the tool, with or without the skill installed.

### Notes
- No breaking changes. Tool signature, env vars and on-disk output
  paths are unchanged. Existing `~/.claude.json` configs keep working
  as-is.

## [0.2.0] — 2026-05-28

### Added
- Expanded model support: 6 image-generation aliases covering Google Nano
  Banana and OpenAI GPT Image families:
  - `nb2`  — `google/gemini-3.1-flash-image-preview` (default)
  - `pro`  — `google/gemini-3-pro-image-preview`
  - `flash` — `google/gemini-2.5-flash-image` (legacy)
  - `gpt-mini` — `openai/gpt-5-image-mini`
  - `gpt` — `openai/gpt-5-image`
  - `gpt-pro` — `openai/gpt-5.4-image-2`
- Passthrough for any full OpenRouter model id via the `model` argument.
- Auto-detected file extensions based on the API's mime hint (`.png`,
  `.jpg`, `.webp` instead of always `.png`).
- Multi-image saving: when a model returns multiple images (e.g. `pro`),
  they are saved with `_2`, `_3` suffixes.

### Changed
- `model` parameter relaxed from `Literal["nb2", "pro"]` to free-form `str`
  so any OpenRouter image-gen model id can be forwarded.
- Docstring expanded with per-model cost estimates and use-case guidance.

## [0.1.0] — 2026-05-28

### Added
- Initial release. One MCP tool `generate_image` calling Google Nano Banana
  2 / Pro via OpenRouter's chat-completions endpoint.
- Image editing via `input_image_path`.
- Aspect-ratio hints, custom output paths, filename prefixes.
- Typed errors for 401 / 402 / 429.
