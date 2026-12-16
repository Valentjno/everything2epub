"""Test dei fix-up di normalizzazione: blockquote, link rotti, titolo derivato."""

import importlib.util
import posixpath
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from lxml import etree

from everything2epub.epubdoc import EpubBook
from everything2epub.normalize import (
    _derive_title,
    _preprocess_txt,
    fix_blockquotes,
    fix_broken_links,
)


def _load_builder():
    path = Path(__file__).parent / "test_epub_roundtrip.py"
    spec = importlib.util.spec_from_file_location("roundtrip_builder2", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build_epub


CH1_BROKEN = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" lang="en">
<head><title>Chapter 1</title></head>
<body>
<h1 id="top">Chapter 1</h1>
<h2 id="getting-started-manual-no-agent">Getting started (manual)</h2>
<p>See <a href="#getting-started">the setup section</a> and
<a href="docs/missing.md">the missing doc</a> plus
<img src="missing.png" alt="A chart"/></p>
<blockquote><a href="#top">a quoted link</a> with trailing text</blockquote>
<p id="note">A footnote.</p>
</body>
</html>
"""


def _broken_epub(tmp_path) -> Path:
    build_epub = _load_builder()
    src = tmp_path / "in.epub"
    build_epub(src)
    tmp = tmp_path / "broken.epub"
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w") as zout:
        for info in zin.infolist():
            data = CH1_BROKEN.encode() if info.filename == "OEBPS/ch1.xhtml" else zin.read(info.filename)
            zout.writestr(info.filename, data)
    return tmp


def test_fix_blockquotes_and_broken_links(tmp_path):
    epub = _broken_epub(tmp_path)
    assert fix_blockquotes(epub, log=lambda *a: None) is True
    assert fix_broken_links(epub, log=lambda *a: None) is True
    book = EpubBook(epub)
    root = etree.fromstring(book.by_name["OEBPS/ch1.xhtml"])
    ns = {"x": "http://www.w3.org/1999/xhtml"}
    # blockquote ora contiene un <p>
    bq = root.find(".//x:blockquote", ns)
    assert bq is not None and bq.find("x:p", ns) is not None
    assert bq.find(".//x:a", ns) is not None
    hrefs = [a.get("href") for a in root.iter() if a.tag.endswith("}a")]
    # il link al file mancante e' stato spacchettato (testo conservato)
    assert not any(h and "missing.md" in h for h in hrefs)
    assert "the missing doc" in "".join(root.itertext())
    # l'ancora con slug diverso e' stata ricalibrata sull'id reale
    assert any(h == "#getting-started-manual-no-agent" for h in hrefs)
    # immagine mancante rimossa, alt conservato come testo
    assert not any(el.tag.endswith("}img") for el in root.iter())
    assert "A chart" in "".join(root.itertext())


def test_derive_title_markdown(tmp_path):
    md = tmp_path / "book.md"
    md.write_text("# My Real Title\n\nBody.\n", encoding="utf-8")
    assert _derive_title(md) == "My Real Title"


def test_derive_title_html(tmp_path):
    h = tmp_path / "page.html"
    h.write_text("<html><head><title>Some &amp; Title</title></head></html>", encoding="utf-8")
    assert _derive_title(h) == "Some &amp; Title"


def test_derive_title_gutenberg_txt(tmp_path):
    t = tmp_path / "bovary.txt"
    t.write_text("The Project Gutenberg eBook of Madame Bovary\n\nbody\n", encoding="utf-8")
    assert _derive_title(t) == "Madame Bovary"


def test_preprocess_txt(tmp_path):
    src = tmp_path / "book.txt"
    src.write_text(
        "CHAPTER I\n\nWe were in class when the head-\nmaster came in. "
        "This exam-\nple text continues normally.\n\nChapter 2\n\nMore text.\n",
        encoding="utf-8",
    )
    out = _preprocess_txt(src, tmp_path)
    content = out.read_text(encoding="utf-8")
    assert "# Chapter I" in content
    assert "# Chapter 2" in content
    assert "headmaster" in content  # sillabazione ricomposta
    assert "example" in content


def test_derive_title_fallback_stem(tmp_path):
    md = tmp_path / "my-book_file.md"
    md.write_text("no heading here\n", encoding="utf-8")
    assert _derive_title(md) == "My book file"
