# Contributing to everything2epub

Thanks for your interest! This project is a thin, MIT-licensed orchestration
layer around mature external tools (Pandoc, Calibre, Docling, llama.cpp,
EPUBCheck) and local models (Hy-MT3, PaddleOCR-VL). Contributions that keep
it thin, tested, and honest about its limits are very welcome.

## Getting set up

```bash
git clone <your-fork-url> && cd everything2epub
./scripts/setup.sh   # venv (with .[ocr] extras) + model downloads; see README
cp config.example.toml everything2epub.toml
```

External tools needed for full runs: `pandoc`, `ebook-convert` (Calibre),
`pdftoppm`/`pdfimages` (poppler-utils), a `llama-server` binary, and
optionally EPUBCheck + Java. See the README's Requirements section.

## Ground rules

- **Never commit books or models**: `*.pdf`, `*.epub`, `*.docx`, `*.gguf` and
  the translation cache are git-ignored on purpose. Use synthetic fixtures
  (see `tests/test_epub_roundtrip.py`) for tests.
- **Thin by design**: new format/model support should reuse external tools
  (subprocess/HTTP) rather than vendoring parsers. Runtime dependencies stay
  minimal (`lxml` + optional extras).
- **License hygiene**: this codebase is MIT. Do not copy code from
  copyleft or noncommercial projects (e.g. PolyForm NC) — take design ideas,
  not code, and credit them in `NOTICE.md` and the README Credits section.
  New third-party dependencies must be cited in `NOTICE.md` with their
  license before merging.
- **Docstrings in NumPy style** (`Parameters` / `Returns` / `Raises`) for
  public APIs, matching the existing modules.

## Running the tests

```bash
uv run --with lxml --with pytest --with pillow python -m pytest tests -q
# or, inside the setup venv:
.venv/bin/python -m pytest tests -q
```

Tests must not require network, a GPU, or the model weights — long-running
real-book checks belong in manual verification against the QA report
(`<output>.qa.md`), not in the test suite.

## Making changes

1. Branch from `main`, keep changes focused.
2. Add/extend tests for behavior changes (especially edge cases: broken
   links, cover preservation, same-language skip, scan detection).
3. Update `CHANGELOG.md` (Unreleased section) describing features and any
   resolved bugs with the evidence that motivated them.
4. Run the full test suite and, for pipeline changes, one real conversion
   per affected format, reading the output yourself before submitting.
5. Open a pull request describing what changed, why, and how you verified it.

## Reporting bugs

Include: the exact command, the `[lang]`/`[normalize]`/`[qa]` log lines, the
QA report (`*.qa.md`), tool versions (`pandoc --version`,
`ebook-convert --version`, `llama-server --version`), and whether the problem
already exists in the source file (check with `--check-only`).
