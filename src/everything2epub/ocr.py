"""Motore PDF OCR: pagine scansionate -> Markdown strutturato -> EPUB.

Design (ispirato concettualmente agli stage di pdf2epub-ai — layout,
reading-order, running-header removal, figure handling — ma implementato
da zero e senza copiarne codice, la cui licenza PolyForm Noncommercial
non lo permetterebbe):

1. render di ogni pagina a immagini (pdftoppm, poppler-utils)
2. lettura di pagina con PaddleOCR-VL servito da llama-server (--mmproj),
   prompt ufficiale "OCR:", temperatura 0 -> Markdown della pagina
   (titoli, paragrafi, liste, tabelle, didascalie)
3. pulizia: rimozione intestazioni correnti ripetute e numeri di pagina
4. assemblaggio in un unico Markdown -> Pandoc -> EPUB intermedio,
   da cui la pipeline prosegue invariata (traduzione + QA)

Le pagine quasi senza testo (illustrazioni a piena pagina) vengono
conservate come immagini nell'EPUB.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import Settings
from .llm import ServerHandle, _free_port, _health_ok, find_llama_server

_PAGE_NUM_RE = re.compile(r"^[-–—\s]*\d{1,4}[-–—\s]*$")
_FIGURE_IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img[^>]*>|image[_ ]?placeholder", re.I)


class OcrError(RuntimeError):
    pass


def ensure_ocr_server(settings: Settings, log=print) -> ServerHandle:
    """Endpoint OCR esistente, oppure llama-server con --mmproj dal GGUF."""
    if settings.ocr_endpoint:
        ep = settings.ocr_endpoint.rstrip("/")
        if not ep.endswith("/v1"):
            ep += "/v1"
        if _health_ok(ep.removesuffix("/v1")):
            log(f"[ocr] endpoint esistente: {ep}")
            return ServerHandle(None, ep)
        raise OcrError(f"endpoint OCR {ep} non raggiungibile")
    model = Path(settings.ocr_model_path).expanduser() if settings.ocr_model_path else None
    mmproj = Path(settings.ocr_mmproj_path).expanduser() if settings.ocr_mmproj_path else None
    if not model or not model.is_file():
        raise OcrError(
            "Serve PaddleOCR-VL GGUF: imposta ocr_model_path in config "
            "(setup.sh scarica PaddleOCR-VL-1.8-GGUF ufficiale) oppure ocr_endpoint."
        )
    if not mmproj or not mmproj.is_file():
        raise OcrError(f"mmproj non trovato: {mmproj} (richiesto per il vision encoder)")
    binary = find_llama_server(settings)
    port = _free_port(settings.ocr_port)
    endpoint = f"http://127.0.0.1:{port}/v1"
    ctx = settings.ocr_context_per_slot * max(1, settings.ocr_parallel)
    cmd = [
        binary, "-m", str(model), "--mmproj", str(mmproj),
        "-ngl", "99", "-c", str(ctx), "-np", str(settings.ocr_parallel),
        "--host", "127.0.0.1", "--port", str(port),
        "--temp", "0",
    ]
    log(f"[ocr] avvio llama-server PaddleOCR-VL: {model.name} su {endpoint} (slot={settings.ocr_parallel})")
    log_path = Path("llama-server-ocr.log")
    log_fh = open(log_path, "ab")
    proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT)
    import time

    deadline = time.time() + 300
    while time.time() < deadline:
        if proc.poll() is not None:
            log_fh.close()
            raise OcrError(
                f"llama-server OCR terminato subito (vedi {log_path}). "
                "Possibili cause: build llama.cpp troppo vecchia per questa "
                "architettura (serve una con supporto PaddleOCR-VL), VRAM insufficiente. "
                f"Comando: {' '.join(cmd)}"
            )
        if _health_ok(endpoint.removesuffix("/v1")):
            return ServerHandle(proc, endpoint)
        time.sleep(1.5)
    raise OcrError(f"server OCR non pronto entro 300s (vedi {log_path})")


def ocr_image(endpoint: str, image_path: Path, timeout: float = 900.0) -> str:
    """OCR di una pagina immagine via PaddleOCR-VL (prompt `OCR:`, temp 0).

    Parameters
    ----------
    endpoint : str
        Base endpoint OpenAI-compatible (``.../v1``) del llama-server OCR.
    image_path : Path
        PNG della pagina renderizzata.
    timeout : float, default 900
        Timeout della richiesta in secondi.

    Returns
    -------
    str
        Markdown strutturato della pagina, ripulito dai token speciali.

    Raises
    ------
    OcrError
        Se il server non risponde o la risposta non e' utilizzabile.
    """
    data = base64.b64encode(image_path.read_bytes()).decode()
    body = {
        "model": "paddleocr-vl",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": "OCR:"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}},
            ],
        }],
        "temperature": 0.0,
        "top_p": 1.0,
        "top_k": 1,
        "max_tokens": 6000,
    }
    req = urllib.request.Request(
        endpoint.rstrip("/") + "/chat/completions",
        json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.load(resp)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise OcrError(f"OCR non raggiungibile ({endpoint}): {exc}") from exc
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise OcrError(f"risposta OCR inattesa: {str(payload)[:400]}") from exc
    if isinstance(content, list):  # alcuni server restituiscono parti
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    text = (content or "").strip()
    # rimuove eventuali token speciali sfuggiti
    text = re.sub(r"<\|[^|>]+\|>", "", text)
    return text.strip()


def decide_scanned(avg_chars: float, coverages: list[float], fonts_per_page: list[int]) -> bool:
    """Decide se un PDF e' una scansione, solo da evidenze strutturali.

    Parameters
    ----------
    avg_chars : float
        Caratteri di text layer per pagina (media sul campione).
    coverages : list of float
        Per pagina campionata, frazione massima dell'area coperta da una
        singola immagine embedded (0..1+).
    fonts_per_page : list of int
        Font per pagina campionata.

    Returns
    -------
    bool
        True se la maggioranza delle pagine campionate e' un'immagine a
        pagina intera (produzione tipica da scansione, anche con OCR layer
        nascosto), oppure se il testo e' quasi assente e non ci sono font.
    """
    if coverages:
        full = sum(1 for c in coverages if c >= 0.85)
        if full >= (len(coverages) + 1) // 2 and full >= 1:
            return True
    fonts_zero = fonts_per_page and (
        sum(1 for f in fonts_per_page if f == 0) >= (len(fonts_per_page) + 1) // 2
    )
    return bool(avg_chars < 100 and fonts_zero)


def detect_scanned_pdf(pdf_path: Path, log=print) -> tuple[bool, dict]:
    """Campiona il PDF con poppler e decide se e' una scansione.

    Nessun modello: usa `pdfinfo` (pagine/dimensioni), `pdftotext`
    (caratteri di text layer), `pdfimages -list` (copertura immagini
    corretta per i ppi dichiarati) e `pdffonts`.

    Parameters
    ----------
    pdf_path : Path
        PDF da classificare.
    log : callable
        Callback di logging.

    Returns
    -------
    (scanned, evidence) : tuple of (bool, dict)
        `evidence` riporta pagine, caratteri medi, coperture e font campionati;
        in caso di poppler assente `scanned=False` con `evidence["error"]`.
    """
    if not (shutil.which("pdfinfo") and shutil.which("pdftotext") and shutil.which("pdfimages")):
        log("[ocr] poppler-utils non trovato: rilevamento scansione non disponibile")
        return False, {"error": "poppler-utils missing"}
    info = subprocess.run([shutil.which("pdfinfo"), str(pdf_path)], capture_output=True, text=True)
    pages = 0
    page_w = page_h = 0.0
    for line in info.stdout.splitlines():
        if line.startswith("Pages:"):
            pages = int(line.split(":", 1)[1].strip() or 0)
        elif line.startswith("Page size:"):
            m = re.search(r"([\d.]+) x ([\d.]+) pts", line)
            if m:
                page_w, page_h = float(m.group(1)), float(m.group(2))
    if pages <= 0 or not page_w:
        return False, {"error": "pdfinfo failed"}
    mid = max(1, pages // 2)
    sample = sorted({p for p in (1, 2, mid, pages) if 1 <= p <= pages})
    chars: list[float] = []
    coverages: list[float] = []
    fonts: list[int] = []
    page_area = page_w * page_h
    for p in sample:
        txt = subprocess.run(
            [shutil.which("pdftotext"), "-f", str(p), "-l", str(p), str(pdf_path), "-"],
            capture_output=True, text=True,
        )
        chars.append(float(len(txt.stdout.strip())))
        lst = subprocess.run(
            [shutil.which("pdfimages"), "-list", "-f", str(p), "-l", str(p), str(pdf_path)],
            capture_output=True, text=True,
        )
        best = 0.0
        for line in lst.stdout.splitlines():
            parts = line.split()
            # colonne: page num type width height color comp bpc enc interp object ID x-ppi y-ppi size ratio
            if len(parts) < 14 or parts[2] != "image":
                continue
            try:
                w_px, h_px = float(parts[3]), float(parts[4])
                x_ppi, y_ppi = float(parts[12]), float(parts[13])
            except (ValueError, IndexError):
                continue
            if x_ppi > 0 and y_ppi > 0:
                area = (w_px / x_ppi * 72) * (h_px / y_ppi * 72)
                best = max(best, area / page_area if page_area else 0.0)
        coverages.append(round(best, 3))
        fnt = subprocess.run(
            [shutil.which("pdffonts"), "-f", str(p), "-l", str(p), str(pdf_path)],
            capture_output=True, text=True,
        )
        font_lines = [l for l in fnt.stdout.splitlines() if l.strip() and not l.startswith("name") and set(l.strip()) != {"-"}]
        fonts.append(len(font_lines))
    avg_chars = sum(chars) / len(chars) if chars else 0.0
    evidence = {
        "pages": pages, "sample_pages": sample,
        "avg_text_chars_per_page": round(avg_chars),
        "image_coverage": coverages, "fonts_per_page": fonts,
    }
    scanned = decide_scanned(avg_chars, coverages, fonts)
    log(
        f"[ocr] scansione? {scanned} "
        f"(pagine={pages}, caratteri/pag.~{avg_chars:.0f}, "
        f"copertura={coverages}, font/pag={fonts})"
    )
    return scanned, evidence


def render_pages(pdf_path: Path, pages_dir: Path, dpi: int, max_pages: int, log=print) -> list[Path]:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        raise OcrError("pdftoppm non trovato: installa poppler-utils")
    pages_dir.mkdir(parents=True, exist_ok=True)
    prefix = pages_dir / "page"
    cmd = [pdftoppm, "-png", "-r", str(dpi)]
    if max_pages and max_pages > 0:
        cmd += ["-f", "1", "-l", str(max_pages)]
    cmd += [str(pdf_path), str(prefix)]
    log("[ocr] render pagine: " + " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise OcrError(f"pdftoppm fallito: {(proc.stderr or '')[-1000:]}")
    pages = sorted(pages_dir.glob("page-*.png"))
    if not pages:
        raise OcrError("nessuna pagina renderizzata")
    log(f"[ocr] {len(pages)} pagine renderizzate a {dpi} dpi")
    return pages


def _norm_line(line: str) -> str:
    s = re.sub(r"\d+", "#", line.strip().lower())
    return re.sub(r"\s+", " ", s)


def clean_pages(pages_text: list[str]) -> list[str]:
    """Rimuove intestazioni correnti ripetute e numeri di pagina soli."""
    n = len(pages_text)
    freq: Counter[str] = Counter()
    per_page_lines: list[list[str]] = []
    for text in pages_text:
        lines = text.splitlines()
        per_page_lines.append(lines)
        for norm in {_norm_line(l) for l in lines if l.strip()}:
            freq[norm] += 1
    threshold = max(2, (n + 1) // 2) if n >= 2 else n + 1
    running = {line for line, c in freq.items() if c >= threshold and 0 < len(line) <= 90}
    cleaned: list[str] = []
    for lines in per_page_lines:
        kept = []
        for line in lines:
            if _PAGE_NUM_RE.match(line.strip()):
                continue
            if _norm_line(line) in running and line.strip():
                continue
            kept.append(line)
        # collassa righe vuote multiple
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
        cleaned.append(text)
    return cleaned


def _layout_figure_boxes(
    pdf_path: Path, settings: Settings, workdir: Path, log=print
) -> dict[int, list[tuple[float, float, float, float]]]:
    """Bounding box delle figure da Docling (PictureItem), se disponibile.

    Parameters
    ----------
    pdf_path : Path
        PDF sorgente.
    settings : Settings
        Deve avere `docling_python` impostato (venv con Docling).
    workdir : Path
        Cartella per il JSON temporaneo.
    log : callable
        Callback di logging.

    Returns
    -------
    dict
        {pagina (1-based): [(l, t, r, b) in punti PDF, origine top-left]}.
        Vuoto se Docling non e' configurato o fallisce (fallback euristico).
    """
    if not settings.docling_python:
        log("[ocr] figure: docling_python non impostato, uso il rilevatore euristico (meno preciso)")
        return {}
    out_json = (workdir / "ocr" / "figures.json").resolve()
    cmd = [
        settings.docling_python, "-m", "everything2epub.docling_layout",
        str(pdf_path.resolve()), str(out_json), str(settings.ocr_max_pages or 0),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=workdir)
    if proc.returncode != 0 or not out_json.is_file():
        log(f"[ocr] figure: layout Docling fallito, uso il rilevatore euristico: {(proc.stderr or '')[-300:]}")
        return {}
    boxes: dict[int, list] = {}
    for fig in json.loads(out_json.read_text(encoding="utf-8")):
        boxes.setdefault(int(fig["page"]), []).append(tuple(float(v) for v in fig["box"]))
    return boxes


def _heuristic_figure_boxes_px(img_path: Path) -> list[tuple[int, int, int, int]]:
    """Figure candidate per proiezione d'inchiostro (fallback senza Docling).

    Parameters
    ----------
    img_path : Path
        PNG della pagina renderizzata.

    Returns
    -------
    list of tuple
        [(x0, y0, x1, y1) in pixel]; vuoto se Pillow manca o non trova nulla.
        Criteri conservativi: bande separate da >=32 px bianchi, altezza
        >=180 px, densita' d'inchiostro >=0.14, larghezza >=30% pagina.
    """
    try:
        from PIL import Image
    except ImportError:
        return []
    im = Image.open(img_path).convert("L")
    w, h = im.size
    small = im.resize((max(1, w // 4), max(1, h // 4)))
    sw, sh = small.size
    px = small.load()
    row_stats = []
    for y in range(sh):
        ink = 0
        minx, maxx = sw, -1
        for x in range(sw):
            if px[x, y] < 180:
                ink += 1
                minx = min(minx, x)
                maxx = max(maxx, x)
        row_stats.append((ink, minx, maxx))
    bands: list[tuple[int, int]] = []
    start = None
    gap = 0
    last = 0
    for y, (ink, _, _) in enumerate(row_stats):
        if ink > 0:
            if start is None:
                start = y
            gap = 0
            last = y
        elif start is not None:
            gap += 1
            if gap >= 8:  # >=32 px originali di respiro tra i blocchi
                bands.append((start, last + 1))
                start = None
                gap = 0
    if start is not None:
        bands.append((start, last + 1))
    boxes = []
    for y0, y1 in bands:
        ink = sum(row_stats[y][0] for y in range(y0, y1))
        minx = min(row_stats[y][1] for y in range(y0, y1) if row_stats[y][0] > 0)
        maxx = max(row_stats[y][2] for y in range(y0, y1) if row_stats[y][0] > 0)
        height_px = (y1 - y0) * 4
        density = ink / max(1, (y1 - y0) * sw)
        width_frac = ((maxx - minx + 1) * 4) / max(1, w)
        if height_px >= 180 and density >= 0.14 and width_frac >= 0.30:
            boxes.append((minx * 4, y0 * 4, min((maxx + 1) * 4, w), min(y1 * 4, h)))
    return boxes


def _extract_page_crops(
    pages: list[Path],
    texts: list[str],
    md_dir: Path,
    settings: Settings,
    pdf_path: Path,
    workdir: Path,
    log=print,
) -> dict[int, list[Path]]:
    """Ritaglia le figure inline dalle pagine di testo (mai perse).

    Parameters
    ----------
    pages : list of Path
        PNG renderizzati (stessa lunghezza di `texts`).
    texts : list of str
        Testi OCR puliti per pagina.
    md_dir : Path
        Cartella `ocr/`; i ritagli vanno in `md_dir/pages/`.
    settings, pdf_path, workdir, log
        Vedi :func:`_layout_figure_boxes`.

    Returns
    -------
    dict
        {pagina (1-based): [Path dei PNG ritagliati]}; pagine-illustrazione
        escluse (gia' conservate intere da `pages_to_markdown`).
    """
    try:
        from PIL import Image
    except ImportError:
        log("[ocr] figure: Pillow non disponibile (pip install '.[ocr]'), figure inline non ritagliate")
        return {}
    layout_boxes = _layout_figure_boxes(pdf_path, settings, workdir, log=log)
    scale = settings.ocr_dpi / 72.0
    crops: dict[int, list[Path]] = {}
    pages_dir = md_dir / "pages"
    for idx, (img, text) in enumerate(zip(pages, texts), start=1):
        if len(re.sub(r"\s+", "", text)) < 40:
            continue  # pagina-illustrazione: intera, nessun ritaglio
        if idx in layout_boxes:
            with Image.open(img) as im:
                W, H = im.size
                boxes_px = [
                    (int(l * scale), int(t * scale), int(r * scale), int(b * scale))
                    for (l, t, r, b) in layout_boxes[idx]
                ]
        else:
            boxes_px = _heuristic_figure_boxes_px(img)
            with Image.open(img) as im:
                W, H = im.size
        kept: list[Path] = []
        rects: list[tuple[int, int, int, int]] = []
        with Image.open(img) as im:
            W, H = im.size
            for (x0, y0, x1, y1) in boxes_px:
                x0 = max(0, min(x0, W - 1)); y0 = max(0, min(y0, H - 1))
                x1 = max(x0 + 1, min(x1, W)); y1 = max(y0 + 1, min(y1, H))
                if (x1 - x0) < 100 or (y1 - y0) < 100:
                    continue
                if (x1 - x0) * (y1 - y0) < 0.01 * W * H:
                    continue
                # dedupe: scarta se quasi coincide con un ritaglio gia' preso
                dup = False
                for (a0, b0, a1, b1) in rects:
                    inter = max(0, min(x1, a1) - max(x0, a0)) * max(0, min(y1, b1) - max(y0, b0))
                    if inter > 0.5 * min((x1 - x0) * (y1 - y0), (a1 - a0) * (b1 - b0)):
                        dup = True
                        break
                if dup:
                    continue
                rects.append((x0, y0, x1, y1))
                pad = 8
                crop = im.crop((max(0, x0 - pad), max(0, y0 - pad),
                                min(W, x1 + pad), min(H, y1 + pad)))
                out = pages_dir / f"fig-p{idx:03d}-{len(kept)+1}.png"
                crop.save(out)
                kept.append(out)
        if kept:
            crops[idx] = kept
            log(f"[ocr] figure: pagina {idx}: {len(kept)} ritaglio/i inline")
    return crops


def pages_to_markdown(
    pages: list[Path],
    texts: list[str],
    md_dir: Path,
    crops_by_page: dict[int, list[Path]] | None = None,
) -> Path:
    """Assembla il Markdown del libro; pagine-illustrazione -> immagine intera.

    Parameters
    ----------
    pages, texts, md_dir
        Pagine renderizzate, testi OCR puliti (stessa lunghezza) e cartella
        di output (le immagini sono referenziate come ``pages/<nome>``).
    crops_by_page : dict or None
        Ritagli figura per pagina (1-based) da :func:`_extract_page_crops`:
        inseriti al primo placeholder figura del VL, o prima della caption,
        o in fondo alla pagina — mai persi.

    Returns
    -------
    Path
        Il file ``book.md`` scritto.
    """
    crops_by_page = crops_by_page or {}
    md_dir.mkdir(parents=True, exist_ok=True)
    parts: list[str] = []
    for idx, (img, text) in enumerate(zip(pages, texts), start=1):
        text = text.strip()
        if len(re.sub(r"\s+", "", text)) < 40:
            # pagina quasi solo illustrazione: conservala come immagine
            # (il .md vive in ocr_dir/, le pagine renderizzate in ocr_dir/pages/)
            parts.append(f"![](pages/{img.name})\n")
            continue
        crops = crops_by_page.get(idx, [])
        refs = [f"![](pages/{c.name})" for c in crops]
        placeholders = list(_FIGURE_IMG_RE.finditer(text))
        if refs and placeholders:
            rebuilt: list[str] = []
            pos = 0
            for j, m in enumerate(placeholders):
                rebuilt.append(text[pos:m.start()])
                if j == 0:
                    rebuilt.append("\n\n" + "\n\n".join(refs) + "\n\n")
                pos = m.end()
            rebuilt.append(text[pos:])
            text = "".join(rebuilt)
        elif refs:
            caption = re.search(
                r"(?im)^[ \t]*(figure|fig\.|table|plate|illustration)\b", text
            )
            if caption:
                text = (
                    text[:caption.start()]
                    + "\n\n" + "\n\n".join(refs) + "\n\n"
                    + text[caption.start():]
                )
            else:
                text = text + "\n\n" + "\n\n".join(refs)
        else:
            # placeholder figura del modello senza ritaglio disponibile
            text = _FIGURE_IMG_RE.sub("", text)
        parts.append(text)
        parts.append("")
    md_path = md_dir / "book.md"
    md_path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    return md_path


def pdf_title(pdf_path: Path) -> str:
    pdfinfo = shutil.which("pdfinfo")
    if pdfinfo:
        proc = subprocess.run([pdfinfo, str(pdf_path)], capture_output=True, text=True)
        for line in proc.stdout.splitlines():
            if line.startswith("Title:") and line.split(":", 1)[1].strip():
                title = line.split(":", 1)[1].strip()
                if len(title) > 300:  # tronca a confine di parola, non a meta'
                    title = title[:300].rsplit(" ", 1)[0]
                return title
    return pdf_path.stem


def ocr_pdf_to_epub(
    pdf_path: Path,
    out_epub: Path,
    settings: Settings,
    workdir: Path,
    log=print,
) -> Path:
    """PDF scansionato -> EPUB intermedio via OCR PaddleOCR-VL (vedi docstring modulo)."""
    from .normalize import _run, _which

    server = ensure_ocr_server(settings, log=log)
    ocr_dir = workdir / "ocr"
    try:
        pages = render_pages(pdf_path, ocr_dir / "pages", settings.ocr_dpi, settings.ocr_max_pages, log=log)

        def work(img: Path) -> str:
            return ocr_image(server.endpoint, img)

        workers = max(1, settings.ocr_parallel)
        if workers > 1 and len(pages) > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                texts = list(pool.map(work, pages))
            # pool.map solleva alla prima eccezione in ordine: ok, fallisce chiaro
        else:
            texts = [work(p) for p in pages]
    finally:
        server.stop()
    log(f"[ocr] OCR completato su {len(texts)} pagine")
    texts = clean_pages(texts)
    crops = _extract_page_crops(
        pages, texts, ocr_dir, settings, pdf_path, workdir, log=log
    )
    md_path = pages_to_markdown(pages, texts, ocr_dir, crops_by_page=crops)
    pandoc = _which("pandoc", settings.pandoc)
    title = pdf_title(pdf_path)
    _run(
        [
            pandoc, str(md_path), "-o", str(out_epub),
            "--resource-path", str(ocr_dir),
            "--extract-media", str((workdir / "ocr-media").resolve()),
            "--metadata", f"title={title}",
            "--metadata", "lang=und",
        ],
        log=log,
    )
    log(f"[ocr] EPUB intermedio OCR scritto: {out_epub} (titolo: {title})")
    return Path(out_epub)
