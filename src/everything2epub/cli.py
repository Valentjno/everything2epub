"""CLI everything2epub.

Esempi:
  everything2epub libro.pdf                       # -> libro.it.epub tradotto
  everything2epub libro.pdf --to en               # lingua di destinazione
  everything2epub libro.docx --no-translate      # solo conversione pulita
  everything2epub libro.epub --max-chapters 3    # prova rapida sui primi capitoli
  everything2epub libro.pdf --pdf-engine docling # motore PDF alternativo
"""

from __future__ import annotations

import argparse
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

from .cache import TranslationCache, cache_key
from .config import load_settings
from .epubdoc import translate_epub
from .langdetect import detect_epub_language, should_skip_translation
from .llm import Glossary, Translator, ensure_server, has_instruction_leak, language_code
from .normalize import normalize_to_epub
from .qa import run_qa, write_report


class CachedTranslator:
    """Wrapper con cache su disco: ripresa gratuita dei blocchi gia' tradotti."""

    def __init__(self, inner: Translator, cache: TranslationCache, settings):
        self.inner = inner
        self.cache = cache
        self.settings = settings
        self.hits = 0
        self.misses = 0

    def translate(self, text: str, delimiters: bool = False, attempt: int = 0) -> str:
        if attempt == 0:
            key = cache_key(text, self.settings.target_language, self.settings.model_tag)
            hit = self.cache.get(key)
            if hit is not None and not has_instruction_leak(hit):
                self.hits += 1
                return hit
        out = self.inner.translate(text, delimiters=delimiters, attempt=attempt)
        if attempt == 0 and out and not has_instruction_leak(out):
            key = cache_key(text, self.settings.target_language, self.settings.model_tag)
            self.cache.put(key, out)
            self.misses += 1
        return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="everything2epub",
        description="Qualsiasi documento -> EPUB pulito e tradotto, in locale.",
    )
    p.add_argument("input", help="file di input (pdf, epub, docx, md, html, txt, mobi...)")
    p.add_argument("-o", "--output", help="EPUB di uscita (default: <nome>.<lingua>.epub)")
    p.add_argument("--to", dest="target", help="lingua di destinazione (it, en, fr, ...)")
    p.add_argument("--from-lang", dest="source", help="lingua sorgente (auto se omessa)")
    p.add_argument("--model-path", help="GGUF Hy-MT3 primario (avvia llama-server automaticamente)")
    p.add_argument("--fallback-model-path", help="GGUF di ripiego se il primario non parte")
    p.add_argument("--endpoint", help="endpoint OpenAI-compatible gia' attivo, es. http://127.0.0.1:8091/v1")
    p.add_argument("--endpoint-flavor", choices=["auto", "llamacpp", "openai"],
                   help="auto: locale=llamacpp, remoto=openai (niente top_k/repeat_penalty)")
    p.add_argument("--api-key", help="chiave API per endpoint remoti (preferisci env E2E_API_KEY)")
    p.add_argument("--model-name", help="campo model per server che lo richiedono (cloud/vLLM)")
    p.add_argument("--llama-server", help="percorso del binario llama-server")
    p.add_argument("--port", type=int, help="porta per il server avviato da noi")
    p.add_argument("--workers", type=int, help="richieste parallele")
    p.add_argument("--parallel", type=int, help="slot del server (solo se lo avviamo noi)")
    p.add_argument("--glossary", help="file glossario 'termine = traduzione'")
    p.add_argument("--pdf-engine", choices=["auto", "calibre", "docling", "ocr"],
                   help="motore PDF (auto: rileva scansioni e usa OCR se configurato)")
    p.add_argument("--ocr-model-path", help="GGUF PaddleOCR-VL (con --ocr-mmproj-path)")
    p.add_argument("--ocr-mmproj-path", help="mmproj PaddleOCR-VL")
    p.add_argument("--ocr-endpoint", help="endpoint llama.cpp OCR gia' attivo")
    p.add_argument("--ocr-max-pages", type=int, default=0, help="solo prime N pagine (test OCR)")
    p.add_argument("--no-translate", action="store_true", help="solo conversione in EPUB")
    p.add_argument("--force-translate", action="store_true",
                   help="traduci anche se sorgente e target coincidono (default: skip)")
    p.add_argument("--check-only", action="store_true", help="solo QA su un EPUB esistente")
    p.add_argument("--max-chapters", type=int, default=0, help="solo per test: primi N capitoli")
    p.add_argument("--max-blocks", type=int, default=0, help="solo per test: primi N blocchi")
    p.add_argument("--workdir", help="cartella di lavoro (default: <nome>.work accanto all'output)")
    p.add_argument("--config", help="file TOML (default: ./everything2epub.toml se esiste)")
    p.add_argument("--strict", action="store_true", help="exit 2 se la QA trova errori")
    p.add_argument("--keep-work", action="store_true", help="non tentare pulizie (il workdir resta comunque)")
    return p


def main(argv: list[str] | None = None) -> int:
    """Punto di ingresso CLI: normalizza, rileva la lingua, traduce, verifica.

    Parameters
    ----------
    argv : list of str or None
        Argomenti (None = `sys.argv[1:]`).

    Returns
    -------
    int
        0 = successo, 1 = errore fatale, 2 = QA con errori in modalita strict.
    """
    args = build_parser().parse_args(argv)
    settings = load_settings(args.config)
    # override CLI
    if args.target:
        settings.target_language = args.target
    if args.source:
        settings.source_language = args.source
    if args.model_path:
        settings.model_path = args.model_path
    if args.fallback_model_path:
        settings.fallback_model_path = args.fallback_model_path
    if args.endpoint:
        settings.endpoint = args.endpoint
    if args.endpoint_flavor:
        settings.endpoint_flavor = args.endpoint_flavor
    if args.api_key:
        settings.api_key = args.api_key
    if args.model_name:
        settings.model_name = args.model_name
    if args.llama_server:
        settings.llama_server = args.llama_server
    if args.port:
        settings.port = args.port
    if args.workers:
        settings.workers = args.workers
    if args.parallel:
        settings.parallel = args.parallel
    if args.glossary:
        settings.glossary = args.glossary
    if args.pdf_engine:
        settings.pdf_engine = args.pdf_engine
    if args.ocr_model_path:
        settings.ocr_model_path = args.ocr_model_path
    if args.ocr_mmproj_path:
        settings.ocr_mmproj_path = args.ocr_mmproj_path
    if args.ocr_endpoint:
        settings.ocr_endpoint = args.ocr_endpoint
    if args.ocr_max_pages:
        settings.ocr_max_pages = args.ocr_max_pages
    if args.strict:
        settings.strict = True
    if settings.model_path:
        settings.model_tag = Path(settings.model_path).name

    target_code = language_code(settings.target_language)
    src = Path(args.input)
    if not src.is_file():
        print(f"errore: input non trovato: {src}", file=sys.stderr)
        return 1

    if args.check_only:
        if src.suffix.lower() != ".epub":
            print("errore: --check-only richiede un .epub", file=sys.stderr)
            return 1
        detected = detect_epub_language(src)
        print(f"[lang] lingua rilevata: {detected or 'non determinabile'} (target: {target_code})")
        report = run_qa(src, src, settings)
        jpath, mpath = write_report(report, src)
        print(f"[qa] report: {mpath} / {jpath.with_suffix('.json') if False else jpath}")
        for e in report["errors"]:
            print(f"[qa] ERRORE: {e}")
        return 2 if (settings.strict and report["errors"]) else 0

    out = Path(args.output) if args.output else src.with_name(f"{src.stem}.{target_code}.epub")
    workdir = Path(args.workdir) if args.workdir else out.with_name(f"{out.stem}.work")
    workdir.mkdir(parents=True, exist_ok=True)
    intermediate = workdir / "intermediate.epub"

    try:
        normalize_to_epub(src, intermediate, settings, workdir)
    except Exception as exc:
        print(f"errore di normalizzazione: {exc}", file=sys.stderr)
        return 1

    # --- rilevamento lingua sorgente + skip se gia' nella lingua target ---
    detected = detect_epub_language(intermediate)
    explicit_src = settings.source_language
    explicit_code = (
        language_code(explicit_src)
        if explicit_src and explicit_src.lower() != "auto"
        else None
    )
    effective_source = explicit_code or detected
    print(
        f"[lang] rilevata={detected or '?'}, sorgente effettiva={effective_source or '?'} "
        f"(dichiarata={'auto' if not explicit_code else explicit_code}), target={target_code}"
    )
    if explicit_code and detected and explicit_code != detected:
        print(
            f"[lang] ATTENZIONE: dichiarata '{explicit_code}' ma rilevata '{detected}'; "
            "uso quella dichiarata (controlla --from-lang)."
        )
    skip_same = should_skip_translation(
        effective_source, target_code, force=args.force_translate
    )

    final = out
    stats_dict = None
    if intermediate.resolve() == out.resolve():
        final = out
    server = None
    try:
        if skip_same and not args.no_translate:
            if intermediate.resolve() != out.resolve():
                shutil.copyfile(intermediate, out)
            final = out
            stats_dict = {
                "blocks_total": 0, "blocks_translated": 0, "blocks_fallback": 0,
                "blocks_unchanged": 0, "blocks_failed": 0, "failures": [],
                "skipped_same_language": True,
                "source_language": effective_source,
                "target_language": target_code,
            }
            print(
                f"[translate] saltata: documento gia' in '{target_code}' "
                "(usa --force-translate per tradurre comunque)"
            )
        elif not args.no_translate:
            server = ensure_server(settings)
            if server.model_name:
                # la chiave cache deve riflettere il modello effettivamente usato
                settings.model_tag = server.model_name
            glossary = Glossary(settings.glossary or None)
            if glossary.entries:
                print(f"[model] glossario: {len(glossary.entries)} termini")
            cache = TranslationCache(settings.cache_dir)
            print(f"[cache] {len(cache)} traduzioni gia' note in {settings.cache_dir}")
            translator = CachedTranslator(
                Translator(server.endpoint, settings, glossary=glossary),
                cache,
                settings,
            )
            stats = translate_epub(
                intermediate,
                out,
                translator,
                target_code=target_code,
                max_chapters=args.max_chapters,
                max_blocks=args.max_blocks,
                workers=settings.workers,
            )
            stats_dict = asdict(stats)
            print(f"[cache] hit={translator.hits} miss={translator.misses}")
        else:
            if intermediate.resolve() != out.resolve():
                shutil.copyfile(intermediate, out)
            final = out
            print("[translate] saltata (--no-translate)")
    except Exception as exc:
        print(f"errore di traduzione: {exc}", file=sys.stderr)
        if server:
            server.stop()
        return 1
    finally:
        if server:
            server.stop()

    try:
        report = run_qa(intermediate, final, settings, translate_stats=stats_dict)
        _j, mpath = write_report(report, final)
        print(f"[qa] report: {mpath}")
        for e in report["errors"]:
            print(f"[qa] ERRORE: {e}")
        if not report["errors"]:
            print("[qa] OK: link, immagini e struttura verificati")
    except Exception as exc:
        print(f"[qa] controllo fallito: {exc}", file=sys.stderr)
        return 1

    print(f"[done] {final}")
    if settings.strict and report["errors"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
