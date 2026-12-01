#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Unit & integration tests for pi-agent/Pi_Config/agent/skills/docling/scripts/docling_vlm.py.

Automatically bootstraps into the installed `docling` uv tool Python.
Run with:
    uv run pi-agent/Pi_Config/agent/skills/docling/scripts/test_docling_vlm.py
"""

from __future__ import annotations

import copy
import http.server
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request


def _find_docling_python() -> Path | None:
    candidates: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "uv" / "tools" / "docling" / "Scripts" / "python.exe")
    home = Path.home()
    candidates.extend(
        [
            home / "AppData" / "Roaming" / "uv" / "tools" / "docling" / "Scripts" / "python.exe",
            home / ".local" / "share" / "uv" / "tools" / "docling" / "bin" / "python",
        ]
    )
    for c in candidates:
        if c.is_file():
            return c
    if shutil.which("uv"):
        try:
            res = subprocess.run(
                ["uv", "tool", "dir"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            tool_dir = Path(res.stdout.strip())
            for c in (
                tool_dir / "docling" / "Scripts" / "python.exe",
                tool_dir / "docling" / "bin" / "python",
            ):
                if c.is_file():
                    return c
        except Exception:
            pass
    return None


try:
    import docling  # noqa: F401
except ModuleNotFoundError:
    docling_py = _find_docling_python()
    if docling_py is None:
        sys.stderr.write("Error: docling uv tool Python not found.\n")
        sys.exit(1)
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "PYTHONHOME",
            "PYTHONPATH",
            "VIRTUAL_ENV",
            "UV_INTERNAL__PYTHONHOME",
            "__PYVENV_LAUNCHER__",
        )
    }
    sys.exit(subprocess.run([str(docling_py), __file__, *sys.argv[1:]], env=clean_env).returncode)


from PIL import Image, ImageDraw, ImageFont
from docling.datamodel.pipeline_options import VlmConvertOptions
from docling.datamodel.vlm_engine_options import ApiVlmEngineOptions, VlmEngineType
from docling.models.inference_engines.vlm.api_openai_compatible_engine import ApiVlmEngine
from docling.models.inference_engines.vlm.base import VlmEngineOutput
from docling.pipeline.vlm_pipeline import ResponseFormat


# Never write __pycache__ into the synced skill scripts/ directory.
sys.dont_write_bytecode = True

_SCRIPT_PATH = Path(__file__).resolve().parent / "docling_vlm.py"
_SPEC = importlib.util.spec_from_file_location("docling_vlm", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
docling_vlm = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(docling_vlm)


def _make_sample_png(path: Path, text: str = "INVOICE 42", size: tuple[int, int] = (320, 120)) -> Path:
    img = Image.new("RGB", size, color="white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 45), text, fill="black")
    img.save(path, format="PNG")
    return path


def _make_readable_document_png(path: Path) -> Path:
    """Render a crisp, high-contrast document image suitable for real VLM OCR."""
    img = Image.new("RGB", (900, 420), color="white")
    draw = ImageDraw.Draw(img)

    try:
        title_font = ImageFont.load_default(size=36)
        body_font = ImageFont.load_default(size=24)
    except TypeError:  # Older Pillow fallback
        title_font = ImageFont.load_default()
        body_font = ImageFont.load_default()

    draw.text((40, 35), "QUARTERLY INVOICE #99412", fill="black", font=title_font)
    draw.line((40, 95, 860, 95), fill="black", width=2)
    draw.text((40, 120), "Customer: Acme Robotics", fill="black", font=body_font)
    draw.text((40, 165), "Date: 2026-12-01", fill="black", font=body_font)
    draw.text((40, 225), "Item                 Qty      Amount", fill="black", font=body_font)
    draw.line((40, 265, 860, 265), fill="black", width=1)
    draw.text((40, 285), "Sensor Module         2      $450.00", fill="black", font=body_font)
    draw.text((40, 335), "Total Due: $450.00", fill="black", font=body_font)

    img.save(path, format="PNG")
    return path


def _query_live_vlm_models(vlm_url: str, timeout: float = 2.0) -> set[str] | None:
    """Return available model IDs from the live OpenAI-compatible server, or None if unreachable."""
    if os.environ.get("DOCLING_VLM_SKIP_LIVE") == "1":
        return None
    parsed = urllib.parse.urlsplit(vlm_url)
    models_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/v1/models", "", ""))
    try:
        with urllib.request.urlopen(models_url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
        return {item["id"] for item in payload.get("data", []) if isinstance(item, dict) and "id" in item}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


class _MockOpenAIVlmServer:
    """In-process OpenAI-compatible /v1/chat/completions server for E2E CLI tests."""

    def __init__(self, response_text: str) -> None:
        self.response_text = response_text
        self.requests: list[dict[str, Any]] = []
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                payload = json.loads(raw.decode("utf-8"))
                outer.requests.append({"path": self.path, "body": payload})

                resp = {
                    "id": "chatcmpl-test-1",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": payload.get("model", "mock-model"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": outer.response_text},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 18, "total_tokens": 30},
                }
                encoded = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}/v1/chat/completions"

    def __enter__(self) -> _MockOpenAIVlmServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class TestFindDoclingPython(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="test_docling_vlm_py_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_finds_python_from_appdata_env(self) -> None:
        fake_py = self.tmp / "uv" / "tools" / "docling" / "Scripts" / "python.exe"
        fake_py.parent.mkdir(parents=True)
        fake_py.write_bytes(b"")

        with (
            mock.patch.dict(os.environ, {"APPDATA": str(self.tmp)}, clear=False),
            mock.patch.object(Path, "home", return_value=self.tmp / "empty_home"),
        ):
            self.assertEqual(docling_vlm._find_docling_python(), fake_py)

    def test_falls_back_to_home_unix_path(self) -> None:
        fake_home = self.tmp / "home"
        fake_py = fake_home / ".local" / "share" / "uv" / "tools" / "docling" / "bin" / "python"
        fake_py.parent.mkdir(parents=True)
        fake_py.write_bytes(b"")

        env = {k: v for k, v in os.environ.items() if k != "APPDATA"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(Path, "home", return_value=fake_home),
        ):
            self.assertEqual(docling_vlm._find_docling_python(), fake_py)

    def test_falls_back_to_uv_tool_dir_and_handles_missing_uv(self) -> None:
        tool_dir = self.tmp / "custom_uv_tools"
        fake_py = tool_dir / "docling" / "bin" / "python"
        fake_py.parent.mkdir(parents=True)
        fake_py.write_bytes(b"")

        env = {k: v for k, v in os.environ.items() if k != "APPDATA"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(Path, "home", return_value=self.tmp / "empty_home"),
            mock.patch.object(docling_vlm.shutil, "which", return_value="/usr/bin/uv"),
            mock.patch.object(
                docling_vlm.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(["uv", "tool", "dir"], 0, stdout=f"{tool_dir}\n", stderr=""),
            ),
        ):
            self.assertEqual(docling_vlm._find_docling_python(), fake_py)

        # When neither paths nor uv exist (or uv fails), returns None cleanly.
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(Path, "home", return_value=self.tmp / "empty_home"),
            mock.patch.object(docling_vlm.shutil, "which", return_value=None),
        ):
            self.assertIsNone(docling_vlm._find_docling_python())

        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(Path, "home", return_value=self.tmp / "empty_home"),
            mock.patch.object(docling_vlm.shutil, "which", return_value="/usr/bin/uv"),
            mock.patch.object(docling_vlm.subprocess, "run", side_effect=OSError("uv boom")),
        ):
            self.assertIsNone(docling_vlm._find_docling_python())


class TestStripCustomFlags(unittest.TestCase):
    def _clean_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("DOCLING_VLM_API_MODEL", "DOCLING_VLM_CONCURRENCY")
        }
        if extra:
            env.update(extra)
        return env

    def test_defaults_when_no_wrapper_flags_given(self) -> None:
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cleaned, url, model, api_model, timeout, conc, temp = docling_vlm._strip_custom_flags(
                ["scan.pdf", "--output", "./out"]
            )

        self.assertEqual(cleaned, ["scan.pdf", "--output", "./out"])
        self.assertEqual(url, docling_vlm.DEFAULT_VLM_URL)
        self.assertEqual(model, docling_vlm.DEFAULT_VLM_MODEL)
        self.assertIsNone(api_model)
        self.assertEqual(timeout, docling_vlm.DEFAULT_VLM_TIMEOUT)
        self.assertEqual(conc, docling_vlm.MODEL_DEFAULT_CONCURRENCY.get(docling_vlm.DEFAULT_VLM_MODEL, 1))
        self.assertIsNone(temp)

    def test_strips_separate_and_equals_wrapper_flags_while_keeping_vlm_model(self) -> None:
        argv = [
            "report.pdf",
            "--vlm-url",
            "http://127.0.0.1:9000/v1/chat/completions",
            "--vlm-api-model=custom-served-id",
            "--vlm-timeout",
            "95.5",
            "--vlm-concurrency=6",
            "--vlm-temperature",
            "0.25",
            "--vlm-model",
            "lightonocr3_08b",
            "--output",
            "./out",
        ]
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cleaned, url, model, api_model, timeout, conc, temp = docling_vlm._strip_custom_flags(argv)

        self.assertEqual(cleaned, ["report.pdf", "--vlm-model", "lightonocr3_08b", "--output", "./out"])
        self.assertEqual(url, "http://127.0.0.1:9000/v1/chat/completions")
        self.assertEqual(model, "lightonocr3_08b")
        self.assertEqual(api_model, "custom-served-id")
        self.assertEqual(timeout, 95.5)
        self.assertEqual(conc, 6)
        self.assertEqual(temp, 0.25)

    def test_equals_syntax_for_all_flags(self) -> None:
        argv = [
            "--vlm-url=http://localhost:7777/v1/chat/completions",
            "--vlm-api-model",
            "gemma4-12b",
            "--vlm-timeout=45",
            "--vlm-concurrency",
            "2",
            "--vlm-temperature=0.0",
            "--vlm-model=gemma_12b",
            "doc.pdf",
        ]
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cleaned, url, model, api_model, timeout, conc, temp = docling_vlm._strip_custom_flags(argv)

        self.assertEqual(cleaned, ["--vlm-model=gemma_12b", "doc.pdf"])
        self.assertEqual(url, "http://localhost:7777/v1/chat/completions")
        self.assertEqual(model, "gemma_12b")
        self.assertEqual(api_model, "gemma4-12b")
        self.assertEqual(timeout, 45.0)
        self.assertEqual(conc, 2)
        self.assertEqual(temp, 0.0)

    def test_concurrency_resolution_precedence(self) -> None:
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            # Model-specific defaults
            self.assertEqual(docling_vlm._strip_custom_flags(["--vlm-model", "lightonocr3_4b"])[5], 4)
            self.assertEqual(docling_vlm._strip_custom_flags(["--vlm-model", "lightonocr3_08b"])[5], 8)
            self.assertEqual(docling_vlm._strip_custom_flags(["--vlm-model", "gemma4-12b"])[5], 1)
            self.assertEqual(docling_vlm._strip_custom_flags(["--vlm-model", "unknown_model"])[5], 1)

            # api_model_override checked before model
            self.assertEqual(
                docling_vlm._strip_custom_flags(
                    ["--vlm-model", "unknown_preset", "--vlm-api-model", "lightonocr3_08b"]
                )[5],
                8,
            )
            # Unknown api_model_override falls back to model default
            self.assertEqual(
                docling_vlm._strip_custom_flags(
                    ["--vlm-model", "lightonocr3_4b", "--vlm-api-model", "custom-alias"]
                )[5],
                4,
            )

        # Environment overrides model defaults, CLI flag overrides environment
        with mock.patch.dict(
            os.environ,
            self._clean_env({"DOCLING_VLM_CONCURRENCY": "3", "DOCLING_VLM_API_MODEL": "env-model"}),
            clear=True,
        ):
            _, _, _, api_model, _, conc, _ = docling_vlm._strip_custom_flags(["--vlm-model", "lightonocr3_08b"])
            self.assertEqual(api_model, "env-model")
            self.assertEqual(conc, 3)

            _, _, _, api_model_cli, _, conc_cli, _ = docling_vlm._strip_custom_flags(
                ["--vlm-api-model", "cli-model", "--vlm-concurrency", "9"]
            )
            self.assertEqual(api_model_cli, "cli-model")
            self.assertEqual(conc_cli, 9)

    def test_dangling_custom_flag_without_value_does_not_crash(self) -> None:
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            cleaned, url, *_ = docling_vlm._strip_custom_flags(["doc.pdf", "--vlm-url"])
        self.assertEqual(cleaned, ["doc.pdf", "--vlm-url"])
        self.assertEqual(url, docling_vlm.DEFAULT_VLM_URL)


class TestThinkBlockRegex(unittest.TestCase):
    def test_strips_xml_think_and_gemma_channel_thought_blocks(self) -> None:
        xml_sample = "<think>\nStep 1: inspect table.\nStep 2: format GFM.\n</think>\n\n# Heading\n\nBody."
        self.assertEqual(docling_vlm._THINK_BLOCK_RE.sub("", xml_sample).strip(), "# Heading\n\nBody.")

        gemma_sample = "<|channel>thought\nAnalyzing layout...\nDone.\n<channel|>\n\n| A | B |\n|---|---|\n| 1 | 2 |"
        self.assertEqual(
            docling_vlm._THINK_BLOCK_RE.sub("", gemma_sample).strip(),
            "| A | B |\n|---|---|\n| 1 | 2 |",
        )

        mixed_sample = "<think>first</think>  <|channel>thought\nsecond<channel|>  Final answer  "
        self.assertEqual(docling_vlm._THINK_BLOCK_RE.sub("", mixed_sample).strip(), "Final answer")

        plain_sample = "  # Clean Markdown\n\nNo thinking tags here.  "
        self.assertEqual(docling_vlm._THINK_BLOCK_RE.sub("", plain_sample).strip(), "# Clean Markdown\n\nNo thinking tags here.")


class TestPresetAndLocalVlmConfiguration(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_presets = dict(VlmConvertOptions._presets)
        self._orig_supported_engines = {
            k: copy.copy(v.model_spec.supported_engines)
            for k, v in VlmConvertOptions._presets.items()
        }
        self._orig_from_preset = VlmConvertOptions.from_preset
        self._orig_predict_batch = ApiVlmEngine.predict_batch

    def tearDown(self) -> None:
        VlmConvertOptions._presets.clear()
        VlmConvertOptions._presets.update(self._orig_presets)
        for k, engines in self._orig_supported_engines.items():
            VlmConvertOptions._presets[k].model_spec.supported_engines = engines
        VlmConvertOptions.from_preset = self._orig_from_preset  # type: ignore[method-assign]
        ApiVlmEngine.predict_batch = self._orig_predict_batch  # type: ignore[method-assign]

    def test_register_dynamic_preset_creates_unknown_and_enables_api_on_existing(self) -> None:
        custom_id = "unit_test_custom_vlm_99"
        url = "http://localhost:9999/v1/chat/completions"

        docling_vlm._register_dynamic_preset(custom_id, url)
        self.assertIn(custom_id, VlmConvertOptions._presets)
        preset = VlmConvertOptions._presets[custom_id]
        self.assertEqual(preset.preset_id, custom_id)
        self.assertIn(url, preset.description)
        self.assertEqual(preset.model_spec.prompt, docling_vlm.DEFAULT_VLM_PROMPT)
        self.assertEqual(preset.model_spec.response_format, ResponseFormat.MARKDOWN)
        self.assertEqual(preset.model_spec.supported_engines, {VlmEngineType.API})
        self.assertEqual(preset.model_spec.temperature, 0.0)
        self.assertEqual(preset.model_spec.max_new_tokens, 4096)
        self.assertEqual(preset.scale, 2.0)
        self.assertEqual(preset.default_engine_type, VlmEngineType.API)

        # Existing preset with restricted engines (gemma_12b only has MLX by default) gets API added.
        self.assertNotIn(VlmEngineType.API, VlmConvertOptions._presets["gemma_12b"].model_spec.supported_engines)
        docling_vlm._register_dynamic_preset("gemma_12b", url)
        self.assertIn(VlmEngineType.API, VlmConvertOptions._presets["gemma_12b"].model_spec.supported_engines)

        # Existing preset with supported_engines=None (lightonocr3_4b) stays None safely.
        self.assertIsNone(VlmConvertOptions._presets["lightonocr3_4b"].model_spec.supported_engines)
        docling_vlm._register_dynamic_preset("lightonocr3_4b", url)
        self.assertIsNone(VlmConvertOptions._presets["lightonocr3_4b"].model_spec.supported_engines)

    def test_configure_local_vlm_patches_from_preset_and_api_model_mapping(self) -> None:
        url = "http://127.0.0.1:8123/v1/chat/completions"
        docling_vlm._configure_local_vlm(
            url=url,
            model="lightonocr3_4b",
            api_model_override=None,
            timeout=120.0,
            concurrency=4,
            temperature=None,
        )

        # Default preset binding without temperature
        opts_default = VlmConvertOptions.from_preset("lightonocr3_4b")
        self.assertIsInstance(opts_default.engine_options, ApiVlmEngineOptions)
        self.assertEqual(str(opts_default.engine_options.url), url)
        self.assertEqual(opts_default.engine_options.timeout, 120.0)
        self.assertEqual(opts_default.engine_options.concurrency, 4)
        self.assertEqual(
            opts_default.engine_options.params,
            {"model": "lightonocr3_4b", "chat_template_kwargs": {"enable_thinking": False}},
        )

        # Special gemma_12b -> gemma4-12b mapping when no api_model_override is set
        opts_gemma = VlmConvertOptions.from_preset("gemma_12b")
        self.assertEqual(opts_gemma.engine_options.params["model"], "gemma4-12b")

        # Dynamic unknown preset registered on-demand inside from_preset
        opts_custom = VlmConvertOptions.from_preset("brand_new_ocr_vlm")
        self.assertEqual(opts_custom.engine_options.params["model"], "brand_new_ocr_vlm")
        self.assertIn("brand_new_ocr_vlm", VlmConvertOptions._presets)

        # Caller-provided engine_options are respected untouched
        explicit = ApiVlmEngineOptions(
            runtime_type=VlmEngineType.API,
            url="http://127.0.0.1:9999/v1/chat/completions",
            params={"model": "caller-explicit"},
            timeout=10.0,
            concurrency=1,
        )
        opts_explicit = VlmConvertOptions.from_preset("lightonocr3_4b", engine_options=explicit)
        self.assertEqual(opts_explicit.engine_options.params["model"], "caller-explicit")
        self.assertEqual(opts_explicit.engine_options.timeout, 10.0)

    def test_configure_local_vlm_applies_api_model_override_and_zero_temperature(self) -> None:
        docling_vlm._configure_local_vlm(
            url="http://127.0.0.1:8080/v1/chat/completions",
            model="gemma_12b",
            api_model_override="custom-gemma-quant",
            timeout=60.0,
            concurrency=2,
            temperature=0.0,
        )
        opts = VlmConvertOptions.from_preset("gemma_12b")
        self.assertEqual(opts.engine_options.params["model"], "custom-gemma-quant")
        self.assertEqual(opts.engine_options.params["temperature"], 0.0)
        self.assertEqual(opts.engine_options.concurrency, 2)

    def test_configure_local_vlm_strips_thinking_blocks_in_predict_batch(self) -> None:
        fake_outputs = [
            VlmEngineOutput(
                text="<think>reasoning</think>\n\n# Page 1",
                stop_reason="stop",
                metadata={"tokens": 10},
            ),
            VlmEngineOutput(
                text="<|channel>thought\nchecking table<channel|>\n| Col |\n|---|\n| Val |",
                stop_reason="stop",
                metadata={"tokens": 15},
            ),
            VlmEngineOutput(text="", stop_reason="stop", metadata={}),
        ]

        def fake_predict_batch(_self: Any, _input_batch: Any) -> list[VlmEngineOutput]:
            return fake_outputs

        ApiVlmEngine.predict_batch = fake_predict_batch  # type: ignore[method-assign]
        docling_vlm._configure_local_vlm(
            url="http://127.0.0.1:8080/v1/chat/completions",
            model="lightonocr3_4b",
            api_model_override=None,
            timeout=180.0,
            concurrency=4,
            temperature=None,
        )

        cleaned = ApiVlmEngine.predict_batch(object(), ["dummy-input"])  # type: ignore[arg-type]
        self.assertEqual(cleaned[0].text, "# Page 1")
        self.assertEqual(cleaned[0].metadata, {"tokens": 10})
        self.assertEqual(cleaned[1].text, "| Col |\n|---|\n| Val |")
        self.assertEqual(cleaned[2].text, "")


class TestMainCliDispatch(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_argv = list(sys.argv)
        self._orig_presets = dict(VlmConvertOptions._presets)
        self._orig_supported_engines = {
            k: copy.copy(v.model_spec.supported_engines)
            for k, v in VlmConvertOptions._presets.items()
        }
        self._orig_from_preset = VlmConvertOptions.from_preset
        self._orig_predict_batch = ApiVlmEngine.predict_batch

    def tearDown(self) -> None:
        sys.argv = self._orig_argv
        VlmConvertOptions._presets.clear()
        VlmConvertOptions._presets.update(self._orig_presets)
        for k, engines in self._orig_supported_engines.items():
            VlmConvertOptions._presets[k].model_spec.supported_engines = engines
        VlmConvertOptions.from_preset = self._orig_from_preset  # type: ignore[method-assign]
        ApiVlmEngine.predict_batch = self._orig_predict_batch  # type: ignore[method-assign]

    def _run_main_capturing_argv(self, cli_args: list[str], env: dict[str, str] | None = None) -> list[str]:
        captured: list[str] = []

        def fake_app() -> None:
            captured.extend(sys.argv)

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("DOCLING_VLM_API_MODEL", "DOCLING_VLM_CONCURRENCY")
        }
        if env:
            clean_env.update(env)

        with (
            mock.patch.dict(os.environ, clean_env, clear=True),
            mock.patch.object(sys, "argv", ["docling_vlm.py", *cli_args]),
            mock.patch("docling.cli.main.app", side_effect=fake_app),
        ):
            docling_vlm.main()
        return captured

    def test_injects_default_vlm_cli_flags_for_conversion(self) -> None:
        forwarded = self._run_main_capturing_argv(
            ["invoice.pdf", "--output", "./out", "--vlm-url", "http://localhost:9000/v1/chat/completions"]
        )
        self.assertEqual(
            forwarded,
            [
                "docling_vlm.py",
                "invoice.pdf",
                "--output",
                "./out",
                "--pipeline",
                "vlm",
                "--vlm-model",
                docling_vlm.DEFAULT_VLM_MODEL,
                "--enable-remote-services",
                "--image-export-mode",
                "placeholder",
                "--page-batch-size",
                "4",
            ],
        )

    def test_respects_user_supplied_flags_and_scales_page_batch_size(self) -> None:
        # High concurrency (8) raises --page-batch-size to 8
        forwarded_8 = self._run_main_capturing_argv(["scan.pdf", "--vlm-model=lightonocr3_08b"])
        self.assertIn("--page-batch-size", forwarded_8)
        self.assertEqual(forwarded_8[forwarded_8.index("--page-batch-size") + 1], "8")
        # Must not duplicate --vlm-model when passed via '=' syntax
        self.assertEqual(sum(1 for a in forwarded_8 if a.startswith("--vlm-model")), 1)

        # Low concurrency (1) keeps --page-batch-size floor at 4
        forwarded_1 = self._run_main_capturing_argv(["scan.pdf", "--vlm-model", "gemma4-12b"])
        self.assertEqual(forwarded_1[forwarded_1.index("--page-batch-size") + 1], "4")

        # User-supplied overrides in '=' form must not be duplicated or overwritten
        forwarded_overrides = self._run_main_capturing_argv(
            [
                "scan.pdf",
                "--pipeline=standard",
                "--vlm-model=custom_vlm",
                "--enable-remote-services",
                "--image-export-mode=referenced",
                "--page-batch-size=16",
            ]
        )
        self.assertEqual(
            forwarded_overrides,
            [
                "docling_vlm.py",
                "scan.pdf",
                "--pipeline=standard",
                "--vlm-model=custom_vlm",
                "--enable-remote-services",
                "--image-export-mode=referenced",
                "--page-batch-size=16",
            ],
        )

    def test_meta_flags_and_empty_args_skip_injection(self) -> None:
        for meta in ([], ["-h"], ["--help"], ["--version"], ["options"], ["convert-remote", "--help"]):
            with self.subTest(meta=meta):
                forwarded = self._run_main_capturing_argv(meta)
                self.assertEqual(forwarded, ["docling_vlm.py", *meta])


class TestEndToEndSubprocessWithMockVlmServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="test_docling_vlm_e2e_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cli_end_to_end_converts_image_via_mock_openai_endpoint_and_strips_think_tags(self) -> None:
        img_path = _make_sample_png(self.tmp / "receipt.png", text="RECEIPT 8801")
        out_dir = self.tmp / "out"
        mock_reply = (
            "<think>\nChecking receipt header and line items...\n</think>\n\n"
            "# Receipt 8801\n\n"
            "| Item | Amount |\n"
            "| --- | --- |\n"
            "| Coffee | $4.50 |\n"
        )

        with _MockOpenAIVlmServer(mock_reply) as server:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(_SCRIPT_PATH),
                    str(img_path),
                    "--output",
                    str(out_dir),
                    "--vlm-url",
                    server.url,
                    "--vlm-model",
                    "custom_mock_vlm",
                    "--vlm-api-model",
                    "served-ocr-model",
                    "--vlm-temperature",
                    "0.15",
                    "--vlm-concurrency",
                    "2",
                    "--vlm-timeout",
                    "30",
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )

        self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertEqual(len(server.requests), 1)
        req = server.requests[0]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(req["body"]["model"], "served-ocr-model")
        self.assertEqual(req["body"]["temperature"], 0.15)
        self.assertEqual(req["body"]["chat_template_kwargs"], {"enable_thinking": False})

        md_file = out_dir / "receipt.md"
        self.assertTrue(md_file.is_file(), msg=f"Missing output markdown in {list(out_dir.iterdir())}")
        md = md_file.read_text(encoding="utf-8")
        self.assertIn("Receipt 8801", md)
        self.assertIn("Coffee", md)
        self.assertIn("$4.50", md)
        self.assertNotIn("<think>", md)
        self.assertNotIn("Checking receipt header", md)


class TestLiveLlamaSwapIntegration(unittest.TestCase):
    """Live E2E tests against the local llama-swap server (auto-skipped if unreachable)."""

    def setUp(self) -> None:
        self.live_url = os.environ.get("DOCLING_VLM_URL", docling_vlm.DEFAULT_VLM_URL)
        self.live_model = os.environ.get("DOCLING_VLM_LIVE_MODEL", docling_vlm.DEFAULT_VLM_MODEL)
        available = _query_live_vlm_models(self.live_url)
        if available is None:
            self.skipTest(f"Live VLM server not reachable at {self.live_url}")
        if self.live_model not in available:
            self.skipTest(
                f"Model {self.live_model!r} not listed by live VLM server (available: {sorted(available)})"
            )
        self.tmp = Path(tempfile.mkdtemp(prefix="test_docling_vlm_live_"))

    def tearDown(self) -> None:
        if hasattr(self, "tmp"):
            shutil.rmtree(self.tmp, ignore_errors=True)

    def test_live_llama_swap_converts_rendered_invoice_png(self) -> None:
        img_path = _make_readable_document_png(self.tmp / "live_invoice.png")
        out_dir = self.tmp / "out"

        proc = subprocess.run(
            [
                sys.executable,
                str(_SCRIPT_PATH),
                str(img_path),
                "--output",
                str(out_dir),
                "--vlm-url",
                self.live_url,
                "--vlm-model",
                self.live_model,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )

        self.assertEqual(proc.returncode, 0, msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        md_file = out_dir / "live_invoice.md"
        self.assertTrue(md_file.is_file(), msg=f"Missing output markdown in {list(out_dir.iterdir())}")
        md = md_file.read_text(encoding="utf-8")

        self.assertIn("99412", md)
        self.assertIn("Acme Robotics", md)
        self.assertIn("450.00", md)
        self.assertNotIn("<think>", md)
        self.assertNotIn("<|channel>thought", md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
