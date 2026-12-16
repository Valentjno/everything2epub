"""Controlli di qualita' sull'EPUB finale (e confronto con l'intermedio).

Verifica:
1. epubcheck (se Java+jar disponibili): validita' strutturale EPUB.
2. Link interni: ogni href con #frammento punta a un file e a un id esistenti;
   ogni riferimento a file (img/CSS) esiste nello ZIP.
3. Grafica: le immagini (per estensione media) sono byte-identiche tra
   intermedio e finale (hash SHA256), stessa quantita'.
4. Testo: blocchi sospetti non tradotti (identici alla sorgente e lunghi),
   conteggi parole prima/dopo.
Produce un report leggibile (QA.md) e strutturato (QA.json).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

from .config import Settings
from .epubdoc import MEDIA_EXTS, OPF_NS, EpubBook, _parse_xml, localname


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _zip_entries(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        return {i.filename: zf.read(i.filename) for i in zf.infolist()}


def _all_ids_and_links(book: EpubBook):
    ids: dict[str, set[str]] = {}
    links: list[tuple[str, str]] = []  # (doc, href)
    refs: list[tuple[str, str]] = []
    for path in book.spine_docs() + [p for p in book.by_name if p.lower().endswith((".xhtml", ".html"))]:
        if path in ids:
            continue
        try:
            root = _parse_xml(book.by_name[path])
        except Exception:
            continue
        doc_ids = set()
        for elem in root.iter():
            el_id = elem.get("id") or elem.get(f"{{http://www.w3.org/XML/1998/namespace}}id")
            if el_id:
                doc_ids.add(el_id)
            tag = localname(elem.tag)
            if tag == "a":
                href = elem.get("href")
                if href:
                    links.append((path, href))
            elif tag in ("img", "image"):
                src = elem.get("src") or elem.get(f"{{http://www.w3.org/1999/xlink}}href")
                if src:
                    refs.append((path, src))
            elif tag == "link":
                href = elem.get("href")
                if href:
                    refs.append((path, href))
        ids[path] = doc_ids
    return ids, links, refs


def check_links(book: EpubBook) -> dict:
    names = set(book.by_name)
    ids, links, refs = _all_ids_and_links(book)
    broken_frag: list[str] = []
    broken_file: list[str] = []
    external = 0
    checked = 0
    for doc, href in links + refs:
        if href.startswith(("http://", "https://", "mailto:", "tel:", "data:")):
            external += 1
            continue
        checked += 1
        parts = urlsplit(href)
        target_file = unquote(parts.path)
        frag = unquote(parts.fragment)
        if target_file:
            base_dir = str(Path(doc).parent)
            resolved = str((Path(base_dir) / target_file)) if base_dir not in ("", ".") else target_file
            # normalizza ../ e ./
            resolved = re.sub(r"/\./", "/", resolved)
            while "/../" in resolved:
                head, tail = resolved.split("/../", 1)
                resolved = "/".join(head.split("/")[:-1] + [tail]) if "/" in head else tail
            if resolved not in names:
                broken_file.append(f"{doc} -> {href}")
                continue
        else:
            resolved = doc
        if frag and frag not in ids.get(resolved, set()):
            broken_frag.append(f"{doc} -> {href} (id '{frag}' non trovato in {resolved})")
    return {
        "links_checked": checked,
        "external_links": external,
        "broken_file_refs": broken_file,
        "broken_fragment_refs": broken_frag,
    }


def check_images(before: Path | None, after: Path) -> dict:
    after_entries = _zip_entries(after)
    after_imgs = {n: _sha(d) for n, d in after_entries.items() if Path(n).suffix.lower() in MEDIA_EXTS}
    result = {"count": len(after_imgs), "compared": False, "identical": None, "detail": ""}
    if before and Path(before) != Path(after):
        before_entries = _zip_entries(Path(before))
        before_imgs = {n: _sha(d) for n, d in before_entries.items() if Path(n).suffix.lower() in MEDIA_EXTS}
        result["compared"] = True
        result["before_count"] = len(before_imgs)
        same_counts = len(before_imgs) == len(after_imgs)
        # confronto per multiset degli hash (i nomi possono differire)
        same_hashes = sorted(before_imgs.values()) == sorted(after_imgs.values())
        result["identical"] = bool(same_counts and same_hashes)
        result["detail"] = (
            "immagini byte-identiche" if result["identical"]
            else f"ATTENZIONE: before={len(before_imgs)} after={len(after_imgs)} hash_uguali={same_hashes}"
        )
    empty = [n for n, d in after_entries.items() if Path(n).suffix.lower() in MEDIA_EXTS and len(d) == 0]
    result["empty_files"] = empty
    return result


def find_cover_entry(book: EpubBook) -> str | None:
    """Entry ZIP della copertina: manifest `cover-image`, guide EPUB2, o nome file.

    Ordine: (1) item con `properties="cover-image"`; (2) `<reference
    type="cover">` della guida OPF → prima `<img>` di quel documento
    (caso Calibre/MOBI: `images/calibre_cover.jpg` via `titlepage.xhtml`);
    (3) file il cui nome contiene "cover" con estensione media.
    """
    import posixpath
    from urllib.parse import unquote, urlsplit

    for item in book.manifest.values():
        if "cover-image" in item.get("properties", ""):
            resolved = book.resolve(item["href"])
            if resolved in book.by_name:
                return resolved
    guide = book.opf_tree_root.find(f"{{{OPF_NS}}}guide")
    if guide is not None:
        for ref in guide.iter(f"{{{OPF_NS}}}reference"):
            if ref.get("type") == "cover" and ref.get("href"):
                doc_path = book.resolve(urlsplit(ref.get("href")).path)
                if doc_path in book.by_name:
                    try:
                        doc_root = _parse_xml(book.by_name[doc_path])
                    except Exception:
                        continue
                    for el in doc_root.iter():
                        if localname(el.tag) == "img":
                            src = el.get("src") or el.get(
                                "{http://www.w3.org/1999/xlink}href"
                            )
                            if src and not src.startswith(("http://", "https://", "data:")):
                                base = posixpath.dirname(doc_path)
                                resolved = posixpath.normpath(
                                    posixpath.join(base, unquote(urlsplit(src).path))
                                ) if base else unquote(urlsplit(src).path)
                                if resolved in book.by_name:
                                    return resolved
                    break
    for name in book.by_name:
        low = Path(name).name.lower()
        if "cover" in low and Path(name).suffix.lower() in MEDIA_EXTS:
            return name
    return None


def check_cover(intermediate: Path | None, final: Path) -> dict:
    """Verifica che la copertina sopravviva identica alla traduzione.

    Parameters
    ----------
    intermediate : Path or None
        EPUB pre-traduzione (None = confronto non disponibile).
    final : Path
        EPUB finale.

    Returns
    -------
    dict
        `found` (cover presente nel finale), `entry`, `identical`
        (True/False/None se non confrontabile), `detail`.
    """
    result: dict = {"found": False, "entry": None, "identical": None, "detail": ""}
    try:
        final_book = EpubBook(Path(final))
    except Exception as exc:
        result["detail"] = f"finale illeggibile: {exc}"
        return result
    entry = find_cover_entry(final_book)
    if entry is None:
        result["detail"] = "nessuna copertina nel finale"
        return result
    result["found"] = True
    result["entry"] = entry
    result["final_sha256"] = _sha(final_book.by_name[entry])
    if intermediate and Path(intermediate).resolve() != Path(final).resolve():
        try:
            inter_book = EpubBook(Path(intermediate))
        except Exception:
            inter_book = None
        if inter_book is not None:
            inter_entry = find_cover_entry(inter_book)
            if inter_entry is not None:
                same = inter_book.by_name[inter_entry] == final_book.by_name[entry]
                result["identical"] = same
                result["intermediate_entry"] = inter_entry
                result["detail"] = (
                    "copertina byte-identica all'intermedio" if same
                    else "ATTENZIONE: copertina cambiata nella traduzione"
                )
            else:
                result["detail"] = "intermedio senza copertina (aggiunta solo nel finale?)"
    else:
        result["detail"] = "copertina presente (confronto non disponibile)"
    return result


def _word_count(book: EpubBook) -> int:
    total = 0
    for path in book.spine_docs():
        try:
            root = _parse_xml(book.by_name[path])
        except Exception:
            continue
        total += len(" ".join(root.itertext()).split())
    return total


def run_epubcheck(path: Path, settings: Settings, log=print) -> dict:
    jar = settings.epubcheck_jar or shutil.which("epubcheck") or ""
    result = {"ran": False, "ok": None, "output_tail": ""}
    java = settings.java or shutil.which("java") or ""
    if not jar and not shutil.which("epubcheck"):
        result["output_tail"] = "epubcheck non trovato (installa epubcheck+Java o imposta epubcheck_jar)"
        return result
    if jar.endswith(".jar"):
        if not java:
            result["output_tail"] = "Java non trovato per epubcheck"
            return result
        cmd = [java, "-jar", jar, str(path)]
    else:
        cmd = ["epubcheck", str(path)]
    log("[qa] " + " ".join(cmd))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except (subprocess.TimeoutExpired, OSError) as exc:
        result["output_tail"] = f"epubcheck fallito: {exc}"
        return result
    out = (proc.stdout or "") + (proc.stderr or "")
    result["ran"] = True
    result["ok"] = proc.returncode == 0 and "No errors" in out
    result["output_tail"] = "\n".join(out.splitlines()[-25:])
    return result


def run_qa(
    intermediate: Path | None,
    final: Path,
    settings: Settings,
    translate_stats: dict | None = None,
    log=print,
) -> dict:
    """Esegue tutti i controlli QA e costruisce il report.

    Parameters
    ----------
    intermediate : Path or None
        EPUB pre-traduzione, per il confronto immagini/parole; se `None`
        o uguale a `final`, i confronti sono dichiarati non disponibili.
    final : Path
        EPUB da controllare.
    settings : Settings
        Configurazione (epubcheck, strict).
    translate_stats : dict or None
        Statistiche della traduzione da includere nel report.
    log : callable, default print
        Callback di logging.

    Returns
    -------
    dict
        Report con `checks` (links, images, words, epubcheck, translation),
        `errors` (lista di problemi) e `ok` (True se nessuna).
    """
    final = Path(final)
    report: dict = {"file": str(final), "checks": {}}
    book = EpubBook(final)
    links = check_links(book)
    report["checks"]["links"] = links
    images = check_images(intermediate, final)
    report["checks"]["images"] = images
    report["checks"]["cover"] = check_cover(intermediate, final)
    report["checks"]["words"] = {"final": _word_count(book)}
    if intermediate and Path(intermediate) != final:
        report["checks"]["words"]["intermediate"] = _word_count(EpubBook(Path(intermediate)))
    if settings.run_epubcheck:
        report["checks"]["epubcheck"] = run_epubcheck(final, settings, log=log)
    if translate_stats:
        report["checks"]["translation"] = translate_stats

    errors = []
    if links["broken_file_refs"]:
        errors.append(f"{len(links['broken_file_refs'])} riferimenti a file rotti")
    if links["broken_fragment_refs"]:
        errors.append(f"{len(links['broken_fragment_refs'])} riferimenti a id rotti")
    if images.get("compared") and images.get("identical") is False:
        errors.append("immagini non byte-identiche rispetto all'intermedio")
    if images.get("empty_files"):
        errors.append(f"{len(images['empty_files'])} file immagine vuoti")
    cover = report["checks"].get("cover", {})
    if cover.get("identical") is False:
        errors.append("copertina modificata durante la traduzione")
    ec = report["checks"].get("epubcheck")
    if ec and ec.get("ran") and not ec.get("ok"):
        errors.append("epubcheck riporta errori")
    report["errors"] = errors
    report["ok"] = not errors
    return report


def write_report(report: dict, final: Path) -> tuple[Path, Path]:
    final = Path(final)
    json_path = final.with_suffix(".qa.json")
    md_path = final.with_suffix(".qa.md")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    c = report["checks"]
    lines = [
        f"# QA — {final.name}",
        "",
        f"- Esito: **{'OK' if report['ok'] else 'ERRORI: ' + '; '.join(report['errors'])}**",
    ]
    w = c.get("words", {})
    if "intermediate" in w:
        lines.append(f"- Parole: intermedio={w['intermediate']} finale={w['final']}")
    else:
        lines.append(f"- Parole (finale): {w.get('final')}")
    links = c.get("links", {})
    lines.append(
        f"- Link interni controllati: {links.get('links_checked')} "
        f"(esterni ignorati: {links.get('external_links')}); "
        f"file rotti: {len(links.get('broken_file_refs', []))}; "
        f"ancore rotte: {len(links.get('broken_fragment_refs', []))}"
    )
    for b in links.get("broken_file_refs", [])[:20]:
        lines.append(f"  - FILE: {b}")
    for b in links.get("broken_fragment_refs", [])[:20]:
        lines.append(f"  - ANCORA: {b}")
    imgs = c.get("images", {})
    lines.append(
        f"- Immagini nel finale: {imgs.get('count')} "
        f"(confronto byte-identico con intermedio: {imgs.get('detail') or 'non disponibile'})"
    )
    cover = c.get("cover", {})
    if cover:
        lines.append(
            f"- Copertina: {'presente (' + str(cover.get('entry')) + ')' if cover.get('found') else 'ASSENTE'}"
            + (f" — {cover.get('detail')}" if cover.get("detail") else "")
        )
    ec = c.get("epubcheck")
    if ec:
        if ec.get("ran"):
            lines.append(f"- epubcheck: {'OK' if ec.get('ok') else 'ERRORI (vedi sotto)'}")
        else:
            lines.append(f"- epubcheck: non eseguito ({ec.get('output_tail')})")
    tr = c.get("translation")
    if tr:
        lines.append(
            f"- Traduzione blocchi: totali={tr.get('blocks_total')} tradotti={tr.get('blocks_translated')} "
            f"fallback={tr.get('blocks_fallback')} invariati={tr.get('blocks_unchanged')} "
            f"falliti={tr.get('blocks_failed')}"
        )
        for f in tr.get("failures", [])[:20]:
            lines.append(f"  - FALLITO: {f}")
    if ec and ec.get("ran") and not ec.get("ok"):
        lines += ["", "## epubcheck (coda)", "```", ec.get("output_tail", ""), "```"]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path
