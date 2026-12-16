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

import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from .config import Settings

PANDOC_FORMATS = {".docx", ".odt", ".md", ".markdown", ".html", ".htm", ".txt", ".rst", ".org", ".tex", ".ipynb"}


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
        # ancore TOC senza testo (es. sezione Pandoc pre-titolo): rimuovi la voce <li>
        parents = {c: p for p in root.iter() for c in p}
        for elem in list(root.iter()):
            if localname(elem.tag) != "a":
                continue
            if "".join(elem.itertext()).strip():
                continue
            parent = parents.get(elem)
            if parent is None:
                continue
            if localname(parent.tag) == "li":
                grand = parents.get(parent)
                if grand is not None:
                    _remove_keep_tail(grand, parent)
                    changed = True
                    continue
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


def _rewrite_epub_docs(epub_path: Path, transform, log=print, label: str = "") -> bool:
    """Applica `transform(root, doc_path) -> bool` a ogni documento XHTML.

    Riscrive lo ZIP solo se almeno un documento cambia. Ritorna True se ha riscritto.
    """
    from .epubdoc import EpubBook, _parse_xml, _serialize

    try:
        book = EpubBook(epub_path)
    except Exception:
        return False
    modified: dict[str, bytes] = {}
    for doc_path in [n for n in book.by_name if n.lower().endswith((".xhtml", ".html"))]:
        try:
            root = _parse_xml(book.by_name[doc_path])
        except Exception:
            continue
        if transform(root, doc_path):
            head = book.by_name[doc_path][:2000].decode("utf-8", errors="ignore")
            import re as _re

            m = _re.search(r"<!DOCTYPE[^>]*>", head, _re.I | _re.S)
            modified[doc_path] = _serialize(root, m.group(0) if m else None)
    if not modified:
        return False
    tmp = epub_path.with_suffix(".tmp.epub")
    with zipfile.ZipFile(tmp, "w") as zout:
        for info, orig in book.entries:
            payload = modified.pop(info.filename, orig)
            zi = zipfile.ZipInfo(info.filename)
            zi.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            zout.writestr(zi, payload)
        for name, payload in modified.items():
            zout.writestr(name, payload)
    tmp.replace(epub_path)
    if label:
        log(label)
    return True


_BLOCK_TAGS_FIX = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "div", "ul", "ol", "li", "table",
    "blockquote", "pre", "hr", "section", "article", "figure", "figcaption",
    "dl", "address", "header", "footer", "main", "nav", "aside",
}


def fix_blockquotes(epub_path: Path, log=print) -> bool:
    """Avvolge il contenuto inline dei `<blockquote>` in `<p>` (validita' XHTML).

    Calibre (sorgenti MOBI soprattutto) genera `<blockquote><a …>testo</a>`
    senza elemento blocco: epubcheck rifiuta (RSC-005, content model di
    blockquote). Le esecuzioni inline vengono raggruppate in `<p>` nuovi,
    quelle a blocco restano dove sono.
    """
    from .epubdoc import localname

    def transform(root, _doc: str) -> bool:
        changed = False
        for bq in list(root.iter()):
            if localname(bq.tag) != "blockquote":
                continue
            children = list(bq)
            has_inline = bool(bq.text and bq.text.strip()) or any(
                isinstance(c.tag, str) and localname(c.tag) not in _BLOCK_TAGS_FIX
                for c in children
            )
            if not has_inline:
                continue
            changed = True
            new_nodes: list = []
            current_p = None

            def flush():
                nonlocal current_p
                if current_p is not None:
                    new_nodes.append(current_p)
                    current_p = None

            def open_p(text=None):
                nonlocal current_p
                p = bq.makeelement(
                    f"{{{bq.nsmap.get(None, 'http://www.w3.org/1999/xhtml')}}}p", {}
                )
                p.text = text
                current_p = p
                return p

            if bq.text and bq.text.strip():
                open_p(bq.text)
            bq.text = None
            for child in list(bq):
                bq.remove(child)
                if isinstance(child.tag, str) and localname(child.tag) in _BLOCK_TAGS_FIX:
                    flush()
                    new_nodes.append(child)
                else:
                    if current_p is None:
                        open_p()
                    current_p.append(child)
            flush()
            for node in new_nodes:
                bq.append(node)
        return changed

    return _rewrite_epub_docs(
        epub_path, transform, log,
        "[normalize] riparati <blockquote> con contenuto inline (avvolti in <p>)",
    )


def _slug_norm(s: str) -> str:
    import re as _re

    s = _re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return _re.sub(r"-+", "-", s)


def _repair_fragment(frag: str, ids: set[str]) -> str | None:
    """Trova l'id reale più vicino a un frammento rotto (slug Pandoc vs GitHub)."""
    target = _slug_norm(frag)
    exact = [i for i in ids if _slug_norm(i) == target]
    if len(exact) == 1:
        return exact[0]
    prefix = [
        i for i in ids
        if _slug_norm(i).startswith(target + "-") or target.startswith(_slug_norm(i) + "-")
    ]
    return prefix[0] if len(prefix) == 1 else None


def _unwrap_element(parent, elem) -> None:
    """Sostituisce `elem` con i suoi figli nel padre, preservando testi e code."""
    idx = list(parent).index(elem)
    if elem.text:
        if idx > 0:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + elem.text
        else:
            parent.text = (parent.text or "") + elem.text
    children = list(elem)
    for offset, child in enumerate(children):
        parent.insert(idx + offset, child)
    if elem.tail:
        if children:
            children[-1].tail = (children[-1].tail or "") + elem.tail
        elif idx > 0:
            prev = parent[idx - 1]
            prev.tail = (prev.tail or "") + elem.tail
        else:
            parent.text = (parent.text or "") + elem.tail
    parent.remove(elem)


def fix_broken_links(epub_path: Path, log=print) -> bool:
    """Ripara i riferimenti interni rotti generati dalla conversione.

    Link a file assenti dall'EPUB (tipici dei Markdown con link a file del
    repo) vengono "spacchettati" conservando il testo; ancore con slug
    diverso (GitHub vs Pandoc) vengono ricalibrate sull'id reale quando la
    corrispondenza e' unica; immagini locali mancanti vengono rimosse
    (conservando l'alt come testo se presente).
    """
    import posixpath
    from urllib.parse import quote, unquote, urlsplit

    from .epubdoc import EpubBook, localname

    try:
        book = EpubBook(epub_path)
    except Exception:
        return False
    names = set(book.by_name)
    ids_by_doc: dict[str, set[str]] = {}

    def collect_ids(root, doc):
        s = set()
        for el in root.iter():
            v = el.get("id") or el.get("{http://www.w3.org/XML/1998/namespace}id")
            if v:
                s.add(v)
        ids_by_doc[doc] = s

    # pre-raccolta: le ancore possono puntare a documenti processati dopo
    from .epubdoc import _parse_xml

    for doc_name in [n for n in book.by_name if n.lower().endswith((".xhtml", ".html"))]:
        try:
            collect_ids(_parse_xml(book.by_name[doc_name]), doc_name)
        except Exception:
            ids_by_doc[doc_name] = set()

    def transform(root, doc_path: str) -> bool:
        collect_ids(root, doc_path)
        parents = {c: p for p in root.iter() for c in p}
        doc_dir = posixpath.dirname(doc_path)
        changed = False

        def resolve(path_part: str) -> str:
            joined = posixpath.join(doc_dir, unquote(path_part)) if doc_dir else path_part
            return posixpath.normpath(joined)

        for el in list(root.iter()):
            tag = localname(el.tag)
            parent = parents.get(el)
            if parent is None:
                continue
            if tag == "a":
                href = el.get("href") or ""
                if not href or href.startswith(("http://", "https://", "mailto:", "tel:", "data:")):
                    continue
                parts = urlsplit(href)
                frag = unquote(parts.fragment)
                resolved = resolve(parts.path) if parts.path else doc_path
                if parts.path and resolved not in names:
                    _unwrap_element(parent, el)
                    changed = True
                elif frag and resolved in ids_by_doc and frag not in ids_by_doc[resolved]:
                    fixed = _repair_fragment(frag, ids_by_doc[resolved])
                    if fixed:
                        el.set("href", (parts.path + "#" if parts.path else "#") + quote(fixed, safe=""))
                    else:
                        _unwrap_element(parent, el)
                    changed = True
            elif tag == "img":
                src = el.get("src") or ""
                if src and not src.startswith(("http://", "https://", "data:")):
                    if resolve(urlsplit(src).path) not in names:
                        alt = (el.get("alt") or "").strip()
                        if alt:
                            el.tail = (alt + (el.tail or "")) if el.tail else alt
                            # sposta l'alt come testo: usa il tail del nodo
                            prev_idx = list(parent).index(el)
                            if prev_idx == 0:
                                parent.text = (parent.text or "") + alt
                            else:
                                prev = parent[prev_idx - 1]
                                prev.tail = (prev.tail or "") + alt
                            el.tail = None
                        _remove_keep_tail(parent, el)
                        changed = True
            elif tag == "link":
                href = el.get("href") or ""
                if href and not href.startswith(("http://", "https://", "data:")):
                    if resolve(urlsplit(href).path) not in names:
                        parent.remove(el)
                        changed = True
        return changed

    return _rewrite_epub_docs(
        epub_path, transform, log,
        "[normalize] riparati link/immagini interni rotti della conversione",
    )


def fix_ncx(epub_path: Path, log=print) -> bool:
    """Ripara il `toc.ncx` legacy: rimuove navPoint con destinazioni rotte
    e rinumera i `playOrder` in sequenza (niente duplicati/ne buchi).

    Calibre genera NCX da sorgenti MOBI/ODT con navPoint che puntano a file
    inesistenti o ancore assenti; epubcheck li rifiuta tutti (RSC-005/007/012/026).
    """
    import posixpath
    from urllib.parse import unquote, urlsplit

    from .epubdoc import EpubBook, _parse_xml, _serialize

    try:
        book = EpubBook(epub_path)
    except Exception:
        return False
    ncx_path = next((n for n in book.by_name if n.lower().endswith(".ncx")), None)
    if not ncx_path:
        return False
    # id per documento target
    ids_by_doc: dict[str, set[str]] = {}
    for doc_name in [n for n in book.by_name if n.lower().endswith((".xhtml", ".html"))]:
        try:
            root = _parse_xml(book.by_name[doc_name])
            ids_by_doc[doc_name] = {
                el.get("id") for el in root.iter() if el.get("id")
            }
        except Exception:
            ids_by_doc[doc_name] = set()
    try:
        root = _parse_xml(book.by_name[ncx_path])
    except Exception:
        return False
    parents = {c: p for p in root.iter() for c in p}
    ncx_dir = posixpath.dirname(ncx_path)
    changed = False
    for el in list(root.iter()):
        if not (isinstance(el.tag, str) and el.tag.rsplit("}", 1)[-1] == "navPoint"):
            continue
        content = el.find("{http://www.daisy.org/z3986/2005/ncx/}content")
        if content is None:
            content = el.find("content")
        if content is None:
            continue
        src = content.get("src") or ""
        if not src or src.startswith(("http://", "https://")):
            continue
        parts = urlsplit(src)
        resolved = posixpath.normpath(
            posixpath.join(ncx_dir, unquote(parts.path)) if ncx_dir else unquote(parts.path)
        )
        frag = unquote(parts.fragment)
        if resolved not in book.by_name or (
            frag and frag not in ids_by_doc.get(resolved, set())
        ):
            parent = parents.get(el)
            if parent is not None:
                parent.remove(el)
                changed = True
    if not changed:
        # anche senza rimozioni, i playOrder duplicati vanno rinumerati
        orders = [el.get("playOrder") for el in root.iter() if isinstance(el.tag, str) and el.tag.rsplit("}", 1)[-1] == "navPoint"]
        expected = [str(i) for i in range(1, len(orders) + 1) if orders[i - 1] is not None]
        actual = [o for o in orders if o is not None]
        if actual == expected:
            return False
    n = 0
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag.rsplit("}", 1)[-1] == "navPoint" and el.get("playOrder") is not None:
            n += 1
            el.set("playOrder", str(n))
    tmp = epub_path.with_suffix(".tmp.epub")
    with zipfile.ZipFile(tmp, "w") as zout:
        for info, orig in book.entries:
            payload = _serialize(root, None) if info.filename == ncx_path else orig
            zi = zipfile.ZipInfo(info.filename)
            zi.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            zout.writestr(zi, payload)
    tmp.replace(epub_path)
    log("[normalize] riparato toc.ncx (navPoint rotti rimossi, playOrder rinumerati)")
    return True


def _pdf_cover_image(pdf_path: Path, workdir: Path) -> Path | None:
    """Immagine di copertina reale del PDF: la piu' grande immagine embedded
    in pagina 1 (byte originali, via pdfimages -j), fallback: render di
    pagina 1 via pdftoppm. None se poppler-utils non e' disponibile."""
    pdfimages = shutil.which("pdfimages")
    if pdfimages:
        outdir = workdir / "cover_extract"
        outdir.mkdir(parents=True, exist_ok=True)
        prefix = outdir / "img"
        proc = subprocess.run(
            [pdfimages, "-j", "-f", "1", "-l", "1", str(pdf_path), str(prefix)],
            capture_output=True, text=True,
        )
        if proc.returncode == 0:
            jpgs = [p for p in outdir.glob("img-*") if p.suffix.lower() in (".jpg", ".jpeg")]
            if jpgs:
                return max(jpgs, key=lambda p: p.stat().st_size)
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        outdir = workdir / "cover_extract"
        outdir.mkdir(parents=True, exist_ok=True)
        prefix = outdir / "page1"
        proc = subprocess.run(
            [pdftoppm, "-jpeg", "-r", "150", "-f", "1", "-l", "1", "-singlefile",
             str(pdf_path), str(prefix)],
            capture_output=True, text=True,
        )
        if proc.returncode == 0 and Path(str(prefix) + ".jpg").is_file():
            return Path(str(prefix) + ".jpg")
    return None


def apply_pdf_cover(epub_path: Path, cover_img: Path, log=print) -> bool:
    """Sostituisce la cover generica di Calibre con l'immagine reale.

    Calibre, convertendo un PDF senza metadato cover, genera una copertina
    decorativa dal nome file (misurato su Brook: template con la parola
    'brook', diverso a ogni run) invece di usare l'immagine di pagina 1,
    che nel PDF e' la copertina vera del libro. Qui rimpiazziamo i byte
    dell'entry cover esistente, senza toccare il resto."""
    from .epubdoc import EpubBook

    try:
        book = EpubBook(epub_path)
    except Exception:
        return False
    from .qa import find_cover_entry

    entry = find_cover_entry(book)
    if entry is None or entry not in book.by_name:
        return _add_cover_image(book, epub_path, cover_img, log)
    if Path(entry).suffix.lower() == ".png" and cover_img.suffix.lower() in (".jpg", ".jpeg"):
        log("[normalize] cover: formato non compatibile (png vs jpg), lascio invariato")
        return False
    data = cover_img.read_bytes()
    if data == book.by_name[entry]:
        return True
    tmp = epub_path.with_suffix(".tmp.epub")
    with zipfile.ZipFile(tmp, "w") as zout:
        for info, orig in book.entries:
            payload = data if info.filename == entry else orig
            zi = zipfile.ZipInfo(info.filename)
            zi.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            zout.writestr(zi, payload)
    tmp.replace(epub_path)
    log(f"[normalize] cover: copertina reale da pagina 1 del PDF ({cover_img.name}, {len(data)//1024} KB) al posto di quella generica")
    return True


def _add_cover_image(book, epub_path: Path, cover_img: Path, log=print) -> bool:
    """Aggiunge una cover (entry + documento cover + manifest/spine/guide)
    quando l'EPUB intermedio non ne ha una (es. Pandoc da Markdown/OCR)."""
    if cover_img.suffix.lower() not in (".jpg", ".jpeg"):
        log("[normalize] cover: nessuna entry cover e formato non JPEG, lascio invariato")
        return False
    from lxml import etree

    from .epubdoc import OPF_NS, _serialize

    prefix = (book.opf_dir + "/") if book.opf_dir else ""
    img_entry = prefix + "cover.jpg"
    doc_entry = prefix + "cover.xhtml"
    if img_entry in book.by_name or doc_entry in book.by_name:
        log("[normalize] cover: nome entry gia' occupato, lascio invariato")
        return False
    root = book.opf_tree_root
    used_ids = {item.get("id") for item in root.iter(f"{{{OPF_NS}}}item")}
    cover_id = "cover-image" if "cover-image" not in used_ids else "cover-img-1"
    doc_id = "cover-doc" if "cover-doc" not in used_ids else "cover-doc-1"
    manifest = root.find(f"{{{OPF_NS}}}manifest")
    spine = root.find(f"{{{OPF_NS}}}spine")
    if manifest is None or spine is None:
        return False
    # item immagine con properties="cover-image" (fuori spine)
    item = etree.SubElement(manifest, f"{{{OPF_NS}}}item")
    item.set("id", cover_id)
    item.set("href", "cover.jpg")
    item.set("media-type", "image/jpeg")
    item.set("properties", "cover-image")
    # item documento cover.xhtml, primo in spine
    doc_item = etree.SubElement(manifest, f"{{{OPF_NS}}}item")
    doc_item.set("id", doc_id)
    doc_item.set("href", "cover.xhtml")
    doc_item.set("media-type", "application/xhtml+xml")
    ref = etree.Element(f"{{{OPF_NS}}}itemref")
    ref.set("idref", doc_id)
    spine.insert(0, ref)
    guide = root.find(f"{{{OPF_NS}}}guide")
    if guide is None:
        guide = etree.SubElement(root, f"{{{OPF_NS}}}guide")
    reference = etree.SubElement(guide, f"{{{OPF_NS}}}reference")
    reference.set("type", "cover")
    reference.set("title", "Cover")
    reference.set("href", "cover.xhtml")
    cover_xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Cover</title>'
        '<style>img { max-width: 100%; }</style></head>'
        '<body><img src="cover.jpg" alt="Cover"/></body></html>'
    ).encode("utf-8")
    modified = {
        img_entry: cover_img.read_bytes(),
        doc_entry: cover_xhtml,
        book.opf_path: _serialize(root, None),
    }
    tmp = epub_path.with_suffix(".tmp.epub")
    with zipfile.ZipFile(tmp, "w") as zout:
        for info, orig in book.entries:
            payload = modified.pop(info.filename, orig)
            zi = zipfile.ZipInfo(info.filename)
            zi.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            zout.writestr(zi, payload)
        for name, payload in modified.items():
            zout.writestr(name, payload)
    tmp.replace(epub_path)
    log(f"[normalize] cover: aggiunta copertina reale da pagina 1 del PDF ({cover_img.name}, {len(cover_img.read_bytes())//1024} KB)")
    return True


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
    # Titolo esplicito: senza, Pandoc genera "UNTITLED" e nessun dc:title
    # (epubcheck RSC-005) quando il documento non ha metadati titolo.
    from .llm import language_code

    src_lang = settings.source_language
    lang_meta = "und" if (not src_lang or src_lang == "auto") else language_code(src_lang)
    title = _derive_title(src)  # prima del preprocess dei .txt (nome file originale)
    if src.suffix.lower() == ".txt":
        # NB: per i .txt NON esiste un reader "plain" in Pandoc 3.x (writer
        # only): pre-processiamo in Markdown (capitoli + de-sillabazione).
        src = _preprocess_txt(src, workdir)
    cmd = [
        pandoc, str(src), "-o", str(out),
        "--extract-media", str(media),
        "--resource-path", str(src.parent),
        "--metadata", f"lang={lang_meta}",
        "--metadata", f"title={title}",
    ]
    _run(cmd, log=log)


_TXT_HEADING_RE = re.compile(
    r"^(CHAPTER|PART|BOOK|CHAPITRE|PARTIE|CAPÍTULO|CAPITULO|LIBRO|Chapter|Part|Book|Chapitre|Capítulo)\b[^\n]{0,60}$"
)


def _preprocess_txt(src: Path, workdir: Path) -> Path:
    """Prepara un .txt per Pandoc: heading di capitolo + niente parole spezzate.

    - linee isolate tipo `CHAPTER I` / `Part One` -> heading Markdown `# …`
      (Pandoc spezza cosi' i capitoli invece di un unico blocco)
    - sillabazione di fine riga `exam-\\nple` -> `example`
    """
    text = src.read_text(encoding="utf-8", errors="ignore")
    text = re.sub(r"([A-Za-zÀ-ÿ])-\n([a-zà-ÿ])", r"\1\2", text)
    out_lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if (
            0 < len(stripped) <= 80
            and _TXT_HEADING_RE.match(stripped)
            and (stripped.upper() == stripped or re.fullmatch(
                r"(Chapter|Part|Book|Chapitre|Capítulo)\s+(\d+|[IVXLCDM]+|[A-Z][a-z]+)\s*\.?",
                stripped,
            ))
        ):
            out_lines.append("")
            out_lines.append(f"# {stripped.rstrip('.').title()}")
            out_lines.append("")
        else:
            out_lines.append(line)
    dest = workdir / "txt_input.md"
    dest.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return dest


def _derive_title(src: Path) -> str:
    """Titolo per i metadati Pandoc: dc:title / <title> / primo heading / filename."""
    import re as _re

    ext = src.suffix.lower()
    try:
        if ext in (".docx", ".odt") and zipfile.is_zipfile(src):
            with zipfile.ZipFile(src) as zf:
                for name in ("docProps/core.xml", "meta.xml"):
                    if name in zf.namelist():
                        m = _re.search(r"<dc:title[^>]*>([^<]+)</dc:title>", zf.read(name).decode("utf8", "ignore"))
                        if m and m.group(1).strip():
                            return m.group(1).strip()[:200]
        if ext in (".md", ".markdown", ".txt", ".html", ".htm"):
            head = src.read_text(encoding="utf-8", errors="ignore")[:65536]
            m = _re.search(r"Project Gutenberg eBook of ([^\n\r]+)", head)
            if m:
                return m.group(1).strip()[:200]
            if ext in (".html", ".htm"):
                m = _re.search(r"<title[^>]*>(.*?)</title>", head, _re.I | _re.S)
                if m and _re.sub(r"<[^>]+>", "", m.group(1)).strip():
                    return _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", "", m.group(1))).strip()[:200]
            m = _re.search(r"^#\s+(.+?)\s*$", head, _re.M)
            if m:
                title = _re.sub(r"<[^>]+>", "", m.group(1)).strip().strip("#").strip()
                if title:
                    return title[:200]
    except Exception:
        pass
    stem = src.stem.replace("-", " ").replace("_", " ").strip()
    return (stem[:1].upper() + stem[1:]) if stem else "Untitled"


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
        engine = (settings.pdf_engine or "auto").lower()
        if engine == "auto":
            from .ocr import detect_scanned_pdf

            scanned, _ev = detect_scanned_pdf(src, log=log)
            ocr_ready = bool(settings.ocr_endpoint or settings.ocr_model_path)
            if scanned and ocr_ready:
                engine = "ocr"
                log("[normalize] PDF scansionato rilevato: uso il motore OCR")
            elif scanned:
                engine = "calibre"
                log(
                    "[normalize] PDF scansionato rilevato ma OCR non configurato "
                    "(imposta ocr_model_path/ocr_endpoint): uso Calibre"
                )
            else:
                engine = "calibre"
        if engine == "docling":
            _docling_convert(src, out_epub, settings, workdir, log=log)
        elif engine == "ocr":
            from .ocr import ocr_pdf_to_epub

            ocr_pdf_to_epub(src, out_epub, settings, workdir, log=log)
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
    """Normalizza un documento qualsiasi in un EPUB intermedio.

    Parameters
    ----------
    src : str or Path
        File di input (pdf, epub, docx, md, html, txt, mobi, ...).
    out_epub : str or Path
        EPUB intermedio di destinazione (creato, sovrascritto).
    settings : Settings
        Configurazione (motore PDF, percorsi dei tool, lingua sorgente).
    workdir : Path
        Cartella di lavoro per file temporanei e media estratti.
    log : callable, default print
        Callback di logging.

    Returns
    -------
    Path
        `out_epub`, con fix-up applicati: span vuoti nella nav rimossi e,
        per i PDF, cover reale da pagina 1 al posto di quella generica.

    Raises
    ------
    NormalizeError
        Se il tool necessario manca o fallisce.
    """
    result = _normalize_to_epub_impl(src, out_epub, settings, workdir, log=log)
    fix_nav_empty_spans(Path(result), log=log)
    if Path(src).suffix.lower() != ".epub":
        # EPUB generati da noi: ripara struttura dei blocchi e link interni
        fix_blockquotes(Path(result), log=log)
        fix_broken_links(Path(result), log=log)
        fix_ncx(Path(result), log=log)
    if Path(src).suffix.lower() == ".pdf":
        cover = _pdf_cover_image(Path(src), Path(workdir))
        if cover is not None:
            apply_pdf_cover(Path(result), cover, log=log)
    return result


def is_epub(path: Path) -> bool:
    if path.suffix.lower() != ".epub":
        return False
    try:
        with zipfile.ZipFile(path) as zf:
            return "mimetype" in zf.namelist()
    except zipfile.BadZipFile:
        return False
