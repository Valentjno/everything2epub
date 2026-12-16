"""Configurazione minimale: default sensati + TOML opzionale + env E2E_* + CLI.

Priorita': CLI > variabili d'ambiente > everything2epub.toml > default.
Vedi config.example.toml per tutte le chiavi.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ENV_PREFIX = "E2E_"


@dataclass
class Settings:
    # target / source (default: traduci in inglese; se il documento e' gia'
    # in inglese la traduzione viene saltata, vedi langdetect.should_skip_translation)
    target_language: str = "en"
    source_language: str = "auto"
    # model / server
    endpoint: str = ""  # es. http://127.0.0.1:8091/v1 (se gia' in esecuzione)
    endpoint_flavor: str = "auto"  # auto | llamacpp | openai (auto: locale->llamacpp)
    api_key: str = ""  # solo per endpoint remoti; preferisci env E2E_API_KEY
    model_name: str = ""  # campo "model" se il server lo richiede (cloud/vLLM)
    model_path: str = ""
    fallback_model_path: str = ""  # se il primario non parte, si ripiega su questo
    llama_server: str = ""
    port: int = 8091
    parallel: int = 4
    context_per_slot: int = 4096
    temperature: float = 0.7
    top_p: float = 0.6
    top_k: int = 20
    repeat_penalty: float = 1.05
    max_output_tokens: int = 3072
    # translate
    workers: int = 4
    glossary: str = ""
    cache_dir: str = ".cache/translation"
    max_attempts: int = 3
    # tools
    pandoc: str = "pandoc"
    ebook_convert: str = "ebook-convert"
    epubcheck_jar: str = ""
    java: str = "java"
    pdf_engine: str = "auto"  # auto (detect scansione) | calibre | docling | ocr
    docling_python: str = ""
    # OCR (PaddleOCR-VL via llama.cpp --mmproj)
    ocr_model_path: str = ""
    ocr_mmproj_path: str = ""
    ocr_endpoint: str = ""
    ocr_port: int = 8118
    ocr_parallel: int = 2
    ocr_context_per_slot: int = 8192
    ocr_dpi: int = 200
    ocr_max_pages: int = 0  # 0 = tutte le pagine
    # qa
    run_epubcheck: bool = True
    strict: bool = False

    model_tag: str = field(default="hy-mt3")

    def apply_env(self) -> "Settings":
        mapping = {
            "TARGET_LANGUAGE": "target_language",
            "SOURCE_LANGUAGE": "source_language",
            "ENDPOINT": "endpoint",
            "ENDPOINT_FLAVOR": "endpoint_flavor",
            "API_KEY": "api_key",
            "MODEL_NAME": "model_name",
            "MODEL_PATH": "model_path",
            "FALLBACK_MODEL_PATH": "fallback_model_path",
            "LLAMA_SERVER": "llama_server",
            "PORT": "port",
            "PARALLEL": "parallel",
            "WORKERS": "workers",
            "GLOSSARY": "glossary",
            "CACHE_DIR": "cache_dir",
            "PANDOC": "pandoc",
            "EBOOK_CONVERT": "ebook_convert",
            "EPUBCHECK_JAR": "epubcheck_jar",
            "JAVA": "java",
            "PDF_ENGINE": "pdf_engine",
            "DOCLING_PYTHON": "docling_python",
            "OCR_MODEL_PATH": "ocr_model_path",
            "OCR_MMPROJ_PATH": "ocr_mmproj_path",
            "OCR_ENDPOINT": "ocr_endpoint",
            "OCR_PORT": "ocr_port",
            "OCR_PARALLEL": "ocr_parallel",
            "OCR_DPI": "ocr_dpi",
            "OCR_MAX_PAGES": "ocr_max_pages",
        }
        for env_key, attr in mapping.items():
            val = os.environ.get(ENV_PREFIX + env_key)
            if not val:
                continue
            cur = getattr(self, attr)
            if isinstance(cur, bool):
                setattr(self, attr, val.lower() in ("1", "true", "yes"))
            elif isinstance(cur, int):
                setattr(self, attr, int(val))
            elif isinstance(cur, float):
                setattr(self, attr, float(val))
            else:
                setattr(self, attr, val)
        return self


def _coerce(settings: Settings, key: str, value) -> None:
    if not hasattr(settings, key):
        return
    cur = getattr(settings, key)
    if isinstance(cur, bool):
        setattr(settings, key, bool(value))
    elif isinstance(cur, int):
        setattr(settings, key, int(value))
    elif isinstance(cur, float):
        setattr(settings, key, float(value))
    else:
        setattr(settings, key, str(value))


_SECTION_MAP = {
    "target": {"language": "target_language", "source_language": "source_language"},
    "model": {
        "endpoint": "endpoint",
        "endpoint_flavor": "endpoint_flavor",
        "api_key": "api_key",
        "model_name": "model_name",
        "model_path": "model_path",
        "fallback_model_path": "fallback_model_path",
        "llama_server": "llama_server",
        "port": "port",
        "parallel": "parallel",
        "context_per_slot": "context_per_slot",
        "temperature": "temperature",
        "top_p": "top_p",
        "top_k": "top_k",
        "repeat_penalty": "repeat_penalty",
        "max_output_tokens": "max_output_tokens",
    },
    "translate": {
        "workers": "workers",
        "glossary": "glossary",
        "cache_dir": "cache_dir",
        "max_attempts": "max_attempts",
    },
    "tools": {
        "pandoc": "pandoc",
        "ebook_convert": "ebook_convert",
        "epubcheck_jar": "epubcheck_jar",
        "java": "java",
        "pdf_engine": "pdf_engine",
        "docling_python": "docling_python",
        "ocr_model_path": "ocr_model_path",
        "ocr_mmproj_path": "ocr_mmproj_path",
        "ocr_endpoint": "ocr_endpoint",
        "ocr_port": "ocr_port",
        "ocr_parallel": "ocr_parallel",
        "ocr_context_per_slot": "ocr_context_per_slot",
        "ocr_dpi": "ocr_dpi",
        "ocr_max_pages": "ocr_max_pages",
    },
    "qa": {"run_epubcheck": "run_epubcheck", "strict": "strict"},
}


def load_settings(config_path: str | Path | None = None) -> Settings:
    """Costruisce le impostazioni: default -> TOML -> ambiente.

    Parameters
    ----------
    config_path : str or Path or None
        File TOML esplicito; se None si cerca ``./everything2epub.toml``.

    Returns
    -------
    Settings
        Impostazioni unificate; la CLI applica poi le override da argomenti
        (precedenza: CLI > env `E2E_*` > TOML > default).
    """
    s = Settings()
    candidates: list[Path] = []
    if config_path:
        candidates.append(Path(config_path))
    else:
        candidates.append(Path("everything2epub.toml"))
    for path in candidates:
        if path.is_file():
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            for section, keys in _SECTION_MAP.items():
                for toml_key, attr in keys.items():
                    if section in data and toml_key in data[section]:
                        _coerce(s, attr, data[section][toml_key])
            break
    s.apply_env()
    if s.model_path:
        s.model_tag = Path(s.model_path).name
    elif s.endpoint:
        s.model_tag = f"endpoint:{s.endpoint}"
    return s
