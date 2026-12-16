"""Test di protezione markup: linearizza -> traduzione finta -> ricostruisci."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from lxml import etree

from everything2epub.epubdoc import (
    build_from_marked,
    linearize,
    markers_ok,
    normalize_caps_for_mt,
    split_long_marked,
)

XHTML = 'http://www.w3.org/1999/xhtml'


def parse(html: str):
    return etree.fromstring(f'<p xmlns="{XHTML}">{html}</p>'.encode())


def test_roundtrip_preserves_inline_and_void():
    p = parse('As in <a href="#c4">Chapter 4</a>, play the <i>objective</i>, '
              'not the emotion.<br/>Hit your <em>mark</em>.')
    marked, tpl = linearize(p)
    assert "⟦1⟧Chapter 4⟦/1⟧" in marked
    fake = (marked
            .replace("Chapter 4", "Capitolo 4")
            .replace("objective", "obiettivo")
            .replace("the emotion", "l'emozione")
            .replace("Hit your", "Colpisci il tuo")
            .replace("mark", "bersaglio"))
    assert markers_ok(marked, fake)
    build_from_marked(p, fake, tpl)
    out = etree.tostring(p, encoding="unicode")
    assert 'href="#c4"' in out
    assert "Capitolo 4" in out and "<i>obiettivo</i>" in out
    assert "<br" in out
    assert "<em>bersaglio</em>" in out
    assert "⟦" not in out


def test_transparent_span_not_marker_protected():
    """Caso Brook: 'I <span>CAN</span> take…' — lo span presentazionale non deve
    diventare un marker (il modello lascerebbe CAN non tradotto o tradurrebbe
    il frammento isolato). Resta nel testo, poi viene reinserito."""
    p = parse('I <span class="big">CAN </span>take any empty space and call it a bare stage.')
    marked, tpl = linearize(p)
    assert "⟦" not in marked
    assert "CAN" in marked
    assert len(tpl.transparents) == 1
    fake = "Posso prendere qualsiasi spazio vuoto e chiamarlo un palco nudo."
    build_from_marked(p, fake, tpl)
    out = etree.tostring(p, encoding="unicode")
    assert "CAN" not in out
    assert " ".join(p.itertext()).split() == fake.split()
    # lo span reinserito avvolge circa la parola corrispondente a CAN
    assert 'class="big"' in out
    span_text = "".join(p[0].itertext()) if len(p) else ""
    assert span_text.lower() in ("posso", "prendere")


def test_transparent_span_with_link_inside():
    """Span che contiene un link: il link resta protetto da marker, lo span
    viene sfondato senza perdere testo."""
    p = parse('See <span class="x"><a href="#n">the note</a></span> now.')
    marked, tpl = linearize(p)
    assert "⟦1⟧the note⟦/1⟧" in marked
    fake = marked.replace("the note", "la nota").replace("now", "ora")
    build_from_marked(p, fake, tpl)
    out = etree.tostring(p, encoding="unicode")
    assert 'href="#n"' in out and "la nota" in out and "ora" in out


def test_normalize_caps_for_mt():
    # enfasi tipografica in maiuscolo -> minuscolo per il modello
    assert normalize_caps_for_mt("I CAN take THE Deadly Theatre") == "I can take the Deadly Theatre"
    # acronimi comuni preservati, parole normali intatte
    assert normalize_caps_for_mt("The BBC is in the USA, OK?") == "The BBC is in the USA, OK?"
    assert normalize_caps_for_mt("No change here.") == "No change here."
    # i marker non sono alterati
    assert "⟦1⟧can⟦/1⟧" in normalize_caps_for_mt("⟦1⟧CAN⟦/1⟧")


def test_nested_inline():
    p = parse('Play <a href="#x">the <em>inner</em> beat</a> now.')
    marked, tpl = linearize(p)
    fake = marked.replace("inner", "interiore").replace("beat", "battuta").replace("now", "ora")
    assert markers_ok(marked, fake)
    build_from_marked(p, fake, tpl)
    out = etree.tostring(p, encoding="unicode")
    assert "<em>interiore</em>" in out and 'href="#x"' in out


def test_markers_ok_rejects_missing():
    marked = "a ⟦1⟧b⟦/1⟧ c ⟦2⟧d⟦/2⟧"
    assert not markers_ok(marked, "a ⟦1⟧b⟦/1⟧ c d")
    assert not markers_ok(marked, "a ⟦1⟧b c ⟦2⟧d⟦/2⟧")


def test_split_long_at_depth_zero():
    marked = ("First sentence here. ⟦1⟧Second sentence⟦/1⟧ follows. " * 40)
    pieces = split_long_marked(marked, limit=300)
    assert len(pieces) > 1
    assert "".join(pieces) == marked
    for piece in pieces:
        opens = sum(1 for m in __import__("re").finditer(r"⟦\d+⟧", piece))
        closes = sum(1 for m in __import__("re").finditer(r"⟦/\d+⟧", piece))
        # ogni pezzo deve essere bilanciato: lo split avviene solo a
        # profondita' marker 0 nel testo completo.
        assert opens == closes
