"""Lettura/scrittura EPUB con traduzione chirurgica dei soli nodi di testo.

Principio: apriamo lo ZIP, traduciamo il testo dentro i blocchi (p, h1.., li,
...) proteggendo il markup inline con delimitatori ⟦n⟧…⟦/n⟧, e riscriviamo
lo ZIP toccando ONLY i documenti XHTML tradotti e la lingua nell'OPF.
Tutti gli altri file (immagini, font, CSS, cover) restano byte-identici:
niente ricompressione, niente link/id toccati, grafica intatta.
"""

from __future__ import annotations

import copy
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urljoin

from lxml import etree

from .llm import has_instruction_leak

XHTML_NS = "http://www.w3.org/1999/xhtml"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

BLOCK_TAGS = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote",
    "figcaption", "caption", "dt", "dd", "td", "th", "summary",
}
INLINE_TAGS = {
    "a", "em", "i", "strong", "b", "span", "small", "sup", "sub", "code",
    "abbr", "dfn", "mark", "time", "s", "u", "samp", "kbd", "var", "cite",
    "q", "tt", "font", "bdi", "bdo", "data", "ruby", "rt", "rp",
}
VOID_TAGS = {"br", "img", "hr", "wbr", "input", "area", "col"}
SKIP_ANCESTORS = {"script", "style", "svg", "head", "pre", "code", "title"}
MEDIA_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".bmp", ".tif", ".tiff", ".avif"}

MARKER_RE = re.compile(r"⟦(\d+)⟧|⟦/(\d+)⟧")
SENT_END = re.compile(r"[.!?…][\"'”’)]?\s+$")


def localname(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def marker_ids(marked: str) -> dict[int, int]:
    """Conteggio aperture per id (le chiusure devono bilanciare)."""
    opens: dict[int, int] = {}
    for m in MARKER_RE.finditer(marked):
        if m.group(1):
            i = int(m.group(1))
            opens[i] = opens.get(i, 0) + 1
    return opens


def markers_ok(source_marked: str, translated: str) -> bool:
    if marker_ids(source_marked) != marker_ids(translated):
        return False
    # bilanciamento: profondita' mai negativa e chiusura finale a zero
    depth = 0
    seen_void_pairs = set()
    for m in MARKER_RE.finditer(translated):
        if m.group(1):
            depth += 1
        else:
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


# ---------------------------------------------------------------------------
# Linearizzazione di un blocco con markup inline protetto
# ---------------------------------------------------------------------------


@dataclass
class Templates:
    elements: dict[int, object] = field(default_factory=dict)  # id -> elemento clonato senza figli
    voids: set[int] = field(default_factory=set)
    # <span> presentazionali "trasparenti": sfondati nel testo durante la
    # traduzione (un marker su un frammento corto — es. <span>CAN</span> in
    # Brook — fa lasciare la parola non tradotta o innesca l'eco delle
    # istruzioni). Vengono reinseriti dopo, mappando le parole in proporzione.
    transparents: list[dict] = field(default_factory=list)  # {element, start, end} in indici-parola


def _clone_shell(elem):
    clone = copy.deepcopy(elem)
    clone.text = None
    clone.tail = None
    for child in list(clone):
        clone.remove(child)
    return clone


def _words(s: str) -> list:
    return re.findall(r"\S+", s or "")


def _is_transparent_span(elem) -> bool:
    """<span> puramente presentazionale (nessun id/tipo/lingua semantica)."""
    if localname(elem.tag) != "span":
        return False
    if elem.get("id"):
        return False
    for attr in (
        "{http://www.idpf.org/2007/ops}type",
        "{http://www.w3.org/XML/1998/namespace}lang",
        "lang",
        "dir",
        "role",
    ):
        if elem.get(attr):
            return False
    return True


def linearize(block) -> tuple[str, Templates]:
    """Linearizza un blocco sostituendo il markup inline con delimitatori.

    Parameters
    ----------
    block : lxml.etree._Element
        Elemento blocco (foglia) del documento XHTML.

    Returns
    -------
    text : str
        Testo del blocco con `⟦n⟧…⟦/n⟧` al posto degli elementi inline
        semantici; gli span presentazionali restano sfondati nel testo.
    tpl : Templates
        Cloni degli elementi protetti (per id), i void, e gli span
        trasparenti con i loro intervalli di parole sorgente.
    """
    tpl = Templates()
    parts: list[str] = []
    counter = [0]
    word_count = [0]

    def next_id() -> int:
        counter[0] += 1
        return counter[0]

    def emit(text: str) -> None:
        if text:
            parts.append(text)
            word_count[0] += len(_words(text))

    def walk(node) -> None:
        emit(node.text or "")
        for child in node:
            tag = localname(child.tag)
            if not isinstance(child.tag, str):  # commenti / PI: trattali come vuoti opachi
                i = next_id()
                tpl.elements[i] = _clone_shell(child)
                tpl.voids.add(i)
                parts.append(f"⟦{i}⟧⟦/{i}⟧")
            elif tag in VOID_TAGS:
                i = next_id()
                tpl.elements[i] = _clone_shell(child)
                tpl.voids.add(i)
                parts.append(f"⟦{i}⟧⟦/{i}⟧")
            elif _is_transparent_span(child):
                # niente marker: il testo resta contiguo nella frase e viene
                # tradotto col suo contesto grammaticale. Lo span viene
                # reinserito in build_from_marked per mappa proporzionale.
                start = word_count[0]
                walk(child)
                end = word_count[0]
                if end > start:
                    tpl.transparents.append(
                        {"element": _clone_shell(child), "start": start, "end": end}
                    )
            elif tag in INLINE_TAGS:
                i = next_id()
                tpl.elements[i] = _clone_shell(child)
                parts.append(f"⟦{i}⟧")
                walk(child)
                parts.append(f"⟦/{i}⟧")
            else:
                # Elemento non atteso (es. nested block raro): lo attraversiamo
                # senza marker; la ricostruzione lo ripiega nel padre. Per i
                # blocchi foglia scelti questo ramo non dovrebbe accadere.
                walk(child)
            emit(child.tail or "")

    walk(block)
    return "".join(parts), tpl


def _wrap_words(holder, shell, ta: int, tb: int) -> bool:
    """Avvolge le parole [ta, tb) di holder in un clone di shell.

    Riesce solo se l'intervallo cade interamente in un singolo nodo di testo
    (altrimenti lo span attraversa elementi semantici: lo lasciamo sfondato,
    perdendo solo la classe stilistica, mai il testo)."""
    nodes = []  # (kind, owner, parent, text)
    for elem in holder.iter():
        if elem.text:
            nodes.append(("text", elem, elem, elem.text))
        for child in elem:
            if child.tail:
                nodes.append(("tail", child, elem, child.tail))
    cumulative = 0
    for kind, owner, parent, text in nodes:
        words = list(re.finditer(r"\S+", text))
        start, end = cumulative, cumulative + len(words)
        cumulative = end
        if start <= ta and tb <= end and words:
            local_start = words[ta - start].start()
            local_end = words[tb - start - 1].end()
            before, mid, after = text[:local_start], text[local_start:local_end], text[local_end:]
            clone = _clone_shell(shell)
            clone.text = mid
            clone.tail = after or None
            if kind == "text":
                owner.text = before or None
                owner.insert(0, clone)
            else:
                owner.tail = before or None
                parent.insert(list(parent).index(owner) + 1, clone)
            return True
    return False


def _apply_transparents(holder, tpl: Templates, src_words: int, dst_words: int) -> None:
    # dal piu' corto al piu' lungo: gli interni si inseriscono prima
    for t in sorted(tpl.transparents, key=lambda x: x["end"] - x["start"]):
        ta = round(t["start"] * dst_words / src_words)
        tb = max(ta + 1, round(t["end"] * dst_words / src_words))
        tb = min(tb, dst_words)
        if ta < tb:
            _wrap_words(holder, t["element"], ta, tb)


def build_from_marked(block, marked: str, tpl: Templates) -> None:
    """Ricostruisce i figli di `block` dal testo marcato tradotto.

    I delimitatori vengono riconvertiti negli elementi originali clonati
    (attributi inclusi); gli span trasparenti vengono reinseriti per mappa
    proporzionale sulle parole. Modifica `block` in place.

    Parameters
    ----------
    block : lxml.etree._Element
        Blocco originale (ancora intatto).
    marked : str
        Testo tradotto con delimitatori `⟦n⟧…⟦/n⟧` bilanciati.
    tpl : Templates
        Risultato di :func:`linearize` sullo stesso blocco.

    Raises
    ------
    ValueError
        Se i delimitatori sono sconosciuti, fuori posto o non bilanciati.
    """
    holder = _clone_shell(block)
    stack: list = [holder]
    stack_ids: list[int] = [0]
    pending_void_close: int | None = None

    def add_text(s: str) -> None:
        if not s:
            return
        cur = stack[-1]
        if len(cur) == 0:
            cur.text = (cur.text or "") + s
        else:
            last = cur[-1]
            last.tail = (last.tail or "") + s

    pos = 0
    for m in MARKER_RE.finditer(marked):
        add_text(marked[pos:m.start()])
        pos = m.end()
        if m.group(1):
            i = int(m.group(1))
            if i not in tpl.elements:
                raise ValueError(f"marker sconosciuto {i}")
            el = _clone_shell(tpl.elements[i])
            stack[-1].append(el)
            if i in tpl.voids:
                pending_void_close = i
            else:
                stack.append(el)
                stack_ids.append(i)
        else:
            i = int(m.group(2))
            if pending_void_close is not None and i == pending_void_close:
                pending_void_close = None
                continue
            if len(stack) <= 1 or stack_ids[-1] != i:
                raise ValueError(f"chiusura fuori posto ⟦/{i}⟧")
            stack.pop()
            stack_ids.pop()
    add_text(marked[pos:])
    if len(stack) != 1:
        raise ValueError("markup non bilanciato dopo la traduzione")
    if pending_void_close is not None:
        raise ValueError("marker vuoto non chiuso")
    # reinserisce gli <span> presentazionali sfondati in linearize
    if tpl.transparents:
        src_words = len(_words("".join(block.itertext())))
        dst_words = len(_words("".join(holder.itertext())))
        if src_words and dst_words:
            _apply_transparents(holder, tpl, src_words, dst_words)
    # sostituisce i figli preservando attributi del blocco originale
    block.text = holder.text
    for child in list(block):
        block.remove(child)
    for child in list(holder):
        block.append(child)


def split_long_marked(marked: str, limit: int = 3000) -> list[str]:
    """Splitta un blocco lungo a fine frase, solo a profondita' marker 0."""
    if len(marked) <= limit:
        return [marked]
    pieces: list[str] = []
    depth = 0
    start = 0
    i = 0
    safe_points: list[int] = []
    while i < len(marked):
        m = MARKER_RE.match(marked, i)
        if m:
            depth += 1 if m.group(1) else -1
            i = m.end()
            continue
        if depth == 0 and marked[i] in ".!?…" and (i + 1 >= len(marked) or marked[i + 1] in " \t"):
            if i + 1 > start:
                safe_points.append(i + 1)
        i += 1
    for sp in safe_points:
        if sp - start >= limit:
            pieces.append(marked[start:sp])
            start = sp
    if start < len(marked):
        pieces.append(marked[start:])
    # pezzi ancora troppo lunghi (nessun punto sicuro): non splitterli,
    # il modello ha contesto 4096/slot e max_output_tokens li copre.
    return [p for p in pieces if p.strip()] or [marked]


def fallback_segments(marked: str, tpl: Templates, translate_segment) -> str:
    """Traduce solo i segmenti di testo, tenendo i marker fissi al loro posto."""
    out: list[str] = []
    pos = 0
    for m in MARKER_RE.finditer(marked):
        seg = marked[pos:m.start()]
        out.append(translate_segment(seg) if seg.strip() else seg)
        out.append(m.group(0))
        pos = m.end()
    seg = marked[pos:]
    out.append(translate_segment(seg) if seg.strip() else seg)
    return "".join(out)


# ---------------------------------------------------------------------------
# EPUB: apertura, spine, selezione blocchi
# ---------------------------------------------------------------------------


@dataclass
class BlockJob:
    doc_path: str
    block: object
    marked: str
    templates: Templates
    source_text: str


@dataclass
class TranslateStats:
    blocks_total: int = 0
    blocks_translated: int = 0
    blocks_fallback: int = 0
    blocks_unchanged: int = 0
    blocks_failed: int = 0
    failures: list[str] = field(default_factory=list)


def _parse_xml(data: bytes):
    parser = etree.XMLParser(recover=False, remove_blank_text=False, resolve_entities=False)
    return etree.fromstring(data, parser)


def _serialize(tree_or_elem, doctype: str | None) -> bytes:
    buf = etree.tostring(
        tree_or_elem,
        encoding="UTF-8",
        xml_declaration=True,
        doctype=doctype or None,
        standalone=False,
    )
    return buf


class EpubBook:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        with zipfile.ZipFile(self.path) as zf:
            self.entries = [(info, zf.read(info.filename)) for info in zf.infolist()]
        self.by_name = {info.filename: data for info, data in self.entries}
        self.container = _parse_xml(self.by_name["META-INF/container.xml"])
        rootfile = self.container.find(
            f".//{{{CONTAINER_NS}}}rootfile"
        )
        if rootfile is None:  # fallback senza namespace dichiarato
            rootfile = self.container.find(".//rootfile")
        self.opf_path = rootfile.get("full-path")
        self.opf_dir = str(Path(self.opf_path).parent) if "/" in self.opf_path else ""
        self.opf_tree_root = _parse_xml(self.by_name[self.opf_path])
        self.manifest: dict[str, dict] = {}
        for item in self.opf_tree_root.iter(f"{{{OPF_NS}}}item"):
            self.manifest[item.get("id")] = {
                "href": item.get("href", ""),
                "media_type": item.get("media-type", ""),
                "properties": item.get("properties", ""),
            }
        self.spine: list[tuple[str, bool]] = []  # (manifest_id, linear)
        spine = self.opf_tree_root.find(f"{{{OPF_NS}}}spine")
        if spine is not None:
            for ref in spine.iter(f"{{{OPF_NS}}}itemref"):
                self.spine.append((ref.get("idref"), ref.get("linear", "yes") != "no"))

    def resolve(self, href: str) -> str:
        base = (self.opf_dir + "/") if self.opf_dir else ""
        joined = urljoin(base, href)
        return unquote(joined)

    def spine_docs(self) -> list[str]:
        docs = []
        for idref, _linear in self.spine:
            item = self.manifest.get(idref)
            if item and item["media_type"].endswith(("xhtml", "xml")):
                docs.append(self.resolve(item["href"]))
        # includi anche il documento di navigazione se non e' in spine
        for item in self.manifest.values():
            if "nav" in item.get("properties", ""):
                p = self.resolve(item["href"])
                if p not in docs:
                    docs.append(p)
        return [d for d in docs if d in self.by_name]

    def set_language(self, code: str) -> None:
        meta = self.opf_tree_root.find(f"{{{OPF_NS}}}metadata")
        if meta is None:
            return
        lang = meta.find(f"{{{DC_NS}}}language")
        if lang is None:
            lang = etree.SubElement(meta, f"{{{DC_NS}}}language")
        lang.text = code
        # anche xml:lang del <package>: Pandoc lo imposta dalla locale di
        # sistema (misurato: xml:lang="C" da LANG=C.UTF-8 -> OPF-092).
        xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
        if self.opf_tree_root.get(xml_lang) is not None:
            self.opf_tree_root.set(xml_lang, code)
        # EPUB 2 non ammette l'attributo `prefix` (introdotto in 3.0): epubcheck
        # RSC-005 su molti EPUB2 da Gutenberg/IA. Rimuovilo solo per version="2.*".
        version = self.opf_tree_root.get("version") or ""
        if version.startswith("2") and self.opf_tree_root.get("prefix") is not None:
            del self.opf_tree_root.attrib["prefix"]

    def serialize_opf(self) -> bytes:
        return _serialize(self.opf_tree_root, None)


def _parent_map(root) -> dict:
    return {child: parent for parent in root.iter() for child in parent}


def select_blocks(root) -> list:
    parents = _parent_map(root)
    blocks = []
    for elem in root.iter():
        tag = localname(elem.tag)
        if tag not in BLOCK_TAGS:
            continue
        # scarta se ha antenati vietati o un antenato blocco (non foglia)
        skip = False
        node = elem
        while node in parents:
            node = parents[node]
            ntag = localname(node.tag)
            if ntag in SKIP_ANCESTORS or ntag in BLOCK_TAGS:
                skip = True
                break
        if skip:
            continue
        if any(localname(d.tag) in BLOCK_TAGS for d in elem.iter() if d is not elem):
            continue
        text = "".join(elem.itertext())
        if not text.strip():
            continue
        blocks.append(elem)
    return blocks


_KEEP_CAPS = {
    "USA", "UK", "BBC", "NASA", "FBI", "CIA", "NATO", "HTML", "PDF",
    "ISBN", "AM", "PM", "TV", "GPS", "USB", "OK",
}
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def normalize_caps_for_mt(text: str) -> str:
    """Minuscolizza le parole TUTTE MAIUSCOLE (>=3 lettere) prima della traduzione.

    Parameters
    ----------
    text : str
        Testo sorgente (eventualmente marcato; i delimitatori sono intatti
        perche' non contengono lettere).

    Returns
    -------
    str
        Testo con le parole in maiuscolo tipografico minuscolizzate; il
        numero di parole non cambia, quindi mappa e validazioni restano
        valide. Acronimi in `_KEEP_CAPS` invariati.

    Nel Brook stampato l'enfasi tipografica e' in maiuscolo ("I CAN take…"):
    Hy-MT3 con "CAN" maiuscolo ha output instabile ("POTONO", "POTOREI",
    "POTOSO" al posto di "posso/pre­ndere"), con "can" e' stabile.
    Gli acronimi veri si rigenerano dal contesto (misurato: "bbc/usa" ->
    "BBC/USA"), e i piu' comuni sono comunque in _KEEP_CAPS. Il conteggio
    parole non cambia, quindi validazioni e ricostruzione restano valide.
    """
    def repl(m: re.Match) -> str:
        tok = m.group(0)
        if len(tok) >= 3 and tok.isupper() and tok not in _KEEP_CAPS:
            return tok.lower()
        return tok

    return _WORD_RE.sub(repl, text)


def _plain_text(marked: str) -> str:
    return MARKER_RE.sub("", marked)


def _sane_ratio(source: str, translated: str) -> bool:
    if not translated.strip():
        return False
    if len(source) < 40:
        return True  # blocchi corti: variabilita' alta, niente rigetto
    ratio = len(translated) / max(1, len(source))
    return 0.35 <= ratio <= 2.0


def translate_epub(
    in_path: str | Path,
    out_path: str | Path,
    translator,
    *,
    target_code: str = "it",
    max_chapters: int = 0,
    max_blocks: int = 0,
    workers: int = 1,
    log=print,
) -> TranslateStats:
    """Traduce i blocchi testuali di un EPUB in place, riscrivendo lo ZIP.

    Solo i documenti XHTML con blocchi tradotti e `dc:language`/`xml:lang`
    nell'OPF vengono modificati; ogni altro file (immagini, font, CSS)
    resta byte-identico a `in_path`.

    Parameters
    ----------
    in_path : str or Path
        EPUB intermedio (lingua sorgente).
    out_path : str or Path
        EPUB tradotto di destinazione.
    translator : object
        Deve esporre ``translate(text, delimiters=False, attempt=0) -> str``
        (vedi `llm.Translator`); puo' sollevare eccezioni: i blocchi falliti
        vengono contati e lasciati in lingua originale.
    target_code : str, default "en"
        Codice lingua di destinazione scritto nell'OPF.
    max_chapters : int, default 0
        Se >0, traduce solo i primi N documenti della spine (test rapidi).
    max_blocks : int, default 0
        Se >0, traduce solo i primi N blocchi in ordine di spine.
    workers : int, default 1
        Thread paralleli per le richieste al modello (<= slot del server).
    log : callable, default print
        Callback di logging con una stringa come argomento.

    Returns
    -------
    TranslateStats
        Conteggi per blocco: totali, tradotti, fallback, invariati, falliti.
    """
    book = EpubBook(in_path)
    stats = TranslateStats()
    docs = book.spine_docs()
    if max_chapters:
        docs = docs[:max_chapters]

    trees: dict[str, object] = {}
    jobs: list[BlockJob] = []
    for doc_path in docs:
        data = book.by_name[doc_path]
        root = _parse_xml(data)
        trees[doc_path] = root
        for block in select_blocks(root):
            marked, tpl = linearize(block)
            if not _plain_text(marked).strip():
                continue
            jobs.append(BlockJob(doc_path, block, marked, tpl, _plain_text(marked)))
    if max_blocks:
        jobs = jobs[:max_blocks]
    stats.blocks_total = len(jobs)
    log(f"[translate] {len(jobs)} blocchi in {len(docs)} documenti (target={target_code})")

    def do_translate(marked: str, tpl: Templates) -> tuple[str, bool]:
        """Ritorna (testo marcato tradotto, fallback_usato)."""
        has_markers = "⟦" in marked
        attempts = 3
        pieces = split_long_marked(marked)
        if len(pieces) > 1:
            out_pieces = []
            for piece in pieces:
                translated_piece, fb = do_translate(piece, tpl)
                out_pieces.append(translated_piece)
                if fb:
                    return "".join(out_pieces), True
            return "".join(out_pieces), False

        mt_text = normalize_caps_for_mt(marked)
        last_err = None
        for attempt in range(attempts):
            try:
                out = translator.translate(mt_text, delimiters=has_markers, attempt=attempt)
            except Exception as exc:  # rete/server: riprova poi fallback
                last_err = exc
                continue
            if not out.strip():
                continue
            if has_markers and not markers_ok(mt_text, out):
                continue
            if not _sane_ratio(_plain_text(mt_text), _plain_text(out)):
                continue
            if has_instruction_leak(_plain_text(out)):
                continue
            return out, False
        # fallback: segmenti di testo con marker fissi
        def seg_translate(seg: str) -> str:
            backoff = 0
            for a in range(2):
                try:
                    return translator.translate(
                        normalize_caps_for_mt(seg), delimiters=False, attempt=10 + a
                    )
                except Exception as exc2:
                    backoff = exc2
            raise RuntimeError(f"fallback fallito: {backoff}")

        return fallback_segments(marked, tpl, seg_translate), True

    results: dict[int, tuple[str, bool]] = {}

    def work(idx_job):
        idx, job = idx_job
        plain = job.source_text.strip()
        # blocchi quasi solo simboli/numeri: il modello non serve
        alpha = sum(c.isalpha() for c in plain)
        if alpha < 3:
            return idx, job.marked, False, None
        try:
            translated, used_fallback = do_translate(job.marked, job.templates)
            return idx, translated, used_fallback, None
        except Exception as exc:
            return idx, job.marked, False, exc

    if workers and workers > 1 and len(jobs) > 1:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for idx, translated, used_fallback, exc in pool.map(work, enumerate(jobs)):
                job = jobs[idx]
                plain = job.source_text.strip()
                if exc is not None:
                    stats.blocks_failed += 1
                    stats.failures.append(f"{job.doc_path}#{idx}: {exc}")
                elif used_fallback:
                    stats.blocks_fallback += 1
                if _plain_text(translated).strip() == plain:
                    stats.blocks_unchanged += 1
                elif exc is None:
                    stats.blocks_translated += 1
                results[idx] = (translated, used_fallback)
    else:
        for idx, translated, used_fallback, exc in map(work, enumerate(jobs)):
            job = jobs[idx]
            plain = job.source_text.strip()
            if exc is not None:
                stats.blocks_failed += 1
                stats.failures.append(f"{job.doc_path}#{idx}: {exc}")
            elif used_fallback:
                stats.blocks_fallback += 1
            if _plain_text(translated).strip() == plain:
                stats.blocks_unchanged += 1
            elif exc is None:
                stats.blocks_translated += 1
            results[idx] = (translated, used_fallback)

    for idx, job in enumerate(jobs):
        translated, _fb = results[idx]
        if _plain_text(translated) == job.source_text:
            continue
        build_from_marked(job.block, translated, job.templates)

    # lingua nei documenti + OPF
    for root in trees.values():
        if root.get("lang") is None and root.get(f"{{http://www.w3.org/XML/1998/namespace}}lang") is None:
            root.set("lang", target_code)
    book.set_language(target_code)

    modified: dict[str, bytes] = {}
    for doc_path, root in trees.items():
        doctype = None
        try:
            # l'istruzione DOCTYPE originale: la ricaviamo dai bytes sorgente
            head = book.by_name[doc_path][:2000].decode("utf-8", errors="ignore")
            m = re.search(r"<!DOCTYPE[^>]*>", head, re.I | re.S)
            doctype = m.group(0) if m else None
        except Exception:
            doctype = None
        modified[doc_path] = _serialize(root, doctype)
    modified[book.opf_path] = book.serialize_opf()

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w") as zout:
        for info, data in book.entries:
            name = info.filename
            payload = modified.get(name, data)
            if name == "mimetype":
                zi = zipfile.ZipInfo(name)
                zi.compress_type = zipfile.ZIP_STORED
                zout.writestr(zi, payload)
            else:
                zi = zipfile.ZipInfo(name)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = info.external_attr
                zout.writestr(zi, payload)
    log(f"[translate] scritto {out_path} (tradotti={stats.blocks_translated}, "
        f"fallback={stats.blocks_fallback}, invariati={stats.blocks_unchanged}, "
        f"falliti={stats.blocks_failed})")
    return stats
