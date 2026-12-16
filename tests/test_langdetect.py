"""Test del rilevamento lingua e della regola skip-same-language."""

import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from everything2epub.langdetect import (
    detect_epub_language,
    detect_language,
    should_skip_translation,
)

EN = (
    "The actor must not play the emotion but the objective, moment by moment, "
    "because the audience sees the effect that the information has on the "
    "situation in which the character finds himself, and they assume that "
    "this is where the information comes from."
)
IT = (
    "L'attore non deve interpretare l'emozione ma l'obiettivo, momento dopo "
    "momento, perché il pubblico vede l'effetto che l'informazione ha sulla "
    "situazione in cui si trova il personaggio, e suppone che sia da lì che "
    "l'informazione provenga."
)
FR = (
    "L'acteur ne doit pas jouer l'émotion mais l'objectif, moment après "
    "moment, parce que le public voit l'effet que l'information produit sur "
    "la situation dans laquelle se trouve le personnage, et il suppose que "
    "c'est de là que vient l'information."
)
DE = (
    "Der Schauspieler darf nicht die Emotion spielen, sondern das Ziel, "
    "Moment für Moment, weil das Publikum die Wirkung sieht, die die "
    "Information auf die Situation hat, in der sich die Figur befindet, "
    "und es annimmt, dass die Information von dort kommt."
)
ES = (
    "El actor no debe interpretar la emoción sino el objetivo, momento a "
    "momento, porque el público ve el efecto que la información tiene sobre "
    "la situación en la que se encuentra el personaje, y supone que es de "
    "ahí de donde proviene la información."
)
PT = (
    "O ator não deve interpretar a emoção, mas o objetivo, momento após "
    "momento, porque o público vê o efeito que a informação tem sobre a "
    "situação em que o personagem se encontra, e supõe que é daí que vem "
    "a informação."
)


def test_detect_six_languages():
    assert detect_language(EN) == "en"
    assert detect_language(IT) == "it"
    assert detect_language(FR) == "fr"
    assert detect_language(DE) == "de"
    assert detect_language(ES) == "es"
    assert detect_language(PT) == "pt"


def test_detect_insufficient_evidence():
    assert detect_language("") is None
    assert detect_language("12345 !!! ???") is None
    assert detect_language("Bonjour") is None  # un token solo
    assert detect_language("la la la") is None  # ambiguo tra più lingue


def test_should_skip_translation():
    assert should_skip_translation("en", "en") is True
    assert should_skip_translation("EN", "en") is True
    assert should_skip_translation("fr", "en") is False
    assert should_skip_translation(None, "en") is False
    assert should_skip_translation("en", "en", force=True) is False
    assert should_skip_translation("it", "it") is True


def _load_builder():
    path = Path(__file__).parent / "test_epub_roundtrip.py"
    spec = importlib.util.spec_from_file_location("roundtrip_builder", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.build_epub


def test_detect_epub_language_synthetic(tmp_path):
    build_epub = _load_builder()
    src = tmp_path / "in.epub"
    build_epub(src)
    # il fixture e' in inglese ("The Deadly Theatre", "We see his plays...")
    assert detect_epub_language(src) == "en"
