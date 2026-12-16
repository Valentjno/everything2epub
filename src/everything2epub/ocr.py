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


def pages_to_markdown(pages: list[Path], texts: list[str], md_dir: Path) -> Path:
    """Assembla il Markdown del libro; pagine-illustrazione -> immagine intera."""
    md_dir.mkdir(parents=True, exist_ok=True)
    parts: list[str] = []
    for idx, (img, text) in enumerate(zip(pages, texts), start=1):
        text = text.strip()
        if len(re.sub(r"\s+", "", text)) < 40:
            # pagina quasi solo illustrazione: conservala come immagine
            # (il .md vive in ocr_dir/, le pagine renderizzate in ocr_dir/pages/)
            parts.append(f"![](pages/{img.name})\n")
            continue
        # placeholder figura del modello senza file reale: rimuovili
        # (la pagina intera non viene duplicata per figure inline in v1)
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
    md_path = pages_to_markdown(pages, texts, ocr_dir)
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
