"""Rilevamento lingua del documento (euristico, zero dipendenze).

Serve a due cose: dichiarare la lingua sorgente nei log e **saltare la
traduzione quando il documento e' gia' nella lingua target** (default:
inglese). L'implementazione e' volutamente semplice e prevedibile:
punteggio per lingua = occorrenze di parole-funzione caratteristiche
(articoli, pronomi, ausiliari) sul totale dei token, piu' un piccolo bonus
per caratteri diacritici tipici. Su prosa reale (campioni da paragrafi) e'
affidabile; su frammenti brevissimi o misti restituisce ``None``
("non determinabile") e il chiamante traduce comunque: il falso negativo
costa una traduzione in piu', il falso positivo costerebbe una traduzione
saltata per errore.

Lingue supportate per il rilevamento: en, it, fr, de, es, pt. Per altre
lingue (il modello ne supporta 102) il risultato e' ``None`` a meno che
l'utente dichiari ``--from-lang`` esplicitamente.
"""

from __future__ import annotations

import re
from pathlib import Path

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)

_STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(
        "the of and a an in to was is are were be been being have has had do does did "
        "i you he she it we they me him her us them my your his its our their mine yours "
        "this that these those am an the with for on at from by as but or not no if then "
        "when where which who whom what when while because until than so such only also "
        "very just more most other some any each every all both few own same too can could "
        "will would shall should may might must".split()
    ),
    "it": frozenset(
        "il lo la i gli le un uno una che e è di a da in con su per tra fra non si più anche "
        "ma se come io tu lui lei noi voi loro mio mia miei questo questa quello quella essere "
        "avere fare dire andare vedere sapere potere volere venire mettere prendere quando "
        "dove perché qui là così molto bene male già ancora sempre mai spesso ora allora poi "
        "quindi però invece ne ci vi gliene".split()
    ),
    "fr": frozenset(
        "le la les un une des du de et est à au aux en dans que qui il ils elle elles nous vous "
        "je tu ce cette ces cet mon ton son notre votre leur être avoir faire dire aller voir "
        "savoir pouvoir vouloir venir mettre prendre pour par sur plus pas ne se lui mais ou "
        "comme tout tous même alors quand où pourquoi ici là très bien mal déjà encore "
        "toujours jamais souvent maintenant donc cependant".split()
    ),
    "de": frozenset(
        "der die das ein eine einen einem einer eines und ist im am vom zum zur in den dem des "
        "von zu mit sich auf für nicht es als auch an werden aus er sie hat dass nach wird bei "
        "um sind noch wie über so haben nur oder aber vor seiner bis mehr durch man sein war "
        "ich du wir ihr mich dich uns euch mein dein sein unser euer dieser diese dieses jener "
        "wenn weil aber denn doch schon nur sehr immer nie oft jetzt dann also jedoch".split()
    ),
    "es": frozenset(
        "el la los las un una unos unas y o de en a con por para que es se del al lo como más "
        "pero sus le ya este esta esto porque entre cuando muy sin sobre también me hasta hay "
        "donde quien desde todo nos durante todos uno les ni contra otros ese eso ante ellos "
        "mí antes algunos qué yo otro otra él tanto esa estos mucho quienes nada muchos cual "
        "ser estar haber hacer decir ir ver saber poder querer venir poner tomar".split()
    ),
    "pt": frozenset(
        "o a os as um uma uns umas e ou de em do da dos das no na nos nas por pelo pela para "
        "com sem que se como mais mas ao ele ela nós vocês eu tu este esta isso porque entre "
        "quando muito já também sobre onde quem desde tudo durante todos um les nem contra "
        "outros esse isso ante eles mim antes alguns que outro outra ele tanto essa estes "
        "muito quem nada muitos qual ser estar haver fazer dizer ir ver saber poder querer "
        "vir pôr tomar".split()
    ),
}

# Bonus per caratteri fortemente caratteristici (peso piccolo, per non
# falsare il punteggio su testi con nomi propri stranieri).
_DIACRITIC_BONUS: dict[str, str] = {
    "fr": "çœâäîïôûëÿ",
    "es": "ñ¡¿",
    "pt": "ãõ",
    "de": "ß",
}


def detect_language(text: str, min_hits: int = 3) -> str | None:
    """Rileva la lingua prevalente di un testo.

    Parameters
    ----------
    text : str
        Testo campione (idealmente prosa: almeno qualche decina di parole).
    min_hits : int, default 3
        Numero minimo di parole-funzione totali per esprimere un giudizio.

    Returns
    -------
    str or None
        Codice ISO 639-1 (`"en"`, `"it"`, `"fr"`, `"de"`, `"es"`, `"pt"`)
        oppure `None` se l'evidenza è insufficiente/ambigua.
    """
    if not text:
        return None
    tokens = _WORD_RE.findall(text.lower())
    if len(tokens) < 3:
        return None
    scores: dict[str, float] = {}
    total_hits = 0
    for code, words in _STOPWORDS.items():
        hits = sum(1 for tok in tokens if tok in words)
        total_hits += hits
        scores[code] = hits / len(tokens)
    if total_hits < min_hits:
        return None
    for code, chars in _DIACRITIC_BONUS.items():
        bonus = sum(text.count(c) for c in chars)
        if bonus:
            scores[code] += min(0.05, bonus * 0.002)
    best = max(scores, key=lambda c: scores[c])
    # Ambiguita': il secondo arriva quasi pari -> non decidere.
    ordered = sorted(scores.values(), reverse=True)
    if len(ordered) > 1 and ordered[1] > 0 and ordered[0] < ordered[1] * 1.15:
        return None
    return best


def detect_epub_language(epub_path: str | Path, max_chars: int = 30000) -> str | None:
    """Campiona il testo della spine di un EPUB e ne rileva la lingua.

    Parameters
    ----------
    epub_path : str or Path
        EPUB intermedio da campionare.
    max_chars : int, default 30000
        Budget di caratteri di testo da raccogliere (dai primi documenti).

    Returns
    -------
    str or None
        Come :func:`detect_language`.
    """
    from .epubdoc import EpubBook, _parse_xml

    try:
        book = EpubBook(epub_path)
    except Exception:
        return None
    chunks: list[str] = []
    total = 0
    for doc in book.spine_docs():
        if total >= max_chars:
            break
        try:
            root = _parse_xml(book.by_name[doc])
        except Exception:
            continue
        text = " ".join(root.itertext())
        chunks.append(text)
        total += len(text)
    return detect_language(" ".join(chunks)[:max_chars])


def should_skip_translation(
    source_code: str | None, target_code: str, force: bool = False
) -> bool:
    """True se sorgente e target coincidono e l'utente non forza la traduzione.

    Parameters
    ----------
    source_code : str or None
        Lingua sorgente effettiva (dichiarata o rilevata); `None` = ignota.
    target_code : str
        Lingua di destinazione (codice ISO).
    force : bool, default False
        Se True, traduci comunque (es. per ritradurre una ristampa).

    Returns
    -------
    bool
    """
    if force or not source_code:
        return False
    return source_code.lower() == target_code.lower()
