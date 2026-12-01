[← Back to Universal Prompt Builder Hub](../SKILL.md)

# Qwen-Image 2.1 Parameter & Prompting Playbook

Engine-specific conditioning rules, native 2K resolution buckets, RGBA alpha-channel prompting, and sampling parameters for **Qwen-Image 2.1** (7B Diffusion Transformer + Qwen-VL text encoder).

---

## 1. Architecture & Sampling Matrix

| Variant / Mode | Sampler & Scheduler | Steps | CFG Scale | Negative Prompt Policy |
| :--- | :--- | :--- | :--- | :--- |
| **Base (Default)** | `euler` + `simple` | 20–25 | `1.0` | Bypassed at CFG 1.0; use positive framing only |
| **Strict Layout / Dense Text** | `euler` + `simple` | 40–50 | `3.0–4.5` | Optional short negative; **never exceed CFG 5.0** |
| **Draft / Local Edit** | `euler` + `simple` | 4–8 | `1.0` | Bypassed; fast iterative framing and edits |
| **Distilled / Turbo** | Fixed 8-step sigmas | 8 | `1.0` | Bypassed; distilled schedule |

> **CFG Ceiling:** Pushing CFG above `5.0` introduces oversharpened plastic textures, color clipping, and blown highlights. Keep `1.0` for natural photography and only bump to `3.0–4.5` when enforcing dense typography or complex spatial constraints.

---

## 2. Core Prompting Mechanics

* **Plain-Language Sentences Over Tag Soup:** The Qwen-VL encoder parses full syntax and relational prepositions naturally. Lead with the **primary subject**, then **environment/background**, **lighting/optics**, and **surface/material texture**.
* **Exact Quoted Typography:** Enclose literal text to render inside straight double quotes and specify its physical substrate and position (e.g., *`a brushed brass storefront plaque reading "OPEN DAILY" in crisp serif lettering above the door`*).
* **Native RGBA Transparency Wrapper:** To generate clean cutouts or design assets with an alpha channel, wrap the prompt explicitly:
  ```text
  This is an RGBA image with transparency. [Subject description, materials, lighting]. The image has an alpha channel and the background is transparent.
  ```
* **Prompt Expansion (`PE`):** Short concepts can be expanded via `Qwen-Image-2.1-PE-T2I` when running automated pipelines; when authoring prompts directly, write rich physical and optical deltas instead of buzzwords (`4K`/`8K` act as style words, not resolution switches).

---

## 3. Native 2K Aspect Ratio Buckets

Qwen-Image 2.1 renders natively at ~2K resolution without requiring a post-upscaler:

| Aspect Ratio | Native 2K Resolution | Primary Use Case |
| :--- | :--- | :--- |
| `1:1` | **2048 × 2048** | Square hero shots, product cutouts, icons |
| `16:9` | **2752 × 1536** | Widescreen cinema stills, banners, UI scenes |
| `3:2` | **2528 × 1696** | Editorial photography, technical schematics |
| `3:4` | **1792 × 2400** | Vertical portraits, editorial posters |
| `9:16` | **1536 × 2752** | Mobile-first verticals, tall signage |

---

## 4. Production-Ready Examples

### Example 1: Native 2K Architectural Scene & Typography
* **Config:** `16:9` (2752 × 1536) | 25 steps | CFG 3.5 | `euler` (`simple`)
```text
35mm f/2.8 natural cinematic still. Foreground rain-beaded canvas awning edge softens in defocus. In the midground, a 36-year-old bookbinder in an olive waxed-cotton jacket unlocks a weathered oak storefront beneath a riveted brass plaque reading "PRESS & BINDERY" in crisp serif lettering. Warm 2700K interior tungsten spills across damp cobblestones against a cool 6800K blue-hour twilight sky, with soft streetlamp bokeh in the background and natural 35mm film grain.
```

### Example 2: Transparent RGBA Asset Cutout
* **Config:** `1:1` (2048 × 2048) | 24 steps | CFG 1.0 | `euler` (`simple`)
```text
This is an RGBA image with transparency. An isometric studio photograph of a matte anodized aluminum espresso tamper with a turned walnut handle resting at a slight three-quarter angle, soft 5200K diffused overhead softbox light highlighting machined chamfered edges and subtle wood grain. The image has an alpha channel and the background is transparent.
```

### Example 3: High-Detail Editorial Portrait & Packaging Label (`3:4` Native 2K)
* **Config:** `3:4` (1792 × 2400) | 44 steps | CFG 4.0 | `euler` (`simple`)
```text
85mm f/1.6 vertical editorial portrait. A 41-year-old Indonesian coffee roaster in a charcoal canvas apron stands behind a steel cupping table, inner brows pinched in concentration as she pours hot water from a gooseneck kettle over freshly ground beans. Rising steam catches warm 2900K pendant key light against cool 6200K clerestory window shadow fill, revealing unretouched skin pores and roasted chaff on her knuckles. In the softly defocused foreground left rests a kraft coffee bag stamped with crisp black block lettering reading "SUMATRA GAYO — LOT 14". Natural medium-format film grain.
```
