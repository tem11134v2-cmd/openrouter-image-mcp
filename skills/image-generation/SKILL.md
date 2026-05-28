---
name: image-generation
description: Generating, illustrating, or editing images with OpenRouter image-gen models (Nano Banana 2/Pro, GPT-5 Image, GPT-5.4 Image 2). Use when the user wants to "generate", "create", "draw", "illustrate", "make a picture/illustration", "сгенерируй/нарисуй/создай картинку/иллюстрацию", request a hero/feature image, edit an existing image, build a series of consistent characters, or pick the right model for a visual task. Pairs with the `openrouter-image-mcp` MCP server.
---

# image-generation

How to use the `mcp__openrouter-image__generate_image` tool well.

This skill assumes the `openrouter-image-mcp` MCP server is configured
and connected. The tool exposes one operation, `generate_image`, that
fans out to six different image-gen models on OpenRouter.

---

## 1. Pick the model

Decide by use case, not by "which is best" — there is no universal best.

| Use case | Model | Why |
|---|---|---|
| Hero/feature for an article (default) | `nb2` | Balanced; ~$0.07; good text-in-image; fast |
| Need 2 variations in one shot | `pro` | Returns 2 images per call; best for complex scenes |
| Throwaway draft to compare directions | `flash` or `gpt-mini` | ~$0.04 each; iterate cheap |
| Publication-grade photoreal final | `gpt-pro` | Highest fidelity; ~$0.22 |
| "ChatGPT-look" stylised art | `gpt` | Distinctive polished aesthetic |
| Clean text rendered IN the image | `nb2` / `pro` | Google's text engines beat OpenAI's |
| Diagram / wireframe with legible labels | `pro` | Best at composing readable typography |

Default to `nb2` unless the user explicitly asks for higher quality or
lower cost. Switching to `gpt-pro` triples cost — only do it when it
matters.

## 2. Pick the aspect ratio

Use `aspect_ratio` parameter — chat-completions has no structured field
so the tool prepends it to the prompt. Always set it explicitly; models
don't auto-detect intent.

| Context | aspect_ratio |
|---|---|
| Article hero (most blog layouts) | `16:9` |
| Square social post (Instagram feed) | `1:1` |
| Vertical mobile (Stories, Reels) | `9:16` |
| Cinematic wide / banner | `21:9` |
| Portrait illustration | `3:4` or `4:5` |
| Standard photo (4:3 print) | `4:3` |

## 3. Write the prompt

**Structure:** *Subject — Style — Lighting — Composition*.

Vague prompts get generic results. Be concrete.

Bad:
> A nice illustration about productivity.

Good:
> A minimalist flat illustration of a person at a wooden desk with a
> laptop, plants on the windowsill, soft morning light from the left,
> centered composition, muted pastel palette, clean vector style.

### Pitfalls

- **Don't ask for "no text"** — sometimes triggers watermark behaviour.
  Say "clean composition, no captions, no labels" instead.
- **For text inside the image**, quote the exact wording: prompt for
  `'a sign reading "Welcome"'` rather than "a welcome sign".
- **Avoid commercial-trademark prompts** ("a Coca-Cola can…") — models
  refuse or output garbled marks. Use generic equivalents.
- **Photoreal humans** are still hit-or-miss — fingers, ears, teeth.
  When it matters, use `gpt-pro` and crop carefully.

### Useful prompt prefixes for typical jobs

- Tech article hero: *"Editorial illustration, isometric perspective,
  modern flat design, calm professional palette, …"*
- Product mockup: *"Studio product photograph on white background, soft
  diffused lighting, sharp focus, …"*
- Concept art: *"Concept art, painterly, dramatic backlight, …"*
- Diagram: *"Clear technical diagram, labelled nodes connected by
  arrows, minimal sans-serif typography, white background, …"*

## 4. Editing an existing image

Pass `input_image_path` and the prompt becomes an *edit instruction*.

```
generate_image(
  prompt="Same character, now wearing a red scarf, otherwise unchanged.",
  input_image_path="C:/Users/.../astronaut_cat.jpg",
  model="nb2",
)
```

For **consistent characters across a series** (e.g. story panels,
tutorial steps):

1. Generate the first frame with `nb2` or `pro`.
2. For each next frame: pass the previous frame as `input_image_path`
   and write "*Same character, same outfit, same style. New scene: …*".
3. If character drifts, restart from the last good frame.

`pro` handles multi-character consistency best (up to 5 characters
according to Google's docs).

## 5. Output management

- Default save location is `OUTPUT_DIR` env (set in MCP config) or
  `~/openrouter-images`.
- Override per call with `output_path`:
  - Trailing slash or no extension → directory, auto-name inside.
  - Full path with extension → exact name.
- `filename_prefix` overrides the auto-slug from the prompt.
- Multi-image responses (`pro` gives 2): files are suffixed `_2`, `_3`.
- File extensions are detected from the API response — Nano Banana
  returns JPEG, GPT-5 returns PNG. The tool labels them correctly.

## 6. Cost awareness

Per image, observed on May 2026:

```
flash      ~$0.04    cheapest, lower-res
gpt-mini   ~$0.04    cheap OpenAI option
nb2        ~$0.07    default
pro        ~$0.07/img, typically returns 2 (~$0.14 / call)
gpt        ~$0.18
gpt-pro    ~$0.22    most expensive
```

Always include `usage.cost` from the tool's response when reporting
back to the user — it lets them budget.

## 7. Common requests, mapped to calls

- *"Make me a hero image for an article about X"* →
  `model=nb2, aspect_ratio=16:9, prompt="Editorial illustration … about X …"`
- *"Give me three different directions for the logo"* →
  Call `nb2` three times with three distinct style prompts.
- *"I want it more polished"* (after `nb2` draft) →
  Re-run with `model=gpt-pro` and the same prompt.
- *"Take this photo and remove the background"* →
  `input_image_path=PHOTO, prompt="Same subject, isolated on transparent
  background, no shadow."`

## 8. Related

- For **publishing** generated images to a CDN with optimised delivery
  URLs ready to embed in articles, see the **image-publishing** skill
  (separate repo: `cloudinary-publish-mcp`).
- MCP source: <https://github.com/tem11134v2-cmd/openrouter-image-mcp>
