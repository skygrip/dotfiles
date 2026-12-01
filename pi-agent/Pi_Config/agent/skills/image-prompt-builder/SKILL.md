---
name: image-prompt-builder
description: Construct high-grade prompts and optical staging across AI image and video engines including Krea 2 (RAW/Turbo/Edit), Qwen-Image 2.1, MOSS-Image, MiniMax H3 (Video+Audio), and ANIMA (Anime/LoRA).
---

# Universal AI Image & Video Prompt Builder

Translate visual concepts into production-grade prompts across **Krea 2 (RAW/Turbo/Edit)**, **Qwen-Image 2.1**, **MOSS-Image (SFT/Base)**, **MiniMax H3 (Video+Audio)**, and **CircleStone ANIMA** using physical photonics, FACS facial mechanics, Kelvin color science, 3-plane optical staging, and engine-specific conditioning.

## 1. Quality Guardrails & Engine Modifiers

| Engine / Modality | Conditioning & Prompt Paradigm | Sampling, CFG & Negative Policy |
| :--- | :--- | :--- |
| **Krea 2 RAW** | 8-Block Natural Prose (Qwen3-VL) | 20–35 steps, CFG 3.5–4.5, `euler`; positive-only |
| **Krea 2 Turbo** | Distilled Positive Prose (45–65 words) | 8–12 steps, CFG 1.0, `euler`; negative ignored |
| **Krea 2 Edit** | Active Instruction Verb + 3D-RoPE (`image1`, `image2`) | `euler` simple, 10–25 steps, CFG 1.0–3.0 (`ref_boost: 4.0` faces) |
| **Qwen-Image 2.1** | Plain Prose + Quoted Text + Optional RGBA Alpha Wrapper (Qwen-VL, native 2K) | `euler` simple, 20–25 steps (40–50 fine), CFG 1.0 baseline (3.0–4.5 strict text/layout, max 5.0) |
| **MOSS-Image (SFT / Base)** | Long Natural Prose (up to 4K tok) + Quoted EN/ZH Text or JSON `items`/`bbox` Layout (Qwen3.5-9B) | `euler`, 50+ steps (25 fast), CFG 3.0 default (3.0–6.0), Shift 5.0; dims multiple of 16 |
| **MiniMax H3 (Video+Audio)** | Structured `T2VA`/`I2VA`/`FL2VA` (3-field `[Shot 1]` + `<d>` dialogue + `overall_soundscape` + `non_diegetic_music`) or 6-section `Ref2VA` | 24 FPS, 4–15 s, 768p / 1080p / 2K + 32 kHz stereo audio; CFG `1.0`, **no negative prompts** |
| **CircleStone ANIMA** | Danbooru Tag Prefix + Kinetic Prose (Qwen3-0.6B) | Aesthetic: 30–38 steps, CFG 3.5–4.5 + neg; Turbo: 8–12, CFG 1.0 |

* **Tiered Word Budgets & Semantic Economy:** Target **45–65 words** (Turbo / ANIMA), **60–80 words** (Krea 2 RAW / Qwen-Image 2.1), and **85–110+ words** (Multi-Actor, MOSS-Image layout/poster, or MiniMax H3 multi-shot timelines). Spend budget on high-entropy deltas (lighting angles, optical depth, fabric wear) instead of attributes inherent to a noun.
* **Banned Quality Buzzwords:** Never use empty qualifiers such as photorealistic, hyperrealistic, 8k, 4k, UHD, masterpiece, trending on artstation, smooth skin, airbrushed, or award-winning; direct tokens toward physical dermis and Kelvin light.
* **Adult Age & Anti-Split-Screen Protocol:** Explicitly ground all human subjects as adults aged 21+ with age and ethnicity stated immediately. For multi-actor scenes, avoid split-screen or panel terms; place all actors in one continuous environment and finish Actor A before introducing Actor B.
* **Typography & Dialogue Rule:** Enclose literal on-screen text in straight double quotes (`"OPEN"`) across Qwen-Image 2.1, MOSS-Image, and MiniMax H3. For MiniMax H3 spoken dialogue, use `<d>...</d>` tags (never quotes) and keep **one primary camera move per shot**.
* **ANIMA Tag Blacklist & Artist Tags:** Never repeat any noun from the Danbooru tag prefix in the narrative prose block (prefix owns identity, wardrobe, medium, and props; prose owns kinetics, lighting, and 3-plane depth). Curated `@artist` tags (e.g. `@soejima shigenori`, `@yamashita ikuto`) are permitted whenever helpful for aesthetic direction; omit them only when a style-neutral or LoRA-ready base prompt is needed.

| Aspect Ratio | 1MP DiT Bucket (Krea 2 / ANIMA / MOSS) | Native 2K Bucket (Qwen-Image 2.1) | MiniMax H3 Video (24 FPS) |
| :--- | :--- | :--- | :--- |
| `1:1` | **1024 × 1024** | **2048 × 2048** | 768p / 1080p / 2K (`1:1`) |
| `4:5` / `3:4` | **896 × 1152** / **896 × 1216** | **1792 × 2400** (`3:4`) | 768p / 1080p / 2K (`3:4`) |
| `2:3` / `3:2` | **832 × 1248** / **1248 × 832** | **2528 × 1696** (`3:2`) | 768p / 1080p / 2K (`4:3`) |
| `16:9` | **1344 × 768** | **2752 × 1536** | 768p / 1080p / 2K (`16:9`, 4–15 s) |
| `9:16` / `21:9` | **768 × 1344** / **1536 × 640** | **1536 × 2752** (`9:16`) | 768p / 1080p / 2K (`9:16` / `21:9`) |

Deep playbooks: [`references/krea2.md`](references/krea2.md), [`references/krea2-edit.md`](references/krea2-edit.md), [`references/qwen-image.md`](references/qwen-image.md), [`references/moss-image.md`](references/moss-image.md), [`references/minimax-h3.md`](references/minimax-h3.md), and [`references/anima.md`](references/anima.md).

## 2. Optical Staging & Photonics Matrix

Compose scenes across three spatial planes: **Foreground** (15–30% defocus blur) → **Midground** (tack-sharp subject) → **Background** (atmospheric falloff and bokeh).

| Optical Dimension | Lens / Lighting Rig | Visual Behavior & Execution Rule |
| :--- | :--- | :--- |
| **Portrait Prime** | 85mm or 105mm (f/1.2–f/1.8) | Ultra-shallow depth of field, razor-thin focal plane, creamy circular bokeh discs. |
| **Cinematic Normal** | 35mm or 50mm (f/2.8–f/4.0) | Natural narrative depth of field retaining environmental room context. |
| **Wide Angle** | 24mm or 28mm (f/8–f/11) | Deep depth of field, edge-to-edge sharpness from foreground props to horizon. |
| **Two-Tone Lighting** | Dual CCT Contrast | Contrast opposing Kelvin sources (e.g., 2800K tungsten key with 6500K shadow fill). |
| **Lo-Fi Sensor Noise** | High-ISO CMOS Grit | Direct on-axis smartphone flash, hard drop-shadows, subtle edge chromatic aberration. |
| **Vantage Geometry** | Worm's-Eye / Canting | Low floor-level worm's-eye view, 15-degree Dutch tilt, or over-the-shoulder framing. |

## 3. FACS, Anatomy & Multi-Actor Staging Matrix

| State / Expression | FACS Action Units | Physical Action & Natural Phrasing |
| :--- | :--- | :--- |
| **Analytical Focus** | AU1 + AU4 + AU7 | Inner brows pinched tight, lower eyelids narrowed and taut, pinpoint catchlight in upper iris. |
| **Playful Surprise** | AU1 + AU2 + AU26 | Eyebrows arched high, eyes widened in playful surprise, mouth parted in a soft O-shape. |
| **Defiant Intensity** | AU4 + AU7 + AU31 | Brow furrowed hard, jaw clenched with taut masseter tension, direct piercing gaze into lens. |
| **Subtle Skepticism** | Unilateral AU12 + AU14 | One mouth corner lifted in an asymmetric smirk, single raised eyebrow, eyes slightly narrowed. |

* **Dermal Micro-Realism:** Specify unretouched micro-pores along the nose bridge and T-zone, fine peach fuzz catching raking rim light, natural sebum sheen on the forehead, and corneal catchlights.
* **Biomechanical Kinematics:** Break stiff parallel posture with contrapposto (weight shifted onto one foot, lumbar S-curve, shoulders tilted counter to hips).
* **Layered Wardrobe Hierarchy:** Sequence garments Inner Base Layer → Structured Mid-Layer → Heavy Outer Shell (e.g., white cotton shirt under a charcoal wool vest beneath an unbuttoned canvas trench coat).

## 4. Exemplar Composite Prompt Stacks

### Exemplar 1: Photorealistic Editorial Portrait (Krea 2 RAW)
* **Config:** Aspect Ratio `4:5` (896 × 1152) | 30 steps | CFG 3.5 | `euler`
```text
85mm f/1.4 portrait prime lens, shallow depth of field. A 2800K tungsten desk lamp illuminates an antique mahogany workbench against cool 6500K overcast window shadow fill. A 62-year-old master watchmaker in a charcoal tweed vest leans forward with pinched brows, taut lower eyelids, and an iris catchlight. His thumb and forefinger press micro-tweezers against a ruby tourbillon bearing before a softly defocused foreground glass loupe. Kodak Portra 400 35mm film still.
```

### Exemplar 2: Illustrative Cel Sci-Fi Action (ANIMA-Aesthetic / Turbo)
* **Config:** Aspect Ratio `16:9` (1344 × 768) | 38 steps | CFG 4.0 | `dpmpp_2m_sde_gpu` *(see `references/anima.md` for curated `@artist` tags)*
```text
1boy, solo, @sadamoto yoshiyuki, @yamashita ikuto, 1990s anime, flight mechanic, short brown hair, denim overalls, work gloves, tsurime, cliffside hangar, cel shading, anime screencap, 2d, clean lineart, Foreground: defocused spanner rack. Midground: the 24-year-old drops weight onto his left boot, cranking a socket wrench against hydraulic resistance, sharpened gaze catching a pin-light spark. A 9000K cyan display rim-lights his jaw against 2400K sunset twilight as distant clouds soften into bokeh.
```
*(Negative: `worst quality, low quality, semi-realistic, 2.5d, 3d render, cgi, digital painting, photorealistic, realistic face, airbrush, oily skin, artist name, blurry, bad anatomy, deformed hands`)*

### Exemplar 3: Dual-Image Composition (Krea 2 Edit)
* **Config:** Grounding 1024px | `fit_mode: fit` | `ref_boost: 4.0` | 22 steps | CFG 2.5 | `euler`
```text
Place the subject from reference image2 into the ancient sunlit greenhouse in reference image1. Extract only the subject from image2, strictly preserving their 28-year-old facial bone structure and khaki field shirt. The subject stands in the midground, left palm pressing downward onto the wrought-iron planter table. Relight with warm 5500K sunbeams and match f/2.8 optical depth of field with soft bokeh across background ferns.
```

### Exemplar 4: Native 2K Optical Scene & Typography (Qwen-Image 2.1 / MOSS-Image SFT)
* **Config:** Qwen-Image 2.1 `16:9` (2752 × 1536, 25 steps, CFG 3.5) or MOSS-Image SFT `3:2` (1536 × 1024, 50 steps, CFG 3.0, Shift 5.0)
```text
35mm f/2.8 natural cinematic still. Foreground rain-beaded awning edge softens in defocus. In the midground, a 36-year-old bookbinder in an olive waxed-cotton jacket unlocks a weathered oak storefront beneath a riveted brass plaque reading "PRESS & BINDERY" in crisp serif lettering. Warm 2700K interior tungsten spills across damp cobblestones against a cool 6800K blue-hour twilight sky, with soft streetlamp bokeh in the background and natural 35mm film grain.
```

### Exemplar 5: Multi-Shot Video + Synchronized Audio (MiniMax H3 `T2VA`)
* **Config:** `T2VA` | `16:9` (768p or 2K) | 10 s | 24 FPS | CFG 1.0 (no negative prompt; see `references/minimax-h3.md` for `I2VA` / `Ref2VA`)
```text
integrated_multimodal_description: [Shot 1] Eye-level 35mm medium shot inside a dimly lit coastal watchmaker's workshop lit by a warm 2800K desk lamp against cool 6500K rain-streaked window light. A slow, subtle push-in frames a 62-year-old master watchmaker in a charcoal tweed vest setting a brass gear into an open pocket watch with micro-tweezers. Watchmaker says softly: <d>Half a millimeter off, and the escapement stalls.</d> [Shot 2] At 00:05.000, cut to a locked macro close-up of the balance wheel ticking to life beside a brass plaque reading "EST. 1924".
overall_soundscape: Steady rain against window glass, delicate metallic tweezer clicks, and the crisp rhythmic ticking of a mechanical watch escapement.
non_diegetic_music: Quiet solo cello sustaining a warm low note that fades gently as the watch begins ticking.
```
