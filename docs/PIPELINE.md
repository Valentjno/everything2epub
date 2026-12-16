# Pipeline: scelte, misure e insidie

Questo documento registra *perché* la pipeline è fatta così, con le misure
prese sulla macchina di sviluppo (RTX 3060 Laptop 6 GB, 12 GB RAM libere,
16–17 dicembre 2026) sui due libri di prova forniti dall'utente:
*The Empty Space* di Peter Brook (PDF) e *The Science and Art of Acting for
the Camera* (EPUB), più un DOCX dimostrativo con immagini e link interni.

## La decisione centrale: niente passaggio dal PDF

Domanda ricorrente: "converto tutto in PDF prima, controllo, poi traduco?"
**No.** Il PDF è un formato di *impaginazione*, non di struttura: passandoci
dentro perdi l'indice navigabile, i link interni veri (restano solo coordinate
di pagina), i metadati e la possibilità di mantenere le immagini embedded
byte-identiche (vengono ri-renderizzate a una risoluzione arbitraria).

La pipeline normalizza ogni formato direttamente a **EPUB intermedio** con il
tool migliore per quel formato, e traduce *lì*, sostituendo solo i nodi di
testo. Le immagini non vengono mai decodificate: lo ZIP viene riscritto
toccando solo i documenti XHTML tradotti e `dc:language` nell'OPF.

| Input | Motore | Perché |
|---|---|---|
| EPUB | copia 1:1 | già perfetto; tradurre in place è l'operazione più sicura possibile |
| DOCX | **Pandoc** | immagini byte-identiche, 39/39 link interni funzionanti nel test, struttura titoli/snippet fedele |
| MD/HTML/TXT | Pandoc | standard de facto |
| PDF | **Calibre** (default) o Docling | vedi confronto sotto |
| MOBI/AZW3/ODT/… | Calibre | unico supporto completo |

## PDF: Calibre vs Docling (misure)

Sul PDF di Brook (The Empty Space, ~49.700 parole):

- **Calibre** (default): 324 paragrafi, recupera corsivi e titoli, conserva
  le immagini embedded originali byte-identiche. Difetto: spezza alcuni
  paragrafi a metà frase (layout a colonne/margini). Conseguenza pratica:
  qualche frase tronca in più, facilmente assorbita dai fallback a segmenti
  della traduzione.
- **Docling** (misurato: **434 s** di sola conversione): 304 paragrafi
  (20 spezzature in meno), 10 intestazioni di sezione, ordine di lettura
  migliore — ma le immagini vengono **ri-renderizzate** (scala 3), non
  conservate byte-identiche, i corsivi nell'HTML esportato sono quasi
  sempre persi (0 tag `<em>`/`<i>` misurati) e restano ~3 intestazioni
  correnti nel testo. Attenzione: senza `image_mode=EMBEDDED` le immagini
  spariscono dall'HTML (default PLACEHOLDER) — `docling_export.py` lo imposta.

Default: `pdf_engine = "calibre"` per fedeltà grafica; `docling` quando la
struttura conta più delle immagini (testi tecnici, tabelle). Entrambi producono
lo stesso EPUB intermedio su cui poi si traduce.

Ispirato da (non copiato, licenze diverse): `tajirhas9/pdf2epub-ai`
(OCR+vision LLM a pagine, PolyForm Noncommercial — troppo pesante per il
nostro scopo "testo digitale → traduzione"), `wisupai/e2m` e
`bilingual_book_maker` (idea del modo "traduci in place conservando la
struttura"). Il codice qui è nostro e sottile: orchestriamo tool maturi.

## Traduzione: Hy-MT3 1.8B vs 7B — benchmark generali e misure locali

Entrambi i modelli sono *modelli di sola traduzione* (niente chat generale),
addestrati con prompt-template ufficiali Tencent (default / delimitatori /
terminologia — li usiamo tali e quali, vedi `llm.py`). Lingua target
configurabile su 102 lingue, nomi completi nei prompt ("Italian", non "it").

**Benchmark generali (paper Tencent, TransRubric — punteggi più alti =
migliore):** il 7B è nettamente superiore al 1.8B in forma BF16
(aggregato ≈86.1 vs ≈80). La tabella di quantizzazione del paper mostra:
1.8B-Q8 ≈82.1 (entro 0.6 punti dal BF16), 1.8B-Q4_K_M ≈81.2,
7B-BF16 ≈90.6, **7B-IQ2 ≈89.6** (calo ≤1.95 punti dal BF16, concentrato sui
linguaggi a bassa risorsa). Conclusione: il 7B resta avanti di ~7 punti
anche a 2.7 bpw; il Q8_0 è la migliore quantizzazione del 1.8B.

**Misure locali** (RTX 3060 6 GB, `llama-bench` tg64 salvo nota server):

| Modello | Velocità | VRAM | Note |
|---|---|---|---|
| **1.8B Q8_0 ufficiale** | **110 tok/s** | 1.77 GiB | miglior quant del 1.8B; EOS già corretto (120020); prosa/marker/glossario ok |
| 1.8B Q6_K community | 49 tok/s (bench) | 1.37 GiB | sostituito dal Q8_0 ufficiale (più lento in bench e EOS da patchare) |
| **7B IQ2 ufficiale** | 50 tok/s bench; **~19 tok/s** server single-stream (`-c 4096 -np 1`) | ~5.8 GB in server | miglior modello che entra nei 6 GB; prompt-eval 179 tok/s con config leggera |
| 7B Q4_K_M community (i1) | 33 tok/s bench (instabile) | 4.3 GiB file | preferire IQ2 ufficiale su questa GPU |

Correzione storica: le prime misure server del 7B (~2 tok/s) erano un
artefatto di configurazione (2 slot × ctx 8192 → KV oltre la VRAM libera →
spill CPU: prompt-eval a 18 tok/s). Con `-c 4096 -np 1` il prompt-eval sale
a 179 tok/s e la generazione resta ~19 tok/s single-stream (limite di
larghezza di banda/kernel IQ2 per `hunyuan-dense`).

**Default: 7B-IQ2** (`parallel=1`, `context_per_slot=4096`, `workers=1`) —
il modello migliore che entra nei 6 GB (~19 tok/s single-stream, ~1 h/libro).
Se il server non parte (VRAM, file corrotto, build incompatibile) la CLI
ripiega automaticamente su `fallback_model_path` (default nei config di
setup: 1.8B-Q8_0, ~110 tok/s bench, libro ~20 min) e la chiave cache segue
il modello effettivamente usato. Senza config, discovery in `~/llm/models/`
nello stesso ordine. Spot-check qualitativi EN→IT/FR→IT: nessuna differenza
drammatica sui singoli campioni, ma il gap aggregato del paper (~7 punti)
è la misura affidabile.

### Il bug EOS nei GGUF 1.8B (importante!)

Le quantizzazioni community del 1.8B (es. la Q6_K usata nei primi test)
dichiarano `eos_token_id = 3`. L'ufficiale Q8_0 invece ha già il valore
corretto (verificato: 120020) — per questo ora è il default. Il vero
fine-turno è il token `120020` (`<｜hy_place▁holder▁no▁2｜>`), che il modello
emette regolarmente dopo la traduzione — ma llama.cpp non lo riconosce come
fine generazione (warning: *"special_eos_id is not in special_eog_ids"*).
Effetto: traduzione corretta seguita da frasi inventate in loop fino a
`max_tokens` (misurato: 31 s e tonneau di spazzatura per una frase).

Fix: `scripts/patch_eos.py` riscrive i 4 byte di `tokenizer.ggml.eos_token_id`
da 3 a 120020 in una copia del GGUF (`.eosfix.gguf`). Dopo la patch:
stop puliti su tutti i test, `finish_reason=stop`, risposte corte esatte
("Contents" → "Contenuti"). Il client applica comunque stop-string e
`max_tokens ∝ lunghezza sorgente` come rete di sicurezza per endpoint
non patchati.

## Protezione del markup: delimitatori ⟦n⟧

Ogni blocco (paragrafo, titolo, voce di lista…) viene linearizzato sostituendo
ogni elemento inline (`<a>`, `<em>`, `<i>`, `<strong>`, `<small>`, …) e ogni
void (`<br>`, `<img>`) con `⟦n⟧…⟦/n⟧`. È il meccanismo "delimiters" ufficiale
di Hy-MT3, misurato: preservati 4/4 con posizionamento corretto anche quando
l'ordine delle parole cambia ("Hit your mark" → "Colpisci il bersaglio").

Controlli per blocco, con ritentativo (seed diversa):
1. multinsieme dei marker identico sorgente/traduzione,
2. bilanciamento corretto (mai profondità negativa),
3. rapporto di lunghezza sano (0,35–2,0 sui blocchi lunghi).

Se i marker si rompono: fallback che traduce i soli segmenti di testo tenendo
i marker fissi al loro posto (qualità locale inferiore, struttura sempre
intatta) e lo segnala nel report QA (`blocks_fallback`). Blocchi lunghi
(>3000 caratteri) vengono spezzati a fine frase solo a profondità marker 0.

### Span presentazionali e maiuscolo tipografico (caso Brook, misurato)

Nel PDF di Brook la frase d'apertura è `I <span>CAN </span>take any empty
space…` (enfasi tipografica a corpo maggiore). Tre effetti a cascata, tutti
riprodotti e misurati sul modello:

1. marker su un frammento corto/maiuscolo (`⟦1⟧CAN⟦/1⟧`) → il modello lo
   lascia non tradotto (lo tratta da sigla) e coniuga male il resto;
2. con quel marker innesca l'eco delle istruzioni sui delimitatori in tutti
   i tentativi → fallback a segmenti;
3. nel fallback "CAN" tradotto da solo → `PUO'`, e "take" → "Prendi"
   (imperativo, senza il soggetto modale).

Fix in due parti (`epubdoc.py`):

- gli `<span>` puramente presentazionali (niente id/`epub:type`/`lang`) sono
  **trasparenti**: sfondati nel testo in linearizzazione — la frase resta
  contigua e traduciamo col contesto grammaticale — e reinseriti dopo con
  mappa proporzionale sorgente→traduzione sulle parole. Gli elementi
  semantici (`<a>`, `<em>`, `<sup>`…) restano protetti dai marker.
- il **maiuscolo tipografico** viene normalizzato a minuscolo nell'input al
  modello (`normalize_caps_for_mt`, con lista eccezioni per acronimi comuni):
  "I CAN take" → attese instabili ("POTONO/POTOSO/POTOREI"), "I can take" →
  stabile e corretto in tutti i tentativi; gli acronimi veri (BBC/USA) il
  modello li rigenera dal contesto anche minuscoli (misurato).

Risultato sul blocco Brook: *"Posso prendere qualsiasi spazio vuoto e
chiamarlo un palco nudo."* — e i fallback sul campione da 60 blocchi
scendono da 2 a 1.

Residuo noto: se il fallback a segmenti scatta per un frammento semantico
corto (es. `<em>can</em>`), il segmento resta tradotto senza contesto
verbale. Mitigazione futura possibile: tradurre la frase intera "appiattita"
e riallineare i segmenti per proporzione — non necessaria nei campioni
attuali (i marker semantici corti, es. `<i>objective</i>`, si traducono bene).

## Rilevamento lingua e skip same-language

Default cambiato: **target = inglese**. Dopo la normalizzazione la CLI
campiona il testo della spine e rileva la lingua sorgente con un euristico
a parole-funzione (`langdetect.py`, zero dipendenze: en/it/fr/de/es/pt).
Regole:

- sorgente == target → **traduzione saltata**, intermedio copiato byte-identico
  in output, nessun server modello avviato (verificato: Swain en→en);
  `--force-translate` sovrascrive la regola;
- `--from-lang` esplicito ha precedenza; se diverge dal rilevato, warning in log;
- rilevamento impossibile (testo troppo corto/ambiguo/lingua non coperta) →
  si traduce comunque: il falso negativo costa una traduzione in più, un
  falso positivo costerebbe una traduzione saltata per errore.

Collaudo cross-lingua (2026-12-16): *Madame Bovary* in francese (EPUB da
Internet Archive) rilevato `fr` → tradotto in italiano su campione di
40 blocchi (38 tradotti, 0 fallback), epubcheck con l'unico errore
preesistente nella fonte EPUB2 (attributo `prefix` non valido, presente
anche nell'originale — non introdotto dalla pipeline).

## QA finale (sempre, non opzionale)

`run_qa` confronta intermedio e finale e produce `<nome>.qa.md/.json`:

1. **epubcheck** (se Java+jar presenti): validità strutturale.
2. **Link**: ogni `href` interno (file#ancora) risolve a file e `id` esistenti;
   ogni riferimento a immagini/CSS esiste nello ZIP.
3. **Grafica**: hash SHA256 di tutte le immagini — devono essere
   **byte-identiche** tra intermedio e finale (la traduzione non le tocca).
4. **Testo**: conteggi blocchi tradotti/fallback/falliti, parole prima/dopo.

Exit code 2 con `--strict` se ci sono errori (utile in scripting/agenti).

## Copertina: deve restare quella originale (verificato, con bugfix)

- **EPUB in input**: la cover è copiata 1:1 (hash verificato: Swain identico).
- **PDF**: Calibre, senza metadato cover, **generava una copertina decorativa
  dal nome file** (misurato su Brook: template con la parola "brook", diverso
  a ogni run) ignorando l'immagine di pagina 1 — che nel PDF è la copertina
  vera del libro. Fix: `apply_pdf_cover` in `normalize.py` estrae l'immagine
  embedded più grande di pagina 1 via `pdfimages -j` (byte originali, niente
  ri-render) e sostituisce l'entry cover dell'intermedio; se l'intermedio non
  ha cover (Pandoc/OCR), la **aggiunge** (immagine + `cover.xhtml` in spine +
  manifest `cover-image` + guide). Fallback senza JPEG embedded: render di
  pagina 1 con `pdftoppm`. La traduzione non tocca mai la cover (QA hash).

## Motore OCR per PDF scansionati (`pdf_engine = "ocr"`, default `"auto"`)

Con `pdf_engine = "auto"` (default) la CLI classifica prima il PDF **senza
modelli**, da sole evidenze strutturali via poppler (`detect_scanned_pdf` in
`ocr.py`): campiona 4 pagine e combina caratteri di text layer per pagina,
copertura massima da immagine embedded (corretta per i ppi dichiarati) e
font per pagina. Regola: maggioranza di pagine con immagine a pagina intera
(≥85% dell'area) → scansione (vale anche con OCR layer nascosto, es. i PDF
di Internet Archive); testo quasi assente e nessun font → scansione.
Verificato: Brook (born-digital, copertina 0.57 su una pagina) → Calibre;
*Golden Farmer* 1833 (coperture 0.86–1.00) → OCR; pagina06 sintetica
solo-immagine → OCR. Se è scansione ma l'OCR non è configurato, si ripiega
su Calibre con warning esplicito.

Per i PDF solo-immagine (nessun text layer utile) la pipeline aggiunge un
quarto motore, ispirato concettualmente agli stage di pdf2epub-ai (layout →
ordine di lettura → rimozione intestazioni correnti → figure) ma
**implementato da zero**: la licenza PolyForm Noncommercial di quel progetto
vieterebbe di riusarne il codice.

1. **Render**: ogni pagina → PNG a 200 dpi con `pdftoppm` (poppler-utils).
2. **Lettura pagina**: [PaddleOCR-VL-1.8](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF)
   (GGUF ufficiale + `--mmproj`) servito da llama-server come Hy-MT3, prompt
   ufficiale `OCR:`, temperatura 0 → Markdown strutturato della pagina
   (titoli, paragrafi, dialoghi, tabelle). 1,8 GB di pesi, ~4 GB VRAM.
3. **Pulizia**: rimozione di intestazioni correnti ripetute su ≥50% delle
   pagine e numeri di pagina isolati; pagine quasi senza testo conservate
   come immagini intere nell'EPUB.
4. **Assemblaggio**: un unico Markdown → Pandoc → EPUB intermedio, poi la
   pipeline standard (traduzione + QA) senza modifiche.

Collaudo (2026-12-16): *The Golden Farmer* (1833, scansione Internet Archive
a 300 dpi, 54 pagine, layer OCR nascosto illeggibile) → OCR completo in
~4 min (2 slot paralleli), testo quasi perfetto, EPUBCheck OK dopo
traduzione campione in italiano. Velocità ~4–8 s/pagina a 200 dpi.

Figure: le pagine-illustrazione intere sono conservate tali e quali; le
figure *inline* vengono ritagliate senza un nuovo modello — bbox dei
`PictureItem` di layout Docling quando `docling_python` è configurato,
fallback euristico a proiezione d'inchiostro (Pillow, extra `ocr`) —
e inserite nel Markdown al placeholder del VL, prima della caption, o in
fondo alla pagina. Verificato su pagina sintetica testo+grafico: ritaglio
esatto del grafico nell'EPUB, epubcheck OK. Nessun nuovo modello richiesto;
senza Docling l'euristica copre i casi comuni (blocchi densi separati da
bianco), i layout complessi restano il limite noto.

## Limiti noti

- PDF *scansionati* (solo immagine): usare `pdf_engine = "ocr"` (sezione
  sopra); richiede il download dei pesi PaddleOCR-VL e poppler-utils.
- Blocchi "fusi" da Calibre su PDF complessi: la traduzione resta corretta
  ma qualche paragrafo può arrivare spezzato a metà frase (vedi sopra).
- Hy-MT3 è un traduttore, non un revisore: i termini di dominio vanno dati
  via glossario; senza, "slate" diventa "lavagna" (misurato).
