"""EPUB sintetico completo: traduzione finta end-to-end + invarianti QA.

Verifica le tre promesse del tool:
1. le immagini restano byte-identiche,
2. i link interni (file#id) continuano a risolvere,
3. il markup inline sopravvive alla traduzione.
"""

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from everything2epub.epubdoc import translate_epub
from everything2epub.qa import check_images, check_links
from everything2epub.epubdoc import EpubBook

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082"
)

OPF = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="id" version="3.0" xml:lang="C">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="id">test-1</dc:identifier>
    <dc:title>Test Book</dc:title>
    <dc:language>en</dc:language>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
  </metadata>
  <manifest>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="img1" href="pic.png" media-type="image/png"/>
    <item id="css" href="style.css" media-type="text/css"/>
  </manifest>
  <spine><itemref idref="ch1"/></spine>
</package>
"""

CH1 = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en">
<head><title>Chapter 1</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>
<h1 id="top">The Deadly Theatre</h1>
<p>We see his plays done by <em>good actors</em>, yet secretly we find it boring.
See <a href="#note">the note</a> and <a href="ch1.xhtml#note">again</a>.</p>
<p><img src="pic.png" alt="cover"/></p>
<p id="note">A footnote about the objective.</p>
</body>
</html>
"""

NAV = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="en">
<head><title>Contents</title></head>
<body><nav epub:type="toc"><ol><li><a href="ch1.xhtml#top"><span id="OLE_LINK1" class="anchor"/>Chapter 1</a></li></ol></nav></body>
</html>
"""

CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""


def build_epub(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as z:
        zi = zipfile.ZipInfo("mimetype")
        zi.compress_type = zipfile.ZIP_STORED
        z.writestr(zi, "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", OPF)
        z.writestr("OEBPS/ch1.xhtml", CH1)
        z.writestr("OEBPS/nav.xhtml", NAV)
        z.writestr("OEBPS/pic.png", PNG_1PX)
        z.writestr("OEBPS/style.css", "p { margin: 1em; }")


class FakeTranslator:
    """Sostituzioni parola-per-parola deterministiche (testa il plumbing)."""

    WORDS = {
        "The Deadly Theatre": "Il Teatro Letale",
        "Chapter 1": "Capitolo 1",
        "We see his plays done by": "Vediamo le sue opere interpretate da",
        "good actors": "bravi attori",
        "yet secretly we find it boring": "eppure in segreto ci sembrano noiose",
        "See": "Vedi",
        "the note": "la nota",
        "again": "di nuovo",
        "A footnote about the objective": "Una nota sull'obiettivo",
        "Contents": "Contenuti",
    }

    def translate(self, text, delimiters=False, attempt=0):
        out = text
        for en, it in sorted(self.WORDS.items(), key=lambda kv: -len(kv[0])):
            out = out.replace(en, it)
        return out


def test_translate_epub_end_to_end(tmp_path):
    src = tmp_path / "in.epub"
    dst = tmp_path / "out.epub"
    build_epub(src)
    stats = translate_epub(src, dst, FakeTranslator(), target_code="it", log=lambda *a: None)
    assert stats.blocks_failed == 0
    assert stats.blocks_translated >= 3

    book = EpubBook(dst)
    links = check_links(book)
    assert links["broken_file_refs"] == []
    assert links["broken_fragment_refs"] == []

    images = check_images(src, dst)
    assert images["identical"] is True
    assert images["count"] == 1

    ch1 = book.by_name["OEBPS/ch1.xhtml"].decode()
    assert "Il Teatro Letale" in ch1
    assert "<em>bravi attori</em>" in ch1
    assert 'href="#note"' in ch1
    assert "⟦" not in ch1

    opf = book.by_name[book.opf_path].decode()
    assert "<dc:language>it</dc:language>" in opf
    # il vecchio xml:lang="C" (da locale di sistema) deve essere corretto
    assert 'xml:lang="it"' in opf
    assert 'xml:lang="C"' not in opf


def test_cover_survives_translation(tmp_path):
    """La copertina non deve perdersi ne' cambiare durante la traduzione."""
    from everything2epub.qa import check_cover

    src = tmp_path / "in.epub"
    build_epub(src)
    cover_bytes = b"\xff\xd8\xff\xe0" + b"the-real-cover" * 10 + b"\xff\xd9"
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("OEBPS/cover.jpg", cover_bytes)
    dst = tmp_path / "out.epub"
    translate_epub(src, dst, FakeTranslator(), target_code="it", log=lambda *a: None)
    result = check_cover(src, dst)
    assert result["found"] is True
    assert result["identical"] is True
    assert EpubBook(dst).by_name["OEBPS/cover.jpg"] == cover_bytes


def test_add_cover_when_missing(tmp_path):
    """EPUB senza cover (es. da Pandoc/OCR): apply_pdf_cover la aggiunge
    con manifest+spine+guide coerenti."""
    from everything2epub.normalize import apply_pdf_cover

    src = tmp_path / "in.epub"
    build_epub(src)  # nessun item cover-image
    jpg = tmp_path / "page1.jpg"
    jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"fake-jpeg-cover" + b"\xff\xd9")
    assert apply_pdf_cover(src, jpg, log=lambda *a: None) is True
    book = EpubBook(src)
    assert book.by_name["OEBPS/cover.jpg"] == jpg.read_bytes()
    opf = book.by_name[book.opf_path].decode()
    assert 'properties="cover-image"' in opf
    assert any(n.endswith("cover.xhtml") for n in book.by_name)
    # il documento cover e' in spine come prima voce
    assert book.spine_docs()[0].endswith("cover.xhtml")


def test_fix_nav_empty_spans(tmp_path):
    """Span vuoti nella nav (artefatto Pandoc da DOCX): rimossi, testo e id salvi."""
    from everything2epub.normalize import fix_nav_empty_spans

    src = tmp_path / "in.epub"
    build_epub(src)
    fix_nav_empty_spans(src, log=lambda *a: None)
    book = EpubBook(src)
    nav = book.by_name["OEBPS/nav.xhtml"].decode()
    assert "<span" not in nav
    assert "Chapter 1" in nav
    assert 'id="OLE_LINK1"' in nav  # id trasferito al <a> padre
