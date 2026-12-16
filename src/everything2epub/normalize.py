"""Normalizzazione di qualunque formato in un EPUB intermedio.

Regola chiave (scelta di design, vedi docs/PIPELINE.md): NON si passa dal PDF.
Ogni formato viene portato all'EPUB con il miglior tool per quel formato:
  epub  -> copia 1:1 (nessuna perdita)
  docx/md/html/txt -> Pandoc (immagini byte-identiche, link interni)
  pdf   -> Calibre (default: conserva le immagini embedded originali)
           oppure Docling (struttura/ordine di lettura migliori, immagini
           ri-renderizzate a images_scale=3)
  altro (mobi, azw3, odt, ...) -> Calibre
La traduzione avviene DOPO, sull'EPUB intermedio, senza mai toccare le immagini.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from .config import Settings

PANDOC_FORMATS = {".docx", ".md", ".markdown", ".html", ".htm", ".txt", ".rst", ".org", ".tex", ".ipynb"}


class NormalizeError(RuntimeError):
    pass


def _run(cmd: list[str], cwd: Path | None = None, log=print) -> None:
    log("[normalize] " + " ".join(cmd))
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-2000:]
        raise NormalizeError(f"comando fallito ({proc.returncode}): {' '.join(cmd)}\n{tail}")


def _which(name: str, settings_value: str = "") -> str:
    if settings_value and shutil.which(settings_value):
        return shutil.which(settings_value)
    if settings_value and Path(settings_value).is_file():
        return settings_value
    found = shutil.which(name)
    if found:
        return found
    raise NormalizeError(
        f"tool '{name}' non trovato in PATH. Installalo (pandoc/calibre) "
        "oppure imposta il percorso in everything2epub.toml [tools]."
    )


def _remove_keep_tail(parent, child) -> None:
    tail = child.tail
    if tail:
        idx = list(parent).index(child)
        if idx > 0:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
    parent.remove(child)


def fix_nav_empty_spans(epub_path: Path, log=print) -> None:
    """Rimuove gli <span> vuoti dentro la nav del TOC.

    Pandoc (da DOCX con bookmark OLE_LINK) li genera come ancore vuote:
    epubcheck li rifiuta ("Spans within nav elements must contain text",
    RSC-005) anche se l'intermedio non viene tradotto. Preserviamo il testo
    in coda allo span e trasferiamo l'id al <a> padre se presente.
    Gli EPUB gia' puliti restano invariati (lo ZIP non viene riscritto).
    """
    from .epubdoc import EpubBook, _parse_xml, _serialize, localname

    try:
        book = EpubBook(epub_path)
    except Exception:
        return
    nav_paths = []
    for item in book.manifest.values():
        href = item.get("href", "")
        if "nav" in item.get("properties", "") or Path(href).name.lower().startswith("nav."):
            nav_paths.append(book.resolve(href))
    modified: dict[str, bytes] = {}
    changed = False
    for nav_path in nav_paths:
        if nav_path not in book.by_name:
            continue
        root = _parse_xml(book.by_name[nav_path])
        parents = {c: p for p in root.iter() for c in p}
        for elem in list(root.iter()):
            if localname(elem.tag) != "span":
                continue
            if len(elem) > 0 or (elem.text and elem.text.strip()):
                continue
            parent = parents.get(elem)
            if parent is None:
                continue
            el_id = elem.get("id")
            if el_id and parent.get("id") is None and localname(parent.tag) == "a":
                parent.set("id", el_id)
            _remove_keep_tail(parent, elem)
            changed = True
        if changed:
            head = book.by_name[nav_path][:2000].decode("utf-8", errors="ignore")
            import re

            m = re.search(r"<!DOCTYPE[^>]*>", head, re.I | re.S)
            modified[nav_path] = _serialize(root, m.group(0) if m else None)
    if not changed:
        return
    log("[normalize] rimossi <span> vuoti nella nav (fix epubcheck RSC-005)")
    tmp = epub_path.with_suffix(".tmp.epub")
    with zipfile.ZipFile(tmp, "w") as zout:
        for info, data in book.entries:
            payload = modified.get(info.filename, data)
            zi = zipfile.ZipInfo(info.filename)
            zi.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            zout.writestr(zi, payload)
    tmp.replace(epub_path)


def detect_format(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".epub":
        return "epub"
    if ext in (".docx", ".odt", ".pptx", ".xlsx"):
        return "zip-office"
    if ext == ".pdf":
        return "pdf"
    return ext.lstrip(".") or "unknown"


def _pandoc_convert(src: Path, out: Path, settings: Settings, workdir: Path, log=print) -> None:
    pandoc = _which("pandoc", settings.pandoc)
    media = workdir / "pandoc-media"
    # Lingua esplicita: senza, Pandoc la indovina dalla locale di sistema e
    # su LANG=C.UTF-8 scrive dc:language/xml:lang="C" (epubcheck OPF-092).
    from .llm import language_code

    src_lang = settings.source_language
    lang_meta = "und" if (not src_lang or src_lang == "auto") else language_code(src_lang)
    cmd = [
        pandoc, str(src), "-o", str(out),
        "--extract-media", str(media),
        "--metadata", f"lang={lang_meta}",
    ]
    # per i .txt forziamo il reader plain (pandoc lo indovina, ma esplicito e' meglio)
    if src.suffix.lower() == ".txt":
        cmd[1:1] = ["--from", "plain"]
    _run(cmd, log=log)


def _calibre_convert(src: Path, out: Path, settings: Settings, log=print) -> None:
    conv = _which("ebook-convert", settings.ebook_convert)
    _run([conv, str(src), str(out)], log=log)


def _docling_convert(src: Path, out: Path, settings: Settings, workdir: Path, log=print) -> None:
    python = settings.docling_python or sys.executable
    # percorsi assoluti: il sottoprocesso gira con cwd=workdir
    html = (workdir / "docling.html").resolve()
    src = src.resolve()
    out = out.resolve()
    cmd = [python, "-m", "everything2epub.docling_export", str(src), str(html)]
    env_note = ""
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=workdir)
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-2000:]
        raise NormalizeError(
            "Docling fallito. Usa un venv con docling installato "
            f"(docling_python in config) oppure pdf_engine='calibre'.\n{env_note}{tail}"
        )
    pandoc = _which("pandoc", settings.pandoc)
    media = (workdir / "docling-media").resolve()
    _run(
        [pandoc, str(html), "-o", str(out), "--extract-media", str(media), "--resource-path", str(workdir.resolve())],
        log=log,
    )


def _normalize_to_epub_impl(
    src: str | Path,
    out_epub: str | Path,
    settings: Settings,
    workdir: Path,
    log=print,
) -> Path:
    src = Path(src)
    out_epub = Path(out_epub)
    if not src.is_file():
        raise NormalizeError(f"file di input non trovato: {src}")
    workdir.mkdir(parents=True, exist_ok=True)
    out_epub.parent.mkdir(parents=True, exist_ok=True)
    fmt = detect_format(src)
    ext = src.suffix.lower()

    if fmt == "epub":
        shutil.copyfile(src, out_epub)
        log("[normalize] EPUB in input: copia 1:1 (grafica e link intatti)")
        return out_epub

    if fmt == "pdf":
        engine = (settings.pdf_engine or "calibre").lower()
        if engine == "docling":
            _docling_convert(src, out_epub, settings, workdir, log=log)
        else:
            _calibre_convert(src, out_epub, settings, log=log)
        return out_epub

    if ext in PANDOC_FORMATS:
        try:
            _pandoc_convert(src, out_epub, settings, workdir, log=log)
            return out_epub
        except NormalizeError:
            log("[normalize] Pandoc fallito/non disponibile: ripiego su Calibre")
            _calibre_convert(src, out_epub, settings, log=log)
            return out_epub

    # tutto il resto (docx e' in PANDOC_FORMATS; mobi/azw3/odt/pptx...)
    if ext in {".mobi", ".azw3", ".azw", ".odt", ".pptx", ".xlsx", ".lit", ".chm", ".fb2", ".cbz"}:
        _calibre_convert(src, out_epub, settings, log=log)
        return out_epub

    # ultima spiaggia: prova Pandoc, poi Calibre
    try:
        _pandoc_convert(src, out_epub, settings, workdir, log=log)
    except NormalizeError:
        _calibre_convert(src, out_epub, settings, log=log)
    return out_epub


def normalize_to_epub(
    src: str | Path,
    out_epub: str | Path,
    settings: Settings,
    workdir: Path,
    log=print,
) -> Path:
    result = _normalize_to_epub_impl(src, out_epub, settings, workdir, log=log)
    fix_nav_empty_spans(Path(result), log=log)
    return result


def is_epub(path: Path) -> bool:
    if path.suffix.lower() != ".epub":
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            return "mimetype" in zf.namelist()
    except zipfile.BadZipFile:
        return False
