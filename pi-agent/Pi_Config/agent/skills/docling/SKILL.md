---
name: docling
description: Convert PDF, DOCX, PPTX, HTML, EML, MSG, and images to clean Markdown, JSON, or RAG chunks (e.g. docling FILE --output DIR --no-ocr --image-export-mode placeholder).
---

# Docling Document Parsing & Format Routing Reference

Document extraction and layout analysis CLI for converting digital and scanned documents (PDF, DOCX, PPTX, HTML, AsciiDoc, images) into clean Markdown, Docling JSON, or context-aware RAG chunks. Enforces **Better-Fit Redirects** (diverting tabular spreadsheets and unsupported/LibreOffice-dependent formats to specialized tools) followed by a **standard-Docling-first funnel**, escalating to the local VLM wrapper only when standard digital or OCR pipelines fail.

---

## 1. Better-Fit Redirects, Escalation Funnel & Circuit Breakers

### Better-Fit Redirects (Run Before Stock `docling`)
- **Tabular Spreadsheets (`.xlsx`, `.xlsm`, `.xls`, `.xlsb`, `.ods`, `.csv`, `.tsv`):** Route `.xlsx`/`.csv`/`.tsv` to `duckdb` (`read_xlsx()` / `read_csv()`) or `mlr`; use `uv` (`python-calamine`) for legacy `.xls`/`.xlsb`/`.ods`. Reserve `docling` for visual-form or narrative spreadsheets.
- **Markup, XML & Legacy Office:** Route `.rtf`, `.rst`, `.org`, `.ipynb` to `pandoc FILE -t gfm --wrap=none --extract-media=DIR -o DIR/out.md` and structured `.xml` to `yq -p=xml -o=json FILE`. Legacy `.doc`/`.ppt` (and Docling's `.rtf`) fail locally because `soffice` is absent; convert to `.docx`/`.pptx` first.
- **Outlook `.msg` / `.eml` Emails:** Stock `docling` drops inline `cid:` images, HTML tables, and attachments. Run `uv run ~/.pi/agent/skills/docling/scripts/docling_email.py FILE --output DIR --extract-attachments` (add `--ocr-images` for screenshots, `--image-export-mode referenced|placeholder`, or `--eml-only` / `--save-eml`).

### 3-Tier Funnel & Circuit Breakers

| Tier / Rule | Trigger Condition & Hazard | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Tier 1: Standard (Default)** | Born-digital PDF, DOCX, PPTX, HTML, plain EML, EPUB, ODT, LaTeX, or visual-form XLSX | `docling FILE --output DIR --no-ocr --image-export-mode placeholder` (layout + TableFormer, skips OCR). |
| **Tier 2: OCR & Tables** | Ordinary scanned PDFs, raster images, or PDFs with garbled font glyph layers | `docling FILE --output DIR --ocr --table-mode accurate --image-export-mode placeholder` (add `--replace-broken-pdf-text` for broken fonts). |
| **Tier 3: Local VLM** | Handwritten forms, borderless tables, or complex scans where Tiers 1–2 drop text | Check `http://localhost:8080/v1/models` first, then run `uv run ~/.pi/agent/skills/docling/scripts/docling_vlm.py FILE --output DIR`. If offline or failing, immediately fall back to Tier 2. |
| **Base64 Context Flood** | Default embedded image mode inlines base64 URIs (50k–200k tokens) | Always pass `--image-export-mode placeholder` (or `referenced` for saved PNG crops). |
| **Absolute Output Link Trap** | Absolute `--output` paths emit non-portable file URIs with `referenced` images | Pass a relative `--output` path (e.g. `--output ./extracted`) so Markdown links stay relative. |
| **Declarative OCR Blindspot** | DOCX, PPTX, HTML, EPUB, and ODT use `SimplePipeline` and skip `--ocr` on embedded images | Export with `--image-export-mode referenced`, then run `docling --ocr` or `docling_vlm.py` on saved PNGs (for emails, use `docling_email.py --ocr-images`). |
| **Batch Stem Collisions** | Nested directory input writes flat `DIR/<stem>.md`, overwriting duplicate basenames | Convert colliding subdirectories into separate `--output` directories. |
| **Timeout & Corrupt PDFs** | Corrupt or 500-page PDFs hang or crash multi-page parser batches | Add `--document-timeout 120 --release-native-parser-memory 128`; on parser crash, retry with `--page-batch-size 1`. |

---

## 2. Extraction Engines, Output Formats & Wrapper Matrix

| Configuration | Flag / Script | Options / Syntax | Purpose / Behavioral Rule |
| :--- | :--- | :--- | :--- |
| **Output Format** | `--to` | `md`, `json`, `chunks`, `html`, `text`, `doctags` | Target export (`--to html_split_page --show-layout` for visual QA; `--output-file PATH` pins one file). |
| **RAG Chunks** | `--to chunks` | `--chunks-type hybrid`, `--chunks-max-tokens N` | Writes `DIR/STEM.chunks.jsonl` (`hybrid` default or `hierarchical`); keys: `chunk_index`, `text`, `raw_text`, `num_tokens`, `headings`, `page_numbers`, `doc_items`, `metadata`. |
| **Pipeline Mode** | `--pipeline` | `standard`, `native`, `vlm`, `asr` | `standard` (layout + TableFormer); `native` (fast C++ PDF text stream only). |
| **OCR Control** | `--ocr`, `--no-ocr` | Boolean (default: `--ocr`) | Pass `--no-ocr` on digital docs to skip OCR weights; use `--ocr` for scans. |
| **OCR Engine** | `--ocr-engine` | `auto`, `rapidocr`, `easyocr`, `tesseract` | Local OCR backend; pass `--ocr-lang iso:en,de` (`iso:` prefix) or engine-native tag. |
| **Broken PDF Fonts** | `--replace-broken-pdf-text` | Boolean flag | Replaces unmapped/garbled PDF font layers via OCR in `standard` pipeline. |
| **Table Fidelity** | `--table-mode` | `fast`, `accurate` | `accurate` (default) runs deep TableFormer for merged cells and complex tables. |
| **Image Handling** | `--image-export-mode` | `placeholder`, `referenced` | `placeholder` emits image comments; `referenced` saves external PNG crops. |
| **Accelerator** | `--device` | `auto`, `cuda`, `cpu`, `mps`, `xpu` | Compute backend (`auto` picks `cuda:0` when CUDA PyTorch is installed). |
| **Timeout / Memory** | `--document-timeout` | Seconds (e.g. `120`) | Per-doc timeout; pair with `--page-batch-size 4 --release-native-parser-memory 128`. |
| **Email Wrapper** | `~/.pi/agent/skills/docling/scripts/docling_email.py` | `--extract-attachments`, `--ocr-images`, `--ocr-min-size 120x60` | Converts `.msg`/`.eml` with inline `cid:` PNGs, HTML tables, RapidOCR on screenshots, and attachments (strips tracking pixels). |
| **VLM Wrapper** | `~/.pi/agent/skills/docling/scripts/docling_vlm.py` | `--vlm-url`, `--vlm-model`, `--vlm-api-model`, `--vlm-concurrency` | Calls `http://localhost:8080/v1/chat/completions` (`DOCLING_VLM_URL`); default `lightonocr3_4b` (also `lightonocr3_08b`, `gemma4-12b`), `--vlm-timeout 180`. |

---

## 3. Composite Examples

```bash
# 1. Digital conversion (fast layout + TableFormer; swap placeholder for referenced to save PNG crops)
docling manual.pdf --output ./extracted --no-ocr --image-export-mode placeholder
head -n 25 ./extracted/manual.md

# 2. RAG chunks export (.chunks.jsonl) + bounded jq inspection (pairs with pii-detection or RAG indexing)
docling manual.pdf --output ./extracted --no-ocr --to chunks --chunks-type hybrid --chunks-max-tokens 512
jq -c '{chunk_index, page_numbers, headings, num_tokens, text: .text[:120]}' ./extracted/manual.chunks.jsonl | head -n 10

# 3. Scanned document or complex table extraction (local RapidOCR + accurate TableFormer)
docling scanned_report.pdf --output ./extracted --ocr --ocr-engine rapidocr --table-mode accurate --image-export-mode referenced
head -n 25 ./extracted/scanned_report.md

# 4. Tier 3 VLM escalation with POSIX endpoint check (falls back to Tier 2 if localhost:8080 is down)
curl -sf --max-time 2 http://localhost:8080/v1/models >/dev/null \
  && uv run ~/.pi/agent/skills/docling/scripts/docling_vlm.py certificate.pdf --output ./extracted \
  || docling certificate.pdf --output ./extracted --ocr --table-mode accurate --image-export-mode placeholder
head -n 25 ./extracted/certificate.md

# 5. Batch directory processing with format filter, timeout, and memory safeguards
docling ./contracts --output ./extracted --from pdf --document-timeout 90 --page-batch-size 2 --no-ocr --num-threads 8

# 6. Outlook .msg or .eml with inline PNGs, screenshot OCR, HTML tables, and extracted attachments
uv run ~/.pi/agent/skills/docling/scripts/docling_email.py notice.msg --output ./extracted --extract-attachments --ocr-images
head -n 25 ./extracted/notice.md
```

```powershell
# PowerShell 5.1 equivalent for Example 4 (Tier 3 VLM endpoint probe + Tier 2 fallback)
curl.exe -sf --max-time 2 http://localhost:8080/v1/models | Out-Null
if ($LASTEXITCODE -eq 0) { uv run "$HOME\.pi\agent\skills\docling\scripts\docling_vlm.py" certificate.pdf --output ./extracted } `
else { docling certificate.pdf --output ./extracted --ocr --table-mode accurate --image-export-mode placeholder }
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
