"""Test della pulizia/assemblaggio OCR (senza modello: input simulati)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from everything2epub.ocr import (
    _heuristic_figure_boxes_px,
    clean_pages,
    decide_scanned,
    pages_to_markdown,
)


def test_decide_scanned():
    # libro born-digital: testo pieno, solo la copertina e' un'immagine
    assert decide_scanned(2200, [0.29, 0.0, 0.0, 0.0], [3, 3, 3, 3]) is False
    # scansione vera: immagini a pagina intera ovunque (anche con OCR layer)
    assert decide_scanned(1800, [0.86, 0.9, 0.88], [1, 1, 1]) is True
    # solo-immagine senza text layer ne' font
    assert decide_scanned(0, [0.95, 0.92], [0, 0]) is True
    # testo quasi assente ma con font veri: e' un documento born-digital rado
    assert decide_scanned(50, [0.0, 0.0], [2, 2]) is False
    # testo quasi assente, nessun font, nessuna immagine a pagina intera
    assert decide_scanned(50, [0.0, 0.0], [0, 0]) is True
    # una sola pagina campionata a copertura piena (libro di una pagina)
    assert decide_scanned(10, [1.0], [0]) is True


def test_clean_pages_removes_running_headers_and_pagenums():
    pages = [
        "THE GOLDEN FARMER\n\nChapter 1\n\nSome opening text here.\n\n3",
        "THE GOLDEN FARMER\n\nMore text follows here now.\n\n4",
        "THE GOLDEN FARMER\n\nEven more text on this page.\n\n5",
        "THE GOLDEN FARMER\n\nFinal text of the sample.\n\n6",
    ]
    cleaned = clean_pages(pages)
    for text in cleaned:
        assert "THE GOLDEN FARMER" not in text
    assert cleaned[0].endswith("Some opening text here.")
    assert "More text follows" in cleaned[1]


def test_clean_pages_keeps_short_books_intact():
    pages = ["Title Page\n\nHello world.", "Second page text."]
    assert clean_pages(pages) == pages


def test_pages_to_markdown_illustration_page_becomes_image(tmp_path):
    img_text = tmp_path / "page-001.png"
    img_text.write_bytes(b"\x89PNG")
    img_pic = tmp_path / "page-002.png"
    img_pic.write_bytes(b"\x89PNG")
    md = pages_to_markdown(
        [img_text, img_pic],
        ["A heading\n\n" + ("word " * 40), ""],
        tmp_path,
    )
    content = md.read_text(encoding="utf-8")
    assert "pages/page-002.png" in content  # pagina illustrazione conservata (path relativo corretto)
    assert "word word" in content


def _page(tmp_path, name="page-001.png"):
    p = tmp_path / name
    p.write_bytes(b"\x89PNG")
    return p


def test_markdown_inserts_crop_before_caption(tmp_path):
    page = _page(tmp_path)
    crop = tmp_path / "fig-p001-1.png"
    crop.write_bytes(b"\x89PNG")
    text = "Intro text here.\n\nFigure 1: attendance chart.\n\nMore text follows."
    md = pages_to_markdown([page], [text], tmp_path, crops_by_page={1: [crop]})
    content = md.read_text(encoding="utf-8")
    assert "pages/fig-p001-1.png" in content
    assert content.index("fig-p001-1.png") < content.index("Figure 1:")


def test_markdown_crop_replaces_placeholder(tmp_path):
    page = _page(tmp_path)
    crop = tmp_path / "fig-p001-1.png"
    crop.write_bytes(b"\x89PNG")
    text = "Before the chart ![figure](x) after the chart the crowd laughed loudly."
    md = pages_to_markdown([page], [text], tmp_path, crops_by_page={1: [crop]})
    content = md.read_text(encoding="utf-8")
    assert "pages/fig-p001-1.png" in content
    assert "](x)" not in content


def test_heuristic_detector_finds_dense_block():
    import pytest

    Image = pytest.importorskip("PIL.Image")
    Draw = pytest.importorskip("PIL.ImageDraw")
    im = Image.new("RGB", (1200, 1600), "white")
    d = Draw.Draw(im)
    # righe di testo
    for y in range(120, 300, 45):
        d.rectangle([100, y, 900, y + 18], fill="black")
    # figura densa (grafico a barre) ben separata
    d.rectangle([250, 700, 950, 1300], outline="black", width=5)
    for i in range(5):
        x = 320 + i * 120
        d.rectangle([x, 900 + (i % 3) * 80, x + 60, 1280], fill="black")
    # didascalia
    for y in range(1380, 1460, 45):
        d.rectangle([100, y, 800, y + 18], fill="black")
    import tempfile, pathlib

    p = pathlib.Path(tempfile.mkdtemp()) / "synth.png"
    im.save(p)
    boxes = _heuristic_figure_boxes_px(p)
    assert boxes, "atteso almeno un candidato figura"
    x0, y0, x1, y1 = boxes[0]
    assert y0 > 500 and y1 < 1450  # banda della figura, non del testo
