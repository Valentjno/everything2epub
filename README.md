<!-- prettier-ignore -->
<div align="center">

# everything2epub

**Any document → clean EPUB, translated into your language, 100% local.**

[![Python](https://img.shields.io/badge/Python->=3.11-3776ab?style=flat-square&logo=python&logoColor=white)](https://www.python.org)
[![Fully local](https://img.shields.io/badge/100%25-local%20%7C%20no%20cloud-2ea44f?style=flat-square)](docs/PIPELINE.md)
[![Model](https://img.shields.io/badge/model-Hy--MT3%207B%20IQ2%20(best)-7c3aed?style=flat-square)](https://huggingface.co/tencent/Hy-MT3-7B-GGUF)
[![Runtime dependency](https://img.shields.io/badge/runtime%20deps-1%20(lxml)-lightgrey?style=flat-square)](pyproject.toml)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

[For coding agents](#for-coding-agents--run-this-first) • [Overview](#overview) • [Architecture](#architecture) • [Features](#features) • [Requirements](#requirements) • [Models](#models-you-can-use) • [Getting started](#getting-started) • [Usage](#usage) • [QA & verification](#qa--verification) • [Credits](#credits) • [FAQ](#faq)

</div>

Convert PDF, EPUB, DOCX, Markdown, HTML, or TXT into a well-formed EPUB 3 — and optionally translate it into English (the default) or any of the other 101 languages the model supports, with a local translation model, **no cloud APIs, no accounts, and no costs**. The source language is detected automatically; if the book is already in the target language, translation is skipped. Every output is verified: EPUBCheck validation, every internal link and anchor resolved, and proof that the images are byte-identical to the source.

```bash
everything2epub book.pdf                    # → book.en.epub (Italian book: translated; English book: copied as-is)
everything2epub book.docx --to it           # → book.it.epub
everything2epub book.epub --no-translate    # clean conversion only
everything2epub book.en.epub --check-only   # QA only, no conversion
```

## For coding agents — run this first

This project is **agent-first**: copy the prompt below into OpenCode, Codex, Claude Code, or any coding agent working in this repo, and it will check the environment, run the conversion/translation, and verify the result.

```text
Use everything2epub (this repo) to convert and translate <BOOK_PATH> into <TARGET_LANG>
(default: en). Steps:
1. Check requirements and report anything missing before starting:
   python3 --version (>=3.11), pandoc, ebook-convert, pdftoppm/pdfimages (poppler-utils),
   a llama-server binary (PATH or ~/llm/bin/*/llama-server), and the model files
   (Hy-MT3 *.eosfix.gguf; PaddleOCR-VL gguf+mmproj only for scanned PDFs).
   If the venv or models are missing, run ./scripts/setup.sh first.
2. Ensure everything2epub.toml exists (cp config.example.toml everything2epub.toml)
   and that model_path / ocr paths point at existing files.
3. Trial first on long books: .venv/bin/everything2epub "<BOOK_PATH>" --to <TARGET_LANG> --max-blocks 50
   then the full run without --max-blocks. Add --pdf-engine ocr for scanned PDFs.
4. Verify <output>.qa.md: epubcheck OK, 0 broken links/anchors, images byte-identical.
   If QA reports errors, investigate and report them — do not claim success.
5. Report the final .epub path and the QA summary (blocks translated/skipped, links, images).
Never commit book, PDF, EPUB, or GGUF files to git.
```

> [!TIP]
> No coding agent? Skip straight to [Getting started](#getting-started) — the manual flow is the same commands, one at a time.

## Overview

The core design decision: **never route through PDF.** PDF is a page-layout format, not a document structure — converting through it destroys the navigable table of contents, real internal links, metadata, and the original embedded images. Instead, each input format is normalized directly to an intermediate EPUB with the best-suited tool, and translation happens *on that EPUB*, replacing only text nodes. Images, fonts, CSS, cover, and link targets are never decoded, recompressed, or renumbered.

Two measured consequences drive the defaults (full evidence in [docs/PIPELINE.md](docs/PIPELINE.md)):

- **Model:** in Tencent's benchmarks the 7B beats the 1.8B by ~7 points even at IQ2 quantization (≈89.6 vs ≈82.1 aggregate). Locally on an RTX 3060 6 GB it fits and runs decently (~19 tok/s single-stream server, 50 tok/s bench) — so the **default is the best model that fits (7B-IQ2), with automatic fallback to the 1.8B Q8_0** if it fails to start: the best EPUB always, speed as the safety net. Details and citations in [docs/PIPELINE.md](docs/PIPELINE.md).
- **PDF engine:** Calibre preserves embedded images byte-identically; Docling splits fewer paragraphs but re-renders images, loses most italics in HTML export, and took 434 s on the test book. Default: **Calibre**, Docling optional.

## Architecture

```mermaid
flowchart TD
    IN["Input document<br/>PDF · EPUB · DOCX · MD · HTML · TXT · MOBI…"]
    subgraph N["1 · NORMALIZE — src/everything2epub/normalize.py"]
        direction TB
        EP["EPUB → 1:1 copy"]
        PA["Pandoc<br/>DOCX · MD · HTML · TXT"]
        CA["Calibre ebook-convert<br/>PDF (default) · MOBI/AZW3/ODT…"]
        DO["Docling → HTML → Pandoc<br/>PDF (optional engine)"]
        OC["PaddleOCR-VL (llama.cpp --mmproj)<br/>PDF scanned/image-only → Markdown (optional)"]
        FIX["Fix-ups: explicit lang metadata,<br/>empty nav spans removed"]
    end
    MID["Intermediate EPUB<br/>(source language, graphics & links intact)"]
    subgraph T["2 · TRANSLATE — epubdoc.py + llm.py + cache.py + langdetect.py"]
        direction TB
        DET["Detect source language<br/>== target (default en)? → skip, copy as-is"]
        SEL["Select leaf text blocks<br/>p · h1–h6 · li · blockquote · td …"]
        LIN["Linearize: semantic inline markup → ⟦n⟧…⟦/n⟧<br/>presentational spans stay inline (transparent)"]
        MT["Hy-MT3 via llama.cpp (local server)<br/>official Tencent prompts · glossary · cache"]
        VAL["Validate per block: marker balance,<br/>length ratio, prompt-leak detection"]
        RB["Rebuild: restore markup, reinsert spans<br/>by proportional word mapping"]
    end
    OUT["Final EPUB<br/>dc:language updated · everything else byte-identical"]
    subgraph Q["3 · QA — qa.py"]
        direction TB
        EC["EPUBCheck (if Java available)"]
        LK["Internal links & anchors"]
        IM["Image SHA-256 comparison"]
    end
    REP["Report: *.qa.md + *.qa.json"]

    IN --> EP & PA & CA & DO & OC
    EP & PA & CA & DO & OC --> FIX --> MID
    MID --> DET --> SEL --> LIN --> MT --> VAL --> RB --> OUT
    DET -. same language .-> OUT
    MID -.compare.-> Q
    OUT --> Q --> REP
```

### How translation protects the document

- **Semantic markup** (`<a href>`, `<em>`, `<strong>`, `<sup>`, `<code>`…) is replaced by delimiters `⟦1⟧…⟦/1⟧` — the model's official delimiter mechanism — so links, footnotes, and emphasis survive translation even when word order changes.
- **Presentational `<span>` elements** (e.g. Calibre's typographic spans) are *not* marker-protected: measured on real data, a marker around a short fragment (`<span>CAN</span>`) makes the model leave it untranslated or translate it in isolation (`Io PUO' Prendi`). Spans stay inline during translation and are reinserted afterwards by proportional word mapping.
- **Typographic ALL-CAPS** emphasis is lowercased in the model input (`I CAN take…` produced unstable garbage like `POTOREI`; `I can take…` is stable and correct). Known acronyms are preserved.
- **Validation with retry**: marker balance, length ratio, and prompt-leak detection (the model sometimes echoes its own instructions into the text). Failures retry with a different seed, then fall back to translating text segments with markers fixed in place — structure is never sacrificed for fluency.
- **Cache**: translations are cached on disk keyed by text + language + model, so an interrupted book resumes for free.

### Module map

| Module | Responsibility |
|---|---|
| `src/everything2epub/cli.py` | CLI, config precedence (CLI > env `E2E_*` > TOML > defaults), orchestration |
| `src/everything2epub/normalize.py` | Format detection; Pandoc / Calibre / Docling / OCR engines; cover preservation; intermediate fix-ups |
| `src/everything2epub/ocr.py` | Scanned-PDF engine: page rendering, PaddleOCR-VL server/client, header cleanup, Markdown assembly |
| `src/everything2epub/langdetect.py` | Source-language detection (stopword heuristic) and same-language skip rule |
| `src/everything2epub/epubdoc.py` | EPUB/ZIP handling, spine parsing, block selection, linearization & rebuild, transparent spans |
| `src/everything2epub/llm.py` | Hy-MT3 prompts (official Tencent templates), glossary, output cleanup, llama.cpp server lifecycle |
| `src/everything2epub/cache.py` | Persistent translation cache (JSONL, append-only) |
| `src/everything2epub/qa.py` | EPUBCheck runner, link/anchor checker, image-hash comparator, QA reports |
| `src/everything2epub/docling_export.py` | Docling subprocess entry point (runs in the Docling venv) |
| `scripts/patch_eos.py` | Fixes the broken `eos_token_id` in Tencent's 1.8B GGUF (see below) |
| `scripts/setup.sh` | One-shot setup: venv, model download, EOS patch, tool checks |

## Features

- **Everything in, EPUB out** — PDF, EPUB, DOCX, Markdown, HTML, TXT via Pandoc/Calibre/Docling; MOBI/AZW3/ODT and more via Calibre. EPUB input is copied 1:1. **Cover preserved**: the real cover comes from the source EPUB, or from page 1 of the PDF (never a generated placeholder).
- **Scanned PDFs via local OCR** — optional `ocr` engine: pages rendered to images and read by [PaddleOCR-VL](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF) served from llama.cpp (conceptually inspired by pdf2epub-ai's layout stages, implemented from scratch), running headers stripped, illustration pages kept as images.
- **Local translation, your target language** — Hy-MT3 (102 languages) via llama.cpp; **default target is English** (`--to it|en|fr|de|…`).
- **Automatic language detection** — the source language is detected from the book itself (en/it/fr/de/es/pt; `--from-lang` to declare it). If it already matches the target, translation is skipped and the book is copied untouched (`--force-translate` overrides). Verified: English→English copies byte-identically without starting the model; French→Italian translates correctly.
- **Markup-safe translation** — links, footnotes, emphasis, and images are structurally preserved; only text nodes change.
- **Domain glossary** — `termine = traduzione` per line; terms are injected only into blocks that actually contain them.
- **Resumable** — disk cache keyed by content; re-running a command after an interruption costs nothing for finished blocks.
- **Mandatory QA** — EPUBCheck, internal link/anchor resolution, and byte-identity check of all images between intermediate and final EPUB, with human- and machine-readable reports.
- **Agent-friendly** — single TOML config, sensible defaults, `--strict` exit code for scripting, `--check-only` for validating existing EPUBs.
- **Minimal footprint** — one runtime dependency (`lxml`); everything else is mature external tools invoked as subprocesses.

## Requirements

**Minimum** (works, slower) vs **tested** configuration used for all measurements in the docs:

| Requirement | Minimum | Tested |
|---|---|---|
| OS | Linux x86_64 | Linux (Ubuntu), x86_64 |
| Python | 3.11+ | 3.12 |
| CPU | any 64-bit, 4 cores | 4 threads used by servers |
| RAM | 8 GB | 12 GB free during full-book runs |
| GPU | *optional* (CPU inference works, much slower) | NVIDIA RTX 3060 Laptop, **6 GB VRAM** |
| Disk | ~7 GB (models) + tools | Hy-MT3 7B-IQ2 3.7 GB + 1.8B-Q8_0 1.8 GB (fallback) + PaddleOCR-VL GGUF/mmproj 1.8 GB |

External tools (invoked as subprocesses, see [Credits](#credits)):

| Tool | Needed for |
|---|---|
| [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`) | translation model, and OCR model with `--mmproj` |
| [Pandoc](https://pandoc.org) | DOCX / Markdown / HTML / TXT normalization (+ OCR assembly) |
| [Calibre](https://calibre-ebook.com) (`ebook-convert`) | PDF and other formats (default PDF engine) |
| `poppler-utils` (`pdftoppm`, `pdfimages`, `pdfinfo`) | page rendering, real-cover extraction, OCR engine |
| [Docling](https://github.com/docling-project/docling) *(optional)* | alternative PDF engine, in its own venv |
| [EPUBCheck](https://github.com/w3c/epubcheck) + a JRE *(optional)* | final validation step (QA reports "not run" without it) |

VRAM budget on one 6 GB GPU: translation server ~2 GB *or* OCR server ~4 GB — engines run **sequentially** (normalize finishes, its server stops, then translation starts), so they never compete.

## Getting started (manual, no agent)

### Setup

```bash
git clone <this-repo> everything2epub && cd everything2epub
./scripts/setup.sh                          # venv + downloads Hy-MT3 7B-IQ2 + 1.8B-Q8_0 + PaddleOCR-VL
cp config.example.toml everything2epub.toml # set model_path (or endpoint)
```

> [!IMPORTANT]
> Tencent's official Hy-MT3-1.8B GGUF declares `eos_token_id = 3` instead of the real end-of-turn token `120020`, so llama.cpp never stops generating and the model continues with invented sentences. `setup.sh` applies `scripts/patch_eos.py`, producing a `*.eosfix.gguf` copy with only those 4 metadata bytes corrected — use that file as `model_path`. Details in [CHANGELOG.md](CHANGELOG.md).

> [!NOTE]
> Converted books and model weights are never committed to this repository: `*.epub`, `*.pdf`, and `*.gguf` are git-ignored. Keep your library and models outside the repo tree.

## Usage

```bash
# Full book — default target is English; skipped automatically if already English
everything2epub "The Empty Space (1995).pdf"

# Explicit language pair (source auto-detected if omitted) + domain glossary
everything2epub book.epub --to it --glossary theatre.txt
everything2epub livre.epub --from-lang fr --to en

# Conversion only / QA only (QA also prints the detected language)
everything2epub book.docx --no-translate
everything2epub book.en.epub --check-only

# Quick trial on the first chapters or blocks (tune glossary/prompts cheaply)
everything2epub book.pdf --max-chapters 2
everything2epub book.pdf --max-blocks 50

# Alternative PDF engines: text PDF via Docling, scanned PDF via local OCR
everything2epub book.pdf --pdf-engine docling
everything2epub scanned-book.pdf --pdf-engine ocr --ocr-max-pages 12   # trial on 12 pages
everything2epub book.pdf --endpoint http://127.0.0.1:8091/v1
everything2epub book.pdf --strict        # exit code 2 if QA finds errors
```

Configuration lives in `everything2epub.toml` (see [config.example.toml](config.example.toml): target language, model path *or* endpoint, server slots/context, glossary, PDF engine, tool paths). Precedence: **CLI > `E2E_*` environment variables > TOML > built-in defaults** — designed so an agent or script needs no code changes to reconfigure a run.

## QA & verification

Every run ends with a report (`<output>.qa.md` for humans, `<output>.qa.json` for machines) covering:

- **EPUBCheck** result (when Java + jar are available; skipped explicitly otherwise),
- **internal links**: every `href` file reference exists in the ZIP and every `#anchor` resolves to an existing `id` (external links are counted, not fetched),
- **graphics**: SHA-256 of every image in the intermediate vs final EPUB — they must be byte-identical, since translation never touches media files,
- **translation stats**: blocks translated / fallback / unchanged / failed, word counts before and after.

Verified end-to-end on real books during development: a full 72k-word EPUB translated with EPUBCheck OK, 797/797 internal links resolved, 0 failed blocks; PDF and DOCX paths likewise.

## Performance notes

Measured on the development machine (RTX 3060 Laptop 6 GB, 12 GB RAM free):

| Component | Measurement |
|---|---|
| Hy-MT3-1.8B Q8_0 official (`llama-bench` tg64) | 110 tok/s, 1.77 GiB — best 1.8B quant (paper: within 0.6 pts of BF16), EOS already correct |
| Hy-MT3-1.8B Q6_K community (`llama-bench` tg64) | 49 tok/s, 1.37 GiB — superseded by Q8_0 above |
| Hy-MT3-7B IQ2 official (`llama-bench` tg64 / server 1 slot) | 50 tok/s bench; ~19 tok/s single-stream server, VRAM ~5.8 GB at `-c 4096 -np 1` — best-quality profile that fits |
| Hy-MT3-7B Q4_K_M community (`llama-bench` tg64) | 33 tok/s (unstable), 4.3 GiB — IQ2 official preferred on this GPU |
| Calibre PDF → EPUB (Brook) | seconds; preserves original embedded images |
| Docling PDF → HTML (Brook) | 434 s; fewer paragraph splits, images re-rendered, italics mostly lost |
| PaddleOCR-VL OCR (scanned book, 54 pp @200 dpi) | ~4–8 s/page, ~4 GB VRAM; near-perfect text on the 1833 test scan |

> [!WARNING]
> Scanned/image-only PDFs need the optional OCR engine (`--pdf-engine ocr`, PaddleOCR-VL weights + `poppler-utils`). Illustration pages are kept whole; inline figures are cropped via Docling layout boxes when `docling_python` is configured, with an ink-projection heuristic as fallback — neither is perfect on complex layouts, so spot-check the EPUB. For very complex scans consider a dedicated vision converter such as [pdf2epub-ai](https://github.com/tajirhas9/pdf2epub-ai) — studied for this project, not used (its PolyForm Noncommercial license forbids commercial reuse).

## The Hy-MT3 model — citations, benchmarks, and languages

Translation uses Tencent's **Hy-MT3** family (third generation of the Hunyuan multilingual MT models), served locally via llama.cpp. This project uses the official prompt templates from the model card verbatim (default / delimiters / terminology).

**Citations**

- Tencent Hunyuan Team, *Hy-MT3: More Accurate, Robust and Practical Multilingual Translation Models in the Wild*, arXiv:2611.27673 (2026) — [paper](https://arxiv.org/abs/2611.27673) · [code & TransRubric](https://github.com/Tencent-Hunyuan/Hy-MT3)
- Model weights (Apache-2.0): [tencent/Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) · [tencent/Hy-MT3-7B-GGUF](https://huggingface.co/tencent/Hy-MT3-7B-GGUF) · base models [Hy-MT3-1.8B](https://huggingface.co/tencent/Hy-MT3-1.8B) / [Hy-MT3-7B](https://huggingface.co/tencent/Hy-MT3-7B)
- TransRubric (the rubric-based evaluation suite used for the scores below): described in the paper §2 and released with the Hy-MT3 repository above.

**Benchmarks from the paper** (Table 8, quantization comparison; higher is better). The default profile (7B-IQ2) trails BF16 by ≤1.95 points but stays ~7 points above every 1.8B quantization; the fallback (1.8B-Q8) stays within 0.6 points of its BF16 except on IFMTBench:

| Model | FLORES-200 (All-33) | FLORES-200 (Low-Res.) | WMT26 | Mandarin⇔Minority | WildMTBench | HardMTBench | IFMTBench |
|---|---|---|---|---|---|---|---|
| Hy-MT3-1.8B BF16 | 82.44 | 75.44 | 70.62 | 71.72 | 84.45 | 76.44 | 68.34 |
| Hy-MT3-1.8B Q8_0 ← fallback | 82.11 | 74.96 | 70.08 | 71.68 | 84.36 | 76.38 | 66.74 |
| Hy-MT3-1.8B Q4_K_M | 81.16 | 72.89 | 69.00 | 69.20 | 83.89 | 76.01 | 66.01 |
| Hy-MT3-7B BF16 | 90.58 | 89.36 | 81.74 | 82.79 | 89.09 | 83.91 | 83.66 |
| Hy-MT3-7B Q8_0 | 90.50 | 89.26 | 81.67 | 82.56 | 88.94 | 83.87 | 83.21 |
| **Hy-MT3-7B IQ2 ← default** | **89.59** | **87.57** | **79.85** | **80.84** | **88.34** | **82.81** | **81.85** |

General-translation aggregates (BF16, paper Table 2): 30B-A3B ≈88.5, **7B ≈86.1**, 1.8B ≈80 — the 7B surpasses DeepSeek-V4.1-Flash and all translation-specialized models evaluated, at a fraction of the compute. Local speeds on the test machine are in [Performance notes](#performance-notes) above.

**Languages.** Hy-MT3 covers **102 languages** (33 from Hy-MT2 — incl. Chinese, English, French, Italian, German, Spanish, Portuguese, Russian, Arabic, Japanese, Korean… — plus 64 newly added, incl. Greek, Dutch, Polish, Swedish, Finnish, Czech, Romanian, Hungarian, Ukrainian…; full list with codes in the [model card](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF#supported-languages)). Use any as target with `--to <code|name>`; automatic *detection* of the source covers en/it/fr/de/es/pt — declare others with `--from-lang`.

## Models you can use

Everything runs locally by default. All you need is a GGUF file (for the built-in llama.cpp path) or any OpenAI-compatible endpoint — see [Models and endpoints](#models-and-endpoints) in the FAQ.

**Translation — Hy-MT3 (Tencent, Apache-2.0)** · [1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) · [7B-GGUF](https://huggingface.co/tencent/Hy-MT3-7B-GGUF)

| Model / quant | Size | Fits 6 GB GPU? | Local speed (RTX 3060) | Role |
|---|---|---|---|---|
| Hy-MT3-7B **IQ2** | 3.7 GB | ✅ (~5.8 GB server VRAM @4096×1) | ~19 tok/s single-stream | **Default — best quality that fits** |
| Hy-MT3-7B Q4_K_M | 4.9 GB | ⚠️ borderline (tiny KV) | — | alternative 7B quant |
| Hy-MT3-7B Q8_0 / BF16 | 8.3 / ~15 GB | ❌ | — | needs a bigger GPU |
| Hy-MT3-30B-A3B (MoE) | — | ❌ | — | best overall in the paper, not for 6 GB |
| Hy-MT3-1.8B **Q8_0** | 1.8 GB | ✅ | ~110 tok/s bench | **Automatic fallback** (best 1.8B version) |
| Hy-MT3-1.8B Q4_K_M | 1.3 GB | ✅ | faster, slightly lower scores | small-footprint alternative |
| Hy-MT3-1.8B Q6_K (community) | 1.4 GB | ✅ | legacy | needs the EOS patch (`.eosfix.gguf`) |
| Any OpenAI-compatible endpoint | — | n/a | depends | cloud/local alternative — see FAQ |

**Reading scans — PaddleOCR-VL (PaddlePaddle, Apache-2.0)** · [PaddleOCR-VL-1.8-GGUF](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF)

| Model | Size | Fits 6 GB GPU? | Role |
|---|---|---|---|
| PaddleOCR-VL-1.8 GGUF (BF16) + mmproj | 0.94 + 0.88 GB | ✅ (~4 GB server VRAM) | **Default OCR engine** for scanned PDFs |
| PaddleOCR-VL-1.6 Q4_K_M (community) | ~0.37 + 0.84 GB | ✅ | smaller alternative, same `--mmproj` serving |

## Credits

This project is a thin orchestration layer: the heavy lifting is done by mature open-source tools, invoked as external processes. No third-party source code is copied into this repository. Full license texts and copyright notices are collected in [NOTICE.md](NOTICE.md).

**A heartfelt thank you** to the authors and communities behind every component this tool stands on — specifically:

- **Tencent's Hunyuan team** — for Hy-MT3, its official translation prompt templates (default/delimiters/terminology, used verbatim here), the GGUF releases, and the TransRubric benchmarks that let us choose quantizations on evidence rather than guesswork.
- **Georgi Gerganov and the llama.cpp contributors** — for the inference engine that serves everything locally (including `--mmproj` vision support for OCR) under a permissive MIT license.
- **John MacFarlane and the Pandoc contributors** — for the converter that carries DOCX/Markdown/HTML/TXT (and now ODT) into EPUB with images and links intact.
- **Kovid Goyal and the Calibre contributors** — for `ebook-convert`, the workhorse for PDF/MOBI/AZW3 normalization on millions of machines.
- **The Docling contributors (IBM / LF AI & Data)** — for the layout/structure extraction used as the optional PDF engine and for figure bounding boxes in the OCR pipeline.
- **PaddlePaddle** — for PaddleOCR-VL, which reads scanned pages into structured Markdown locally.
- **W3C, IDPF and Adobe (EPUBCheck authors)** — for the validator every output is checked against.
- **The lxml contributors** (and libxml2 underneath) — the one runtime library this project depends on, for fast, careful XML work.
- **Syed Tajir Hasnain (pdf2epub-ai), yihong (bilingual_book_maker), OOMOL Lab (epub-translator), and wisupai (e2m)** — for the prior art that shaped this design (see the inspiration table below; ideas only, no code taken).
- **The GitHub awesome-copilot community** — for the `create-readme` skill this README's structure follows.

**Used at runtime**

| Component | Role | License | Repository |
|---|---|---|---|
| [Hy-MT3](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) (Tencent Hunyuan) | translation model + official prompt templates (default 7B-IQ2, fallback 1.8B-Q8_0) | Apache-2.0 | [huggingface.co/tencent/Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) · [7B-GGUF](https://huggingface.co/tencent/Hy-MT3-7B-GGUF) |
| [PaddleOCR-VL](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF) (PaddlePaddle) | OCR page reading for scanned PDFs (GGUF + mmproj) | Apache-2.0 | [huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF) |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) (Georgi Gerganov & contributors) | local inference server for translation + OCR (`--mmproj`) | MIT | [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) |
| [Pandoc](https://pandoc.org) (John MacFarlane & contributors) | DOCX/ODT/MD/HTML/TXT → EPUB normalization | GPL-2.0-or-later | [jgm/pandoc](https://github.com/jgm/pandoc) |
| [Calibre](https://calibre-ebook.com) (Kovid Goyal & contributors) | PDF / MOBI / AZW3 → EPUB normalization | GPL-3.0 | [kovidgoyal/calibre](https://github.com/kovidgoyal/calibre) |
| [Docling](https://github.com/docling-project/docling) (Docling contributors) | optional PDF structure extraction + figure boxes for OCR crops | MIT | [docling-project/docling](https://github.com/docling-project/docling) |
| [EPUBCheck](https://github.com/w3c/epubcheck) (W3C/IDPF/Adobe) | EPUB validation in the QA stage | BSD-3-Clause | [w3c/epubcheck](https://github.com/w3c/epubcheck) |
| [lxml](https://lxml.de) (lxml contributors, on libxml2) | XML/XHTML parsing (only runtime dependency) | BSD-3-Clause | [lxml/lxml](https://github.com/lxml/lxml) |

**Studied for design inspiration** (no code copied; their licenses remain with their authors)

| Project | What was taken as inspiration | License |
|---|---|---|
| [tajirhas9/pdf2epub-ai](https://github.com/tajirhas9/pdf2epub-ai) (Syed Tajir Hasnain) | stage decomposition (layout → reading order → running headers → figures) and page-level QA mindset for PDF conversion — architecture ideas only, no code (PolyForm NC) | PolyForm Noncommercial 1.0.0 |
| [yihong0618/bilingual_book_maker](https://github.com/yihong0618/bilingual_book_maker) (yihong) | in-place book translation workflow (translate the book you have, don't rebuild it) | MIT |
| [oomol-lab/epub-translator](https://github.com/oomol-lab/epub-translator) (OOMOL Lab) | EPUB-in-place translation approach (edit text nodes, keep the container) | MIT |
| [wisupai/e2m](https://github.com/wisupai/e2m) (wisupai) | everything-to-EPUB normalization idea that motivated routing every format through one intermediate EPUB | — (reference only) |

## FAQ

> **Mental model first.** Four different things are involved, and most confusion comes from mixing them up:
> the **coding agent** (OpenCode/Codex/Claude Code — the driver: it checks requirements and runs commands, see [the agent prompt](#for-coding-agents--run-this-first)) →
> the **CLI** (this tool — the pipeline: normalize, translate, QA) →
> the **model server** (llama.cpp serving a model) →
> the **models** themselves (Hy-MT3 *translates*, PaddleOCR-VL *reads scans*, Pandoc/Calibre *convert formats* — none of them is the others).

### Configuration: where do I change what?

Everything is configured in **`everything2epub.toml`** in the directory you run the command from (copy [config.example.toml](config.example.toml) to get started; the file is git-ignored). Per-run overrides exist as CLI flags and `E2E_*` environment variables. **Precedence: CLI flag > env var > TOML > built-in default.**

| I want to change… | TOML (`everything2epub.toml`) | CLI flag | Env var |
|---|---|---|---|
| Target language (default `en`) | `[target] language = "it"` | `--to it` | `E2E_TARGET_LANGUAGE=it` |
| Source language (default: auto-detect) | `[target] source_language = "fr"` | `--from-lang fr` | `E2E_SOURCE_LANGUAGE=fr` |
| Translate even if already in target language | — (no key) | `--force-translate` | — |
| Use a local GGUF (tool starts/stops the server) | `[model] model_path = "/path/model.gguf"` | `--model-path` | `E2E_MODEL_PATH` |
| Fallback GGUF if the primary won't start | `[model] fallback_model_path = "/path/fallback.gguf"` | `--fallback-model-path` | `E2E_FALLBACK_MODEL_PATH` |
| Use an already-running server | `[model] endpoint = "http://127.0.0.1:8091/v1"` | `--endpoint` | `E2E_ENDPOINT` |
| Cloud endpoint API key | — (never put secrets in TOML) | `--api-key` (discouraged) | **`E2E_API_KEY`** |
| Cloud model name (`model` field) | `[model] model_name = "…"` | `--model-name` | `E2E_MODEL_NAME` |
| Endpoint dialect | `[model] endpoint_flavor = "openai"` | `--endpoint-flavor llamacpp\|openai` | `E2E_ENDPOINT_FLAVOR` |
| llama-server binary path | `[model] llama_server = "/path/llama-server"` | `--llama-server` | `E2E_LLAMA_SERVER` |
| Server port / parallel slots / context | `[model] port`, `parallel`, `context_per_slot` | `--port`, `--parallel` | `E2E_PORT`, `E2E_PARALLEL` |
| Client parallelism | `[translate] workers = 4` | `--workers` | `E2E_WORKERS` |
| Domain glossary file | `[translate] glossary = "glossary.txt"` | `--glossary glossary.txt` | `E2E_GLOSSARY` |
| Translation cache location | `[translate] cache_dir = ".cache/translation"` | — | `E2E_CACHE_DIR` |
| PDF engine (`calibre\|docling\|ocr`) | `[tools] pdf_engine = "ocr"` | `--pdf-engine ocr` | `E2E_PDF_ENGINE` |
| Docling venv interpreter | `[tools] docling_python = "/path/venv/bin/python"` | — | `E2E_DOCLING_PYTHON` |
| OCR weights / endpoint / dpi / page limit | `[tools] ocr_model_path`, `ocr_mmproj_path`, `ocr_endpoint`, `ocr_dpi`, `ocr_max_pages` | `--ocr-model-path`, `--ocr-mmproj-path`, `--ocr-endpoint`, `--ocr-max-pages` | `E2E_OCR_*` |
| pandoc / calibre / epubcheck / java paths | `[tools] pandoc`, `ebook_convert`, `epubcheck_jar`, `java` | — | `E2E_PANDOC`, `E2E_EBOOK_CONVERT`, `E2E_EPUBCHECK_JAR`, `E2E_JAVA` |
| EPUBCheck on/off, fail-on-QA-errors | `[qa] run_epubcheck`, `strict` | `--strict` (fail part only) | — |
| Output path / work directory | — (per-run only) | `-o out.epub`, `--workdir DIR` | — |

Example — "translate everything to Italian with my local model, OCR for scans":

```toml
[target]
language = "it"

[model]
model_path = "/home/valentino/llm/models/Hy-MT3-1.8B-Q8_0.gguf"

[tools]
pdf_engine = "ocr"
ocr_model_path = "/home/valentino/llm/models/paddleocr-vl-1.8/PaddleOCR-VL-1.8-GGUF.gguf"
ocr_mmproj_path = "/home/valentino/llm/models/paddleocr-vl-1.8/PaddleOCR-VL-1.8-GGUF-mmproj.gguf"
```

### Languages and the same-language skip

**What is the default behavior?** The target language defaults to **English**. After normalization the CLI samples the book text and detects the source language (`[lang]` log line). Three outcomes:

- source ≠ target → translate (e.g. French book, `--to it` → detected `fr`, translated).
- source == target → **translation is skipped**: the intermediate EPUB is copied to the output untouched and *no model server is started* (verified byte-identical on an English book). Use `--force-translate` if you really want a re-translation.
- detection uncertain (very short/ambiguous text, or a language outside en/it/fr/de/es/pt) → it translates anyway. Declaring `--from-lang` always wins over detection (with a warning if it disagrees with the detected language).

**Which languages can I translate between?** Hy-MT3 supports 102 languages as target (`--to ja`, `--to pt`, …; full names also work: `--to Italian`). Automatic *detection* covers en/it/fr/de/es/pt; for other source languages pass `--from-lang` explicitly (e.g. `--from-lang ja`). The output filename reflects the target: `book.it.epub`, `book.en.epub`, …

### Models and endpoints

**Which translation model runs by default, and where is it?**
The default is the best model that fits your PC: **Hy-MT3-7B IQ2** (official GGUF), with the **1.8B Q8_0** as automatic fallback. Both are downloaded by `./scripts/setup.sh` to `~/llm/models/` (`SKIP_7B=1` skips the 3.7 GB 7B). The official Q8_0's EOS metadata is already correct (`120020`), unlike some community quants (e.g. the older community Q6_K, fixed by our `.eosfix.gguf` copies) — if you use a community GGUF and generation never stops, patch it manually: `.venv/bin/python scripts/patch_eos.py <your-gguf>` produces a `*.eosfix.gguf` sibling to use as `model_path`.

**Which model is the default, and what if it doesn't start?**
Two different questions: *which model is better in general?* and *which runs best on this PC?*

**General benchmarks (Tencent's paper/report):** the 7B is clearly stronger — TransRubric aggregate ≈86.1 vs ≈80 for the 1.8B (BF16), and even the aggressive **7B-IQ2** quantization stays ahead of every 1.8B quant (≈89.6 vs ≈82.1 on the headline column; IQ2 drops ≤1.95 points from 7B BF16, while 1.8B-Q8 stays within 0.6 points of 1.8B BF16). So the best *model* is the 7B.

**On this PC (RTX 3060, 6 GB), measured locally:** 1.8B-Q8_0 = 110 tok/s (`llama-bench`), 7B-IQ2 = 50 tok/s bench and ~19 tok/s single-stream in the server with a lean config (`-c 4096 -np 1`, VRAM 5.8 GB — earlier "~2 tok/s" readings were a server KV/VRAM-spill artifact, not the model). The 7B-IQ2 *does* fit and run decently, at 3–5× the time of the 1.8B (a 70k-word book: ~20 min vs ~1 h). Spot checks (EN→IT, FR→IT prose) showed no dramatic difference on single passages, but the paper's aggregate gap is real.

**So:** default = **7B-IQ2** (`parallel = 1`, `context_per_slot = 4096`, `[translate] workers = 1` — see [config.example.toml](config.example.toml)), falling back automatically to **1.8B-Q8_0** (`[model] fallback_model_path`, CLI `--fallback-model-path`) if the 7B server fails to start for any reason (VRAM, corrupted file, unsupported build). The log prints `[model] avvio fallito con …; ripiego sul modello successivo`, and the cache key follows the model *actually* used. If neither path is configured, the CLI auto-discovers in `~/llm/models/`: 7B-IQ2 first, then 1.8B-Q8_0. Verified live with a deliberately corrupted primary GGUF: fallback engaged, translation completed. Want pure speed instead? Swap the two paths and set `parallel = 4`, `workers = 4`.

**Can I use a different OpenAI-compatible endpoint?**
Yes — anything exposing `POST /v1/chat/completions`. Three setups:

```bash
# 1) Local server you run yourself (no key needed)
llama-server -m your-model.gguf -ngl 99 -c 16384 -np 4 --jinja --host 127.0.0.1 --port 8091 &
everything2epub book.pdf --endpoint http://127.0.0.1:8091/v1 --to it

# 2) The CLI manages the server for you (default): just set model_path, nothing to run manually

# 3) Cloud OpenAI-compatible API (key via env, model name if required)
E2E_API_KEY=sk-... everything2epub book.epub --endpoint https://api.example.com/v1 --model-name some-model --to it
```

The client auto-detects the dialect: local/private hosts get llama.cpp sampling parameters (`top_k`, `repeat_penalty`), remote hosts get the plain OpenAI parameter set (override with `--endpoint-flavor`). For local GGUFs served this way, EOS-patched files are recommended (above).

**Can I use my coding agent's model (Claude/GPT via OpenCode/Codex) for the translation?**
Not directly — and you don't need to. Agent providers are not exposed as a generic chat-completions endpoint you can point this CLI at; the agent *orchestrates* this tool, it isn't a translation server. If you want a frontier cloud model translating instead of the local one, use setup (3) above with any provider's OpenAI-compatible API.

**Do I need a GPU? What if I only have CPU?**
No — a CPU build of llama.cpp works (point `[model] llama_server` or `--llama-server` at it; when the CLI starts the server it always passes `-ngl 99`, which a CPU build simply ignores). Expect much slower translation (minutes become hours for a book) and very slow OCR. The GPU is strongly recommended but nothing in the pipeline requires it.

**Windows / macOS?**
All measurements are from Linux. The components (Pandoc, Calibre, poppler-utils, llama.cpp) exist on all platforms, but two Linux-isms to adjust: the automatic `llama-server` search looks in `~/llm/bin/*/llama-server` (set `[model] llama_server` explicitly elsewhere), and `scripts/setup.sh` is a bash script.

### Engines: which one for my PDF?

| Your PDF | Use | Command |
| Not sure / mixed | `auto` (default): detects scans structurally (full-page images via poppler, no model) and picks OCR or Calibre | *(nothing — default)* |
| Born-digital, images matter (photos, art, covers) | `calibre` | `--pdf-engine calibre` |
| Born-digital, messy layout/tables, structure first | `docling` | `--pdf-engine docling` (+ `[tools] docling_python`) |
| Scanned, image-only, no usable text layer | `ocr` | `--pdf-engine ocr` (+ OCR paths in `[tools]`, poppler-utils installed) |

**Scanned PDF test before committing to a full run:** `everything2epub scan.pdf --pdf-engine ocr --ocr-max-pages 5 --no-translate` renders the first 5 pages, OCRs them, and writes an EPUB you can open to judge quality; the raw OCR Markdown is kept at `<workdir>/ocr/book.md` for inspection. If text is garbled, raise `[tools] ocr_dpi` to 300. If it says the OCR server died immediately, read `llama-server-ocr.log` in the current directory (usually VRAM or an llama.cpp build without PaddleOCR-VL support — any recent build with `--mmproj` support works; b11928 verified).

**Why not convert everything to PDF first, check it, then translate?**
PDF is a layout format: going through it loses the navigable TOC, true internal links, and original-resolution images. Normalizing directly to EPUB (per-format best tool) and translating text nodes in place preserves all three — see [docs/PIPELINE.md](docs/PIPELINE.md).

### Cover, cache, and output files

**Will the cover stay the original?**
Yes, and it is verified, not assumed. EPUB input: copied 1:1 (hash-identical). PDF input: the largest embedded image of page 1 is extracted byte-originally (`pdfimages -j`; fallback: `pdftoppm` render) and installed as the cover — this fixed a real bug where Calibre invented a decorative cover from the *filename* ("brook"). Requires `poppler-utils`; without it, Calibre's generated cover is left as-is. The translation stage never touches media files (the QA image-hash check covers the cover too).

**Where does output go, and what is the `.work` directory?**
Default output is `<sourcename>.<target>.epub` next to your input (override with `-o`). Alongside it, `<outputname>.work/` holds `intermediate.epub` (the untranslated normalized EPUB — useful to diff against) plus engine scratch work (OCR pages/Markdown, extracted media). QA writes `<output>.qa.md` (human) and `<output>.qa.json` (machine) next to the EPUB. Set `--workdir` to relocate the work directory.

**I interrupted a long translation. Do I start over?**
No. Every finished block is in the cache (`.cache/translation/translations.jsonl` by default, `[translate] cache_dir` to move it), keyed by text + target language + model file. Re-run the same command and cached blocks are reused. To force a clean re-translation: delete the cache file/dir, or point `cache_dir` elsewhere. Note the key includes the model *filename*, so switching models intentionally re-translates.

**How long does a book take?**
Rough guide on the tested machine: conversion seconds (Calibre/Pandoc) to ~7 min (Docling); translation ~100 tok/s with 4 parallel slots (≈20 min for a 70k-word book, less on cache resume); OCR ~4–8 s/page. Two knobs, often confused: `[model] parallel` = server slots (VRAM-bound), `[translate] workers` = client threads (keep ≤ slots). Raising only one of them does nothing.

### Troubleshooting (symptom → cause → exact fix)

| Symptom in log/output | Cause | Fix |
|---|---|---|
| `GGUF non trovato: …` | `model_path` points at a missing file | `ls` the path; run `./scripts/setup.sh` (downloads to `~/llm/models`), or correct `[model] model_path` / `--model-path` |
| `endpoint … non raggiungibile` | Nothing listening there, or wrong port | Check with `curl http://127.0.0.1:8091/health`; start your server (see endpoint example above) or remove `endpoint` and set `model_path` instead |
| `llama-server terminato subito` | Server crashed at startup | Read `llama-server.log` (or `llama-server-ocr.log`) in the current directory. Usual causes: out of VRAM → lower `[model] parallel`/`context_per_slot`; wrong architecture in build → update llama.cpp |
| `tool 'pandoc' non trovato` (same for `ebook-convert`) | Not in `PATH` | Install it, or set `[tools] pandoc = "/full/path/pandoc"` resp. `ebook_convert = "/full/path/ebook-convert"` |
| `epubcheck: non eseguito` in QA report | No epubcheck jar / Java found | Not fatal (conversion still validated by link/image checks). To enable: download [EPUBCheck](https://github.com/w3c/epubcheck), run `java -jar`, set `[tools] epubcheck_jar = "/path/epubcheck.jar"` or `E2E_EPUBCHECK_JAR` |
| `[translate] saltata: documento gia' in 'en'` but you wanted a translation | Same-language skip: detected source == target | Use `--to <other>` or `--force-translate`. If detection itself is wrong, declare `--from-lang <code>` |
| Scanned PDF comes out as garbage with default engine | Calibre/Docling read the (bad/absent) embedded text layer | Re-run with `--pdf-engine ocr` and OCR paths configured; trial with `--ocr-max-pages 5` first |
| QA report lists broken links / epubcheck errors | Often pre-existing in the source file | Open `<output>.qa.md` for the list; run `--check-only` on the *source* EPUB to see if it already failed there. `--strict` makes the CLI exit with code 2 on QA errors (for scripts/agents) |
| Translation seems to restart from zero every run | Cache misses: different model filename, target language, or deleted cache | Keep the same `model_path` name and `cache_dir`; check the `[cache] hit=/miss=` log line |
| Port already in use / leftover server hogging VRAM | A previous run's server still alive (e.g. killed CLI) | The CLI picks a free port automatically; to clean up strays: `pkill -f llama-server` (check `pgrep -af llama-server` first — don't kill servers you use for other things) |

**Where are my books/models? Are they in git?**
No. Inputs, outputs, and weights live outside the repo (`*.pdf`, `*.epub`, `*.gguf` are git-ignored). The repository contains code and documentation only — never commit converted books.

---

Released under the **MIT License** — Copyright © 2026 Valentino Merlino; see [LICENSE](LICENSE). Third-party components keep their own licenses (full notices in [NOTICE.md](NOTICE.md)); model weights and books are never redistributed by this project. Development history, including every resolved bug, is logged in [CHANGELOG.md](CHANGELOG.md). Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
