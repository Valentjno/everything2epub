# NOTICE — third-party components and copyrights

Everything in this repository is original work by its author, except for the
third-party components listed below, which are **invoked as external tools or
used as a library dependency** — no third-party source code is copied into
this repository, and no model weights or book files are redistributed here
(they are git-ignored and must be obtained by each user from their sources).

## This project

Copyright © 2026 Valentino Merlino.

Released under the MIT License — see [LICENSE](LICENSE) for the full text.

### License compliance notes

- This codebase is MIT-licensed. Third-party components below keep their own
  licenses; their copyright and permission notices are recorded here.
- **GPL tools are not bundled or linked**: Pandoc (GPL-2.0-or-later) and Calibre
  (GPL-3.0) are invoked as separate external processes the user installs; no GPL
  code is included in this repository, so distributing this MIT-licensed code
  does not impose copyleft on it.
- **Model weights are not redistributed**: Hy-MT3 and PaddleOCR-VL GGUF files
  (Apache-2.0) are downloaded by the user from their publishers at setup time
  and are git-ignored. Users must comply with those licenses for their own use
  and any redistribution of weights.
- **Books are never part of this repository**: input/output documents
  (`*.pdf`, `*.epub`, `*.docx`, …) are git-ignored and remain the property of
  their rights holders; convert only works you have the right to process.
- Design-inspiration projects listed below contributed ideas only; no code was
  copied from them (in particular, nothing from the PolyForm Noncommercial
  project pdf2epub-ai, whose code this project does not use).

## Runtime components

| Component | Copyright / holder | License (SPDX) | How it is used |
|---|---|---|---|
| [Hy-MT3](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF) translation models (Tencent) | Tencent / Tencent Hunyuan | Apache-2.0 | GGUF weights downloaded by the user at setup time; never committed. `scripts/patch_eos.py` only corrects the `eos_token_id` metadata value. |
| [PaddleOCR-VL](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF) (PaddlePaddle) | PaddlePaddle / Baidu | Apache-2.0 | GGUF + mmproj weights downloaded by the user at setup time; never committed. OCR engine for scanned PDFs. |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | © 2023–2026 The ggml authors | MIT | External inference server (`llama-server` binary), started/stopped by the CLI. |
| [Pandoc](https://pandoc.org) | John MacFarlane and contributors | GPL-2.0-or-later | External CLI for DOCX/MD/HTML/TXT → EPUB normalization. |
| [Calibre](https://calibre-ebook.com) | Kovid Goyal and contributors | GPL-3.0 | External CLI (`ebook-convert`) for PDF/MOBI/AZW3/ODT → EPUB normalization. |
| [Docling](https://github.com/docling-project/docling) | The Docling Contributors | MIT | Optional Python library, run in a separate user-managed venv for the alternative PDF engine. |
| [EPUBCheck](https://github.com/w3c/epubcheck) | © 2007 Adobe Systems Incorporated; © 2008 IDPF; © 2017 W3C (MIT, ERCIM, Keio, Beihang) | BSD-3-Clause | External validator invoked during QA (requires a Java runtime, e.g. Eclipse Temurin, GPL-2.0-or-later with Classpath Exception — also external, not redistributed). |
| [lxml](https://lxml.de) | ElementTree and contributors (based on libxml2, MIT) | BSD-3-Clause | Sole runtime Python dependency, for XML/XHTML parsing. |
| Python standard library | Python Software Foundation | PSF-2.0 | Runtime. |

Full license texts are available in each project's repository (linked above).

## Design references (studied, no code copied)

The following projects were read for design inspiration during development.
No code from them is included here; their licenses remain with their authors
and apply to their own repositories only:

| Project | License | Role in this project's history |
|---|---|---|
| [tajirhas9/pdf2epub-ai](https://github.com/tajirhas9/pdf2epub-ai) — © 2026 Syed Tajir Hasnain | PolyForm Noncommercial 1.0.0 | Page-level QA mindset for PDF conversion. **Not used as a dependency**: the noncommercial license is incompatible with reuse, so this project implements its own (different) pipeline on Pandoc/Calibre/Docling. |
| [yihong0618/bilingual_book_maker](https://github.com/yihong0618/bilingual_book_maker) — © 2023 yihong | MIT | In-place bilingual book translation workflow reference. |
| [oomol-lab/epub-translator](https://github.com/oomol-lab/epub-translator) — © 2025 OOMOL Lab | MIT | EPUB-in-place translation approach reference. |
| [wisupai/e2m](https://github.com/wisupai/e2m) | reference only | Everything-to-EPUB normalization idea that motivated routing every format through a single intermediate EPUB. |

## Trademarks

All product, model, and project names mentioned in this repository (Pandoc,
Calibre, Docling, EPUBCheck, llama.cpp, Hy-MT3, and others) are trademarks or
registered trademarks of their respective owners. Their mention is nominative
only and does not imply endorsement or sponsorship.
