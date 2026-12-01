---
name: docling
description: Docling is a document converter to extract clean Markdown or JSON from PDF, DOCX, PPTX, XLSX, HTML, EML, MSG, and images (e.g. docling FILE --output DIR --no-ocr --image-export-mode placeholder).
---

# Docling Document Parsing & Format Routing Reference

Document extraction and layout analysis CLI for converting digital and scanned documents (PDF, DOCX, PPTX, HTML, AsciiDoc, images) into clean Markdown, Docling JSON, or context-aware RAG chunks. Enforces a **pre-flight format bypass** (diverting tabular spreadsheets and unsupported formats to specialized skills/tools) followed by a **standard-Docling-first funnel**, escalating to the local VLM wrapper script only when standard digital or OCR pipelines fail on complex layouts.

---

## 1. Execution Primitives, Pre-Flight Bypasses & Circuit Breakers

| Tier / Rule | Trigger Condition & Operational Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Spreadsheets & Tabular** | Tabular `.xlsx`, `.xlsm`, `.xls`, `.xlsb`, `.ods`, `.csv`, `.tsv` where Markdown tables waste tokens and lose types or sheets | Route `.xlsx`/`.csv`/`.tsv` to `duckdb` (`read_xlsx()` / `read_csv()`) or `mlr`; use `uv` (`python-calamine`) for legacy `.xls`/`.xlsb`/`.ods`. Only use `docling` on spreadsheets that are visual forms or narrative layouts. |
| **Unsupported Formats** | Rich markup or legacy binary Office unsupported or requiring LibreOffice (`.rtf`, `.rst`, `.org`, `.ipynb`, `.doc`, `.ppt`) or structured `.xml` | Route markup (`.rtf`, `.rst`, `.org`, `.ipynb`) to `pandoc FILE -t gfm --wrap=none --extract-media=DIR -o DIR/out.md` and structured `.xml` to `yq -p=xml -o=json FILE`. Legacy binary `.doc`/`.ppt` fail locally because `soffice` is not installed; convert to `.docx`/`.pptx` first or use a dedicated extractor. |
| **Emails with Images / Attachments** | Outlook `.msg` or `.eml` emails (stock `docling` drops inline `cid:` images, HTML tables, and attachment payloads) | Use `uv run ~/.pi/agent/skills/docling/scripts/docling_email.py FILE --output DIR --extract-attachments` (handles `.msg` and `.eml`, preserves inline images via `--image-export-mode referenced` or `placeholder`, extracts attachments; add `--ocr-images` to OCR inline/attached screenshots or `--eml-only` / `--save-eml` to emit raw `.eml`). |
| **Tier 1: Standard (Default)** | Born-digital PDF, DOCX, PPTX, HTML, plain text EML, EPUB, ODT, LaTeX, or visual-form XLSX with selectable text | `docling FILE --output DIR --no-ocr --image-export-mode placeholder` (layout + TableFormer, skips OCR) |
| **Tier 2: OCR & Tables** | Ordinary scanned PDFs, raster images, or PDFs with broken font glyph mappings | `docling FILE --output DIR --ocr --table-mode accurate --image-export-mode placeholder` (or add `--replace-broken-pdf-text`) |
| **Tier 3: Highest Quality OCR** | Visually complex images, handwritten forms, borderless tables, or scans where Tiers 1–2 drop text or scramble columns | `uv run ~/.pi/agent/skills/docling/scripts/docling_vlm.py FILE --output DIR` |
| **Base64 Context Flooding** | Default embedded image mode inlines base64 URIs, consuming 50k–200k tokens | Always pass `--image-export-mode placeholder` (or `referenced` for saved PNG crops) |
| **Absolute Output Link Trap** | Passing an absolute `--output` path with `--image-export-mode referenced` emits non-portable `file:///` image links in stock `docling` | Pass a relative `--output` path (e.g. `--output ./extracted`) so Markdown links stay relative (`<stem>_artifacts/...`). |
| **Declarative OCR Blindspot** | DOCX, PPTX, HTML, EPUB, and ODT run on `SimplePipeline` and ignore `--ocr` on embedded screenshots | Export with `--image-export-mode referenced`, then run `docling --ocr` or `uv run ~/.pi/agent/skills/docling/scripts/docling_vlm.py` on any saved PNG containing text (for emails, use `uv run ~/.pi/agent/skills/docling/scripts/docling_email.py FILE --output DIR --ocr-images`). |
| **Batch Stem Collisions** | Converting a nested directory writes outputs flat into `--output DIR/<stem>.md`, overwriting duplicate filenames from different subfolders | Convert colliding subdirectories to separate `--output` directories. |
| **Long Document Timeout** | Corrupt or 500-page files hang subshell processes | Add `--document-timeout 120 --release-native-parser-memory 128` |
| **Corrupt PDF Circuit Breaker** | Complex multi-column PDFs trigger parser crashes | If conversion fails, reduce batch size: `docling FILE --page-batch-size 1 --output DIR` |


---

## 2. Extraction Engines, Output Formats & VLM Escalation Matrix

| Configuration | Flag / Parameter | Options / Syntax | Purpose / Behavioral Rule |
| :--- | :--- | :--- | :--- |
| **Output Format** | `--to` | `md`, `json`, `chunks`, `html`, `text`, `doctags` | Target export (`--to html_split_page --show-layout` for side-by-side visual QA).|
| **Pipeline Mode** | `--pipeline` | `standard`, `native`, `vlm`, `asr` | `standard` (default layout + TableFormer); `native` (fast C++ PDF text stream only). |
| **OCR Control** | `--ocr`, `--no-ocr` | Boolean toggle (Default: `--ocr`) | Pass `--no-ocr` on digital docs to avoid OCR weight downloads; use `--ocr` for scans. |
| **OCR Engine** | `--ocr-engine` | `auto`, `rapidocr`, `easyocr`, `tesseract` | Selects local OCR backend and language: `--ocr-lang en,de,fr`. |
| **Broken PDF Fonts** | `--replace-broken-pdf-text` | Boolean flag | Replaces garbled unmapped PDF font layers with OCR automatically in `standard` pipeline. |
| **Table Fidelity** | `--table-mode` | `fast`, `accurate` | `accurate` (default) invokes deep TableFormer for merged cells and complex tables. |
| **Image Handling** | `--image-export-mode` | `placeholder`, `referenced` | `placeholder` emits markdown comments; `referenced` writes external PNG files. |
| **Accelerator Device** | `--device` | `auto`, `cuda`, `cpu`, `mps`, `xpu` | Selects compute backend (`auto` resolves to `cuda:0` when CUDA PyTorch is installed). |
| **Timeout & Memory** | `--document-timeout` | Seconds (e.g. `120`) | Per-document timeout; pair with `--page-batch-size 4 --release-native-parser-memory 128`. |
| **Rich Email Wrapper** | `~/.pi/agent/skills/docling/scripts/docling_email.py` | `--extract-attachments`, `--ocr-images`, `--ocr-min-size 120x60` | Converts `.msg`/`.eml` with inline `cid:` images as Docling `PictureItem`s, HTML tables, optional local RapidOCR on screenshots, and extracted attachments (strips remote tracking pixels by default). |
| **Highest Quality OCR** | `~/.pi/agent/skills/docling/scripts/docling_vlm.py` | `--vlm-model lightonocr3_4b` | Routes complex/scanned docs to local `http://localhost:8080` (`lightonocr3_4b`, `lightonocr3_08b`, `gemma4-12b`) for complex OCR tasks. |

---

## 3. Examples

```bash
# Example 1: Default digital conversion (Fast layout + TableFormer without OCR weight downloads)
docling manual.pdf --output ./extracted --no-ocr --image-export-mode placeholder
head -n 25 ./extracted/manual.md

# Example 2: Default digital conversion (Fast layout + TableFormer without OCR weight downloads) and extracted images
docling manual.pdf --output ./extracted --no-ocr --image-export-mode referenced
head -n 25 ./extracted/manual.md

# Example 3: Standard scanned document or complex table extraction (Local OCR + accurate TableFormer)
docling scanned_report.pdf --output ./extracted --ocr --ocr-engine rapidocr --table-mode accurate --image-export-mode referenced
head -n 25 ./extracted/scanned_report.md

# Example 4: Last-resort local VLM escalation (Only when Stages 1-2 fail on complex forms, certificates, or borderless layouts)
uv run ~/.pi/agent/skills/docling/scripts/docling_vlm.py certificate.pdf --output ./extracted
head -n 25 ./extracted/certificate.md

# Example 5: Large batch directory processing with memory & timeout safeguards
docling ./contracts --output ./extracted --from pdf --document-timeout 90 --page-batch-size 2 --no-ocr --num-threads 8

# Example 6: Convert Outlook .msg or .eml with inline images (referenced PNGs), optional screenshot OCR, HTML tables, and extracted attachments
uv run ~/.pi/agent/skills/docling/scripts/docling_email.py notice.msg --output ./extracted --extract-attachments --ocr-images
head -n 25 ./extracted/notice.md
```

---

## 4. Appendix: GPU Verification & Recovery (NVIDIA / AMD / Intel / Apple)

Running `uv tool upgrade docling` overwrites GPU wheels with CPU-only PyPI builds (`torch`, `onnxruntime`). Verify and restore GPU acceleration in the `docling` tool venv (`DOCLING_PY` = `$(uv tool dir)/docling/Scripts/python.exe` on Windows or `.../bin/python` on Linux/macOS):

```bash
# 1. Verify PyTorch (CUDA/ROCm/XPU/MPS), Docling auto-device (expect cuda:0, xpu, or mps), and ONNX GPU providers
DOCLING_PY="$(uv tool dir)/docling/Scripts/python.exe"
"$DOCLING_PY" -c "import torch, onnxruntime as ort; from docling.utils.accelerator_utils import decide_device; print('torch:', torch.__version__, 'cuda_or_rocm:', torch.cuda.is_available(), 'xpu:', hasattr(torch, 'xpu') and torch.xpu.is_available(), 'mps:', hasattr(torch.backends, 'mps') and torch.backends.mps.is_available(), 'decide:', decide_device('auto'), 'ort:', ort.get_available_providers())"

# 2. If decide is cpu, reinstall PyTorch with auto-detected GPU backend (or pin cu128 / rocm6.4 / xpu)
uv pip install --python "$DOCLING_PY" --reinstall --torch-backend=auto torch torchvision

# 3. Swap CPU onnxruntime for vendor GPU package (NVIDIA: onnxruntime-gpu | AMD/Intel Win: onnxruntime-directml | Intel: onnxruntime-openvino)
uv pip uninstall --python "$DOCLING_PY" onnxruntime
uv pip install --python "$DOCLING_PY" onnxruntime-gpu "extract-msg>=0.55"

# 4. Safe GPU-preserving upgrade (replace onnxruntime-gpu with onnxruntime-directml or onnxruntime-openvino for AMD/Intel)
uv tool install --upgrade --torch-backend=auto --with onnxruntime-gpu --with "extract-msg>=0.55" docling
```
