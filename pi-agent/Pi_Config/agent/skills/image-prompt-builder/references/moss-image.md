[← Back to Universal Prompt Builder Hub](../SKILL.md)

# MOSS-Image (OpenMOSS) Parameter & Layout Playbook

Engine-specific conditioning rules, sampling parameters, dense EN/ZH typography guidelines, and native JSON bounding-box layout control for **MOSS-Image** (Apache 2.0 5B single-stream DiT + frozen Qwen3.5-9B text encoder + FLUX.2 small VAE).

---

## 1. Checkpoints & Sampling Matrix

| Checkpoint / Mode | Role | Steps | CFG / Shift | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`MOSS-Image-SFT`** | Default production T2I, dense text, layouts | 50+ (25 fast) | CFG `3.0` (range `3.0–6.0`), Shift `5.0` | Instruction-tuned for sharp typography and spatial cohesion |
| **`MOSS-Image-Base`** | LoRA training & community fine-tuning | 50+ | CFG `3.0–6.0`, Shift `5.0` | Raw pretrained foundation checkpoint |
| **SLG Realism Tuning** | Enhanced micro-detail & photographic realism | 50+ | SLG scale `~3.0` (e.g. skip layer `22`) | Optional Skip Layer Guidance in ComfyUI / diffusers workflows |

* **Sampler:** Flow-matching `euler`.
* **CFG vs. Prompt Length:** Long, richly descriptive prompts perform best near **CFG `3.0`**; shorter prompts tolerate higher guidance (`4.5–6.0`).
* **Resolution Rule:** Target **1–2 MP** (e.g. `1024 × 1024`, `1536 × 1024`, `1024 × 1536`); both width and height **must be positive multiples of 16**.

---

## 2. Prompting Rules (Long-Form Prose & Bilingual Typography)

* **Up to ~4,000 Tokens:** Backed by Qwen3.5-9B, MOSS-Image excels at long, structured natural-language scene descriptions covering layout, typography hierarchy, lighting, and surface materials—avoid comma-separated keyword soup.
* **Always Quote Exact Text + Specify Placement:** Wrap every intended English or Chinese string in straight double quotes and anchor its spatial zone (e.g., *`with bold dark serif text reading "AUTUMN ROAST" centered across the top third`*). Unquoted text triggers pseudo-lettering.
* **Best-Fit Use Cases:** Posters, infographics, bilingual EN/ZH signage, UI mockups, handwritten notes, whiteboards, and multi-region layouts.

---

## 3. Native JSON Bounding-Box Layout Control

For deterministic placement of text blocks, objects, and characters, supply a structured JSON layout payload with `summary` and a flat `items` array (`label`: `"text"`, `"object"`, or `"character"`):

```json
{
  "width": 1536,
  "height": 1024,
  "bbox_coord_space": "abs",
  "bbox_format": "xyxy",
  "summary": {
    "caption": "Minimalist commercial product poster featuring a sage-green matte ceramic mug on warm oak under soft 5000K daylight with clean dark typography.",
    "meta": ["product poster", "minimalist", "commercial photography"],
    "canvas": "single"
  },
  "items": [
    {
      "label": "text",
      "caption": "Bold charcoal sans-serif headline centered near the top.",
      "text": "ARTISAN BREW",
      "bbox": [384, 96, 1152, 240]
    },
    {
      "label": "object",
      "caption": "Handmade matte ceramic coffee mug in sage-green glaze resting on a brushed oak table with soft contact shadow.",
      "bbox": [480, 320, 1056, 896]
    }
  ]
}
```

* **`bbox_coord_space` / `bbox_format`:** Use `"abs"` + `"xyxy"` (`[x_min, y_min, x_max, y_max]`) in standard pipelines, or `"abs_centralized"` + `"yxyx"` (`[y_min, x_min, y_max, x_max]` offset from canvas center) in templates that expect centered coordinates.
* **Multi-line Text:** Use literal `\n` inside `"text"` to control line breaks cleanly.

---

## 4. Production-Ready Natural-Language Exemplars

### Example 1: Bilingual Architectural Poster (`MOSS-Image-SFT`)
* **Config:** `3:4` (1024 × 1344) | 50 steps | CFG 3.0 | Shift 5.0 | `euler`
```text
Editorial architectural exhibition poster printed on textured off-white cotton paper. Centered in the upper quarter, crisp deep-navy grotesque lettering reads "TIMBER & LIGHT" with a smaller subtitle directly beneath reading "2026 KYOTO PAVILION" and the Chinese caption "木构与光影展". The lower two-thirds displays a sunlit cedar courtyard photographed on a 35mm f/4 lens, with sharp 5200K morning sunbeams casting geometric lattice shadows across raked pale gravel and a weathered stone water basin.
```

### Example 2: Technical Workshop Whiteboard & UI Schematic (`MOSS-Image-SFT`)
* **Config:** `16:9` (1536 × 864) | 50 steps | CFG 3.5 | Shift 5.0 | `euler`
```text
35mm f/3.5 candid documentary photograph of a glass-walled robotics lab whiteboard illuminated by 5000K overhead linear LEDs and a warm 3000K desk lamp on the right. Clean black, blue, and red dry-erase marker diagrams map a three-stage pipeline across the board from left to right: boxed headers reading "1. SENSOR FUSION", "2. POSE GRAPH", and "3. TORQUE CONTROL" connected by hand-drawn arrows, with small margin notes reading "latency < 4ms" and "IMU + LiDAR sync". A 31-year-old engineer in a dark gray crewneck stands at the right edge resting a blue marker against the lower tray, slightly turned toward the diagram while defocused lab oscilloscopes soften in the foreground bottom-left.
```
