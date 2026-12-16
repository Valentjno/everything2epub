"""Test della pulizia/assemblaggio OCR (senza modello: input simulati)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from everything2epub.ocr import clean_pages, pages_to_markdown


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
