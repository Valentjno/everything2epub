# Changelog — everything2epub

All notable features and resolved bugs, with the evidence that motivated each fix.
Dates refer to the development/test machine (RTX 3060 Laptop 6 GB).

## [Unreleased]

### Changed
- **Licensed under the MIT License** (was "all rights reserved / private"):
  `LICENSE` now carries the full MIT text (© 2026 Valentino Merlino),
  `pyproject.toml` declares MIT, README badge/footer updated, and `NOTICE.md`
  gained explicit compliance notes (GPL tools are invoked as external
  processes, never bundled/linked; Apache-2.0 model weights are downloaded by
  the user and never redistributed; books stay outside the repo).
- README is now public-project style: a **"Models you can use"** section
  (translation: 7B-IQ2 default-best, Q4_K_M borderline, Q8_0/BF16 don't fit
  6 GB, 1.8B-Q8_0 fallback, Q4_K_M/Q6_K alternatives, any OpenAI-compatible
  endpoint; OCR: PaddleOCR-VL-1.8 GGUF + mmproj, 1.6 community alternative),
  expanded thanks in Credits naming each author/project and exactly what was
  taken from them (runtime components and design inspirations), and a new
  [CONTRIBUTING.md](CONTRIBUTING.md).

### Added
- **Explicit cover QA check**: `check_cover` reports the cover entry, its SHA-256,
  and whether it is byte-identical between intermediate and final EPUB (a changed
  cover is now a QA error, not just an image-multiset difference). Cover lookup now
  also follows the EPUB2 guide (`type="cover"` → first `<img>`), which finds Calibre
  MOBI covers (`images/calibre_cover.jpg`) the old filename check missed — the same
  finder is reused when replacing PDF covers in normalization.
- **Full-format audit fixes** (MD/HTML/TXT/MOBI/ODT samples re-converted, outputs
  read and compared): derived `dc:title` for Pandoc (was "UNTITLED"/missing —
  epubcheck RSC-005) from docx core props / HTML `<title>` / first heading /
  Gutenberg pattern / filename; TXT now goes through Pandoc's Markdown reader
  (the `--from plain` format doesn't exist in Pandoc 3.x — it silently fell back
  to Calibre) with preprocessing: chapter lines (`CHAPTER I`, `Part One`, …)
  become headings (1 chapter → 39 on the test book) and end-of-line hyphenation
  is rejoined; `--resource-path` added so relative images resolve from the
  source file's directory; ODT now uses Pandoc's native reader first (Calibre
  fallback), which fixed its broken NCX/anchors in one go.
- **Generated-EPUB repair stage** (non-EPUB inputs): `<blockquote>` inline
  content wrapped in `<p>` (Calibre/MOBI output failed epubcheck RSC-005);
  broken internal links repaired (missing-file links unwrapped keeping text,
  GitHub-vs-Pandoc slug mismatches recalibrated to the real heading id,
  missing local images removed keeping alt text); legacy `toc.ncx` repaired
  (broken navPoints removed, `playOrder` renumbered); empty TOC anchors
  removed; EPUB2 `prefix` attribute dropped in `set_language` (invalid in 2.x).
  After these fixes MD/TXT/MOBI/ODT/HTML samples all pass epubcheck with
  0 broken links (previously: MD 14+5 broken, MOBI blockquote errors, ODT NCX errors).
- **Automatic scan detection** (`pdf_engine = "auto"`, now the default): without
  any model, poppler evidence (text-layer chars/page, full-page image coverage
  corrected by declared ppi, fonts/page) classifies the PDF; scans go to the OCR
  engine when configured, everything else to Calibre (with an explicit warning
  when a scan is detected but OCR isn't configured). Verified live: Brook →
  Calibre, Golden Farmer (1833 scan) → OCR, synthetic image-only page → OCR.
- **Best-model default with automatic fallback**: the default profile now uses
  Hy-MT3-7B-IQ2 (best quality fitting 6 GB per Tencent's benchmarks, ~19 tok/s
  single-stream locally) and falls back to 1.8B-Q8_0 if the server fails to
  start (`fallback_model_path` / `--fallback-model-path` / `E2E_FALLBACK_MODEL_PATH`;
  discovery in `~/llm/models/` when unconfigured; cache key follows the model
  actually used). Verified live with a corrupted primary GGUF.
- **Model citations & benchmarks in the README**: full Hy-MT3 references
  (arXiv:2611.27673, model cards, TransRubric), the paper's quantization table,
  general-translation aggregates, and the 102-language summary.

### Changed
- **Default target language is now English** (was Italian). The source language
  is auto-detected from the document (`langdetect.py`: stopword heuristic for
  en/it/fr/de/es/pt, `None` when evidence is insufficient). If source == target,
  translation is skipped and the intermediate EPUB is copied untouched — no model
  server is even started (verified: English book → byte-identical copy;
  `--force-translate` overrides). An explicit `--from-lang` wins over detection,
  with a warning when they disagree.
- README restructured agent-first (copy-paste prompt for OpenCode/Codex/Claude Code
  with requirement checks + run/verify steps), with a minimum-vs-tested
  requirements table and a manual no-agent flow.

### Added
- **OCR inline-figure preservation** (no new model needed): full illustration
  pages were already kept whole; inline figures are now cropped from the rendered
  page — via Docling layout `PictureItem` boxes when `docling_python` is set
  (`docling_layout.py` subprocess), else an ink-projection heuristic (Pillow,
  new `ocr` extra) — and inserted into the page Markdown at the VL placeholder,
  before its caption, or at page end. Verified on a synthetic text+chart page:
  exact chart crop in the EPUB, epubcheck OK. (Raw PaddleOCR-VL `OCR:` output
  contains only text+caption, no figure placeholder, hence external cropping.)
- **Model benchmarks & profiles**: paper scores (7B-IQ2 ≈89.6 vs 1.8B-Q8 ≈82.1
  aggregate) and local `llama-bench`/server measurements. Corrected record: the
  early "~2 tok/s" 7B server readings were a KV/VRAM-spill artifact of
  `-c 8192 -np 2`; with `-c 4096 -np 1` the 7B-IQ2 server does ~19 tok/s
  single-stream (50 tok/s bench). Setup now downloads the official **1.8B Q8_0**
  (best 1.8B quant, EOS already correct — the old script looked for a Q6_K file
  that doesn't exist in Tencent's official repo) as the speed default, with an
  opt-in `DOWNLOAD_7B_IQ2=1` quality profile (parallel=1/ctx4096/workers=1).
- **Remote/OpenAI endpoint support**: `Translator` now auto-detects endpoint
  flavor (local → llama.cpp params incl. `top_k`/`repeat_penalty`; remote →
  plain OpenAI params), sends `Authorization: Bearer` when `E2E_API_KEY`/`api_key`
  is set, and includes the `model` field when `model_name` is configured
  (`--endpoint-flavor`, `--api-key`, `--model-name` CLI flags). Clarified in the
  FAQ: a coding agent's own model (Claude/GPT via OpenCode/Codex) is *not* a
  chat-completions endpoint and is not needed — the agent orchestrates this CLI,
  which translates with a small local MT model (or your chosen endpoint).
- **OCR engine for scanned PDFs** (`pdf_engine = "ocr"`): pages rendered with
  `pdftoppm`, read by PaddleOCR-VL-1.8 (official GGUF + `--mmproj` via llama.cpp,
  prompt `OCR:`, temp 0) into per-page Markdown; running headers/page numbers
  stripped; illustration-only pages kept as full-page images; assembled via Pandoc
  into the usual intermediate EPUB (translation + QA unchanged downstream).
  Conceptually inspired by pdf2epub-ai's stage design (layout → order → running
  headers → figures) but implemented from scratch — its PolyForm Noncommercial
  license forbids reusing its code. Verified on *The Golden Farmer* (1833 scan,
  Internet Archive, 54 pp @300 dpi): ~4 min OCR, near-perfect text, EPUBCheck OK
  after translated sample. Config: `ocr_model_path`, `ocr_mmproj_path`,
  `ocr_endpoint`, `ocr_dpi`, `ocr_max_pages`; `setup.sh` downloads the weights.
- **Real-cover preservation for PDFs**: page-1 embedded image (byte-original via
  `pdfimages -j`, fallback `pdftoppm` render) becomes the EPUB cover.

### Fixed
- **Calibre generic cover**: converting a PDF without cover metadata made Calibre
  generate a decorative cover from the *filename* (measured on Brook: a template
  showing the word "brook", different on every run) instead of the book's real
  cover, which is page 1 of the PDF. Now replaced after normalization
  (`apply_pdf_cover`); when the intermediate has no cover at all (Pandoc/OCR path)
  one is added properly (image item + `cover.xhtml` in spine + guide reference).
  EPUB inputs were already byte-identical (verified by SHA-256).
- **OCR illustration page path**: page-image references in the assembled Markdown
  missed the `pages/` prefix, so Pandoc silently dropped them.
- **PDF title truncation**: IA titles were cut mid-word at 200 chars; now cut at a
  word boundary at 300 chars.
- **Segment fallback could translate fragments without context** (residual, documented):
  a short semantic fragment (e.g. `<em>can</em>`) translated by the segment fallback
  lacks its verbal context. Mitigation planned: translate the flattened sentence and
  realign segments proportionally (same technique now used for transparent spans).
  Not observed in current test books — short semantic markers (e.g. `<i>objective</i>`)
  translate correctly.

## [0.1.0] — 2026-12-16

First working release: full pipeline (normalize → translate → rebuild → QA),
proven end-to-end on a full 72k-word EPUB, a PDF book, and a DOCX with images/links.

### Added (features)
- Format normalization to intermediate EPUB: EPUB passthrough (1:1 copy),
  Pandoc for DOCX/MD/HTML/TXT, Calibre for PDF/MOBI/AZW3/ODT, optional Docling engine.
- Local translation with Hy-MT3 via llama.cpp; official Tencent prompt templates
  (default / delimiters / terminology); configurable target language (102 languages).
- Markup-safe block translation: semantic inline elements protected by
  `⟦n⟧…⟦/n⟧` delimiters; long blocks split at sentence boundaries (marker-depth 0 only).
- Domain glossary (`term = translation` per line), injected only into blocks that
  contain the term (official "Reference the following translations" template).
- Persistent translation cache (JSONL) keyed by text+language+model — interrupted
  books resume without re-translating finished blocks.
- Automatic llama.cpp server lifecycle (start/wait-health/stop) or external endpoint.
- QA stage on every run: EPUBCheck, internal link/anchor resolution, image SHA-256
  byte-identity between intermediate and final EPUB, `*.qa.md` + `*.qa.json` reports,
  `--strict` exit code 2.
- Configuration: `everything2epub.toml` + `E2E_*` env vars + CLI overrides
  (precedence CLI > env > TOML > defaults), `--check-only`, `--no-translate`,
  `--max-chapters` / `--max-blocks` trial modes.
- `scripts/setup.sh` (venv, model download via HF API, EOS patch, tool checks) and
  `scripts/patch_eos.py`.
- Test suite: markup round-trip, transparent spans, synthetic EPUB end-to-end
  (images byte-identical, links resolve, language updated).

### Fixed (bugs resolved, with evidence)
- **GGUF EOS bug (Tencent Hy-MT3-1.8B)**: `tokenizer.ggml.eos_token_id = 3` instead of
  `120020` (`<｜hy_place▁holder▁no▁2｜>`) → llama.cpp never stops; model loops invented
  sentences up to `max_tokens` (measured: 31 s of garbage for one sentence).
  Fixed by `scripts/patch_eos.py` (rewrites those 4 metadata bytes in a `.eosfix.gguf`
  copy; verified: clean stops, `finish_reason=stop`).
- **Runaway generation safety net**: stop strings + `max_tokens` proportional to source
  length + output cleanup, for any endpoint serving a non-patched GGUF.
- **Prompt leak into output**: on some blocks the model prepended a paraphrase of the
  delimiter instructions (measured on Brook: *"Devi mantenere esattamente lo stesso
  numero di delimitatori…"*). Fixed with leak-pattern detection
  (`has_instruction_leak`): block attempt is rejected and retried; leaked outputs are
  never written to the cache (cache format bumped to `v4` to invalidate poisoned entries).
- **Presentational-span fragmentation (the "Io PUO' Prendi" case)**: Calibre splits
  `I <span>CAN </span>take…`; marker-protecting the span left `CAN` untranslated, and the
  segment fallback translated `CAN`/`take` in isolation. Fixed: presentational `<span>`s
  are transparent during translation (kept inline, full sentence context) and reinserted
  afterwards by proportional word mapping. Result on the real block:
  *"Posso prendere qualsiasi spazio vuoto e chiamarlo un palco nudo."*
- **Typographic ALL-CAPS instability**: with `I CAN take…` the model variably produced
  `POTONO` / `POTOSO` / `POTOREI`; with `can` lowercase it is stable and correct in all
  trials. Fixed with `normalize_caps_for_mt` (lowercase ≥3-letter ALL-CAPS tokens in
  model input; acronym allow-list; verified BBC/USA are regenerated correctly by the model).
- **Pandoc language `C` (EPUBCheck OPF-092)**: Pandoc inferred `dc:language`/`xml:lang="C"`
  from the system locale (`LANG=C.UTF-8`). Fixed twice: explicit `lang` metadata to Pandoc
  (`und` or the configured source language) and `xml:lang` correction in `set_language`.
- **Pandoc empty spans in nav (EPUBCheck RSC-005)**: DOCX anchor bookmarks become empty
  `<span>`s inside the TOC nav, which EPUBCheck rejects. Fixed by
  `fix_nav_empty_spans`: removes empty nav spans, preserves their tail text, and transfers
  the span `id` to the parent `<a>` so anchors keep resolving.
- **Docling images dropped**: default HTML export uses `image_mode=PLACEHOLDER` → 0 `<img>`
  despite detected pictures. Fixed with `ImageRefMode.EMBEDDED` (verified on a test PDF:
  media file present in the EPUB). Also removed the obsolete
  `settings.allow_external_plugins` line (current Docling rejects it) and fixed relative-path
  resolution in the Docling subprocess (paths are now absolute).
- **`--no-translate` ignored `-o`**: output stayed inside the workdir. Fixed by copying the
  intermediate to the requested output path.
- **7B community GGUF too slow for this GPU**: measured ~1.5–3.7 tok/s at 5.9 GB VRAM
  (vs ~100 tok/s for the 1.8B at ~2 GB). Not a code bug — recorded as a measured decision:
  1.8B Q6_K is the default; the 7B remains configurable.

### Measured results (development machine)
- Full EPUB book (72,040 words) translated: 2,582 blocks, 0 failed, EPUBCheck OK,
  797/797 links resolved, 5/5 images byte-identical. ~27 min on 4 parallel slots.
- PDF book via Calibre: EPUBCheck OK; Docling alternative measured at 434 s with
  fewer paragraph splits but re-rendered images and lost italics (see docs/PIPELINE.md).
- DOCX via Pandoc: EPUBCheck OK after the two fix-ups above; images byte-identical.
