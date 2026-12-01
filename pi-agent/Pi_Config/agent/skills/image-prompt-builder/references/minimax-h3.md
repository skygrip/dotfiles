[← Back to Universal Prompt Builder Hub](../SKILL.md)

# MiniMax H3 Video & Audio (`T2VA` / `I2VA` / `FL2VA` / `Ref2VA`) Playbook

Structured multi-shot audiovisual prompting guide for **MiniMax H3** (open-weight omni-modal DiT generating synchronized **24 FPS video + 32 kHz stereo audio** across 4–15 s clips).

---

## 1. Modes, Specs & Guardrails Matrix

| Mode / Spec | Format / Values | Operational Rule & Guardrail |
| :--- | :--- | :--- |
| **`T2VA`** | Text → Video + Audio | Uses the 3-field Base schema (`integrated_multimodal_description`, `overall_soundscape`, `non_diegetic_music`). |
| **`I2VA` / `FL2VA` / `L2VA`** | Start, First+Last, or Last keyframe → Video + Audio | Prepends a keyframe alignment line (`For the target video, at 0.00 seconds ... <Picture 1>`) before the 3-field Base schema. |
| **`Ref2VA`** | Multi-reference (`<Picture N>`, `<Video N>`, `<Audio N>`) | Uses the 6-section planning schema with explicit `retention_analysis` tags (`fully_copy`, `partially_copy`, `reference`, `weak_reference`). |
| **Duration & FPS** | 4–15 s at fixed **24 FPS** (default ~5 s / 124 frames) | Supports multiple cuts (`[Shot 1]`, `[Shot 2]`) inside one clip; keep timestamps strictly increasing and inside clip length. |
| **Resolution & Ratios** | Default **768p** short-side; **1080p** / native **2K** (`H3-Regenerate-2K`) | Supports `21:9`, `16:9`, `4:3`, `1:1`, `3:4`, `9:16`. |
| **CFG & Negatives** | **CFG `1.0` — no negative prompt branch** | Never pass negative prompts; specify desired sharpness, anatomy, and motion affirmatively. |

---

## 2. Syntax Rules (Shots, Camera, Dialogue & Audio)

* **Exact Shot Timeline:** Always begin the timeline with **`[Shot 1]`** (starts at `0.00s` with **no** timestamp). Mark every subsequent cut with `[Shot 2] At 00:03.500, ...` using strictly increasing timestamps inside the total clip duration.
* **One Camera Move Per Shot:** Specify camera motion as `[Motion Type] + [Amplitude] + [Speed]` (e.g., *a slow, subtle push-in*; *a steady lateral tracking shot*). Combining conflicting camera moves inside one short shot warps spatial continuity.
* **Dialogue vs. On-Screen Text:** Wrap spoken dialogue in **`<d>...</d>`** tags preceded by a speaker label (never standard double quotes), and keep lines brief enough for natural pacing/breathing. Reserve straight double quotes (`"OPEN"`) strictly for verbatim on-screen text.
* **Language Rule:** Write structural field names and visual/audio directions in English; leave spoken dialogue, lyrics, and on-screen signage in their native language (11 languages supported stably).
* **Identity-Drift Guardrail (`Ref2VA`):** Binding `<Subject 1>` or `<Picture 1>` in `subject_definitions` does not automatically lock appearance across cuts — restate key wardrobe and facial traits in each shot description.

---

## 3. Base Mode Schema (`T2VA` / `I2VA` / `FL2VA`)

Place fields in this exact order (omit the alignment line for pure `T2VA`):

```text
For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.

integrated_multimodal_description: [Shot 1] ... [Shot 2] At 00:04.000, ...
overall_soundscape: [1-4 sentences: ambient noise, physical foley, non-verbal human sounds.]
non_diegetic_music: [1-3 sentences describing background score characters cannot hear, or N/A.]
```

---

## 4. Production-Ready Examples

### Example 1: Multi-Shot `T2VA` with Synchronized Dialogue (8–10 s, 24 FPS)
* **Config:** `T2VA` | `16:9` (768p or 2K) | 10 s | 24 FPS | CFG 1.0 (no negative)
```text
integrated_multimodal_description: [Shot 1] Eye-level 35mm medium shot inside a dimly lit coastal watchmaker's workshop lit by a warm 2800K brass desk lamp against cool 6500K rain-streaked window light. A slow, subtle push-in frames a 62-year-old master watchmaker in a charcoal tweed vest with pinched inner brows as his fingers set a tiny brass gear into an open pocket watch with micro-tweezers, producing a crisp metallic click. Watchmaker says softly: <d>Half a millimeter off, and the whole escapement stalls.</d> [Shot 2] At 00:05.000, the camera cuts to an extreme macro close-up locked steady on the movement as the balance wheel ticks cleanly to life beneath a brass plaque reading "EST. 1924", glass loupe edge softly defocused in the foreground.
overall_soundscape: Steady rain pattering against window glass, faint room tone, delicate metallic clicks of steel tweezers, and the crisp rhythmic ticking of a mechanical watch escapement.
non_diegetic_music: Minimal warm solo cello sustaining a quiet, contemplative low note that fades gently as the balance wheel begins ticking.
```

### Example 2: `I2VA` Single-Keyframe Animation (5 s, 24 FPS)
* **Config:** `I2VA` | `<Picture 1>` = opening frame | 5 s (124 frames) | 24 FPS | CFG 1.0
```text
For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.

integrated_multimodal_description: [Shot 1] Starting directly from the opening frame, a slow, steady handheld push-in follows the 36-year-old bookbinder in an olive waxed-cotton jacket as she turns the brass key in the weathered oak storefront lock beneath the sign reading "PRESS & BINDERY". Raindrops slide down the foreground awning edge while warm 2700K interior tungsten spills brighter onto the damp cobblestones as the door swings inward with a dry wooden creak.
overall_soundscape: Light evening rainfall on canvas and cobblestones, the metallic rattle of a brass key turning, a latch clicking open, and the low creak of heavy oak hinges.
non_diegetic_music: N/A
```

### Example 3: Full 6-Section `Ref2VA` (Character Image + Camera-Motion Video + Voice Audio)
* **Config:** `Ref2VA` | `<Picture 1>` (character), `<Video 1>` (camera pacing), `<Audio 1>` (voice timbre) | 8 s | 24 FPS
```text
subject_definitions:
<Subject 1> is a 29-year-old woman with short dark hair, sharp cheekbones, and an olive gabardine trench coat.
<Picture 1> provides the facial identity, hairstyle, and olive trench coat of <Subject 1>.
<Video 1> provides the smooth lateral tracking camera speed and framing rhythm.
<Audio 1> provides the calm, slightly husky vocal timbre for <Subject 1>.

summary:
<Subject 1> walks past glowing wet Tokyo alley shopfronts at dusk, glances toward the lens with a brief calm line of dialogue, and steps beneath a warm cafe awning.

retention_analysis:
<Picture 1>: fully_copy facial structure, short dark hair, and olive trench coat of <Subject 1>.
<Video 1>: reference lateral tracking camera speed and shoulder-level framing.
<Audio 1>: reference vocal timbre and measured cadence for <Subject 1>.

detailed_description:
[Shot 1] Shoulder-level 50mm steady lateral tracking shot moving right-to-left along a rain-wet Tokyo backstreet at 6800K blue-hour dusk. The 29-year-old woman with short dark hair in an olive gabardine trench coat (<Subject 1>) walks briskly past blurred neon reflections and a warm 2700K cafe window reading "ROASTERY". At 00:02.500, she turns her head slightly toward the camera with relaxed eyes and speaks calmly: <d>We made it before the downpour.</d> She then pulls her collar lightly and steps under the canvas awning as rain intensifies.

overall_soundscape: Brisk leather footsteps on wet asphalt, distant muffled city traffic, gentle rain turning heavier against a taut canvas awning, and a soft chime from the cafe doorway.

non_diegetic_music: Subtle lo-fi Rhodes electric piano chord progression mixed low beneath the street ambience.
```
