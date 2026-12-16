# everything2epub

**Qualsiasi documento → EPUB pulito e tradotto, 100% in locale.**

Converte PDF, EPUB, DOCX, Markdown, HTML e TXT in EPUB 3 ben formato e — se
vuoi — lo traduce nella lingua che scegli (default: italiano) con un modello
di traduzione locale (**Hy-MT3** di Tencent via llama.cpp), senza API esterne,
senza cloud, senza costi. Poi **controlla il risultato**: epubcheck, tutti i
link interni e le ancore, e che le immagini siano byte-identiche all'originale.

Pensato per girare con agenti da terminale (OpenCode, Claude Code, Codex…):
una configurazione sola in `everything2epub.toml`, un comando solo da lanciare.

```bash
everything2epub libro.pdf                      # -> libro.it.epub
everything2epub libro.docx --to en             # -> libro.en.epub
everything2epub libro.epub --no-translate      # solo conversione pulita
everything2epub libro.epub --check-only        # solo controllo QA
```

## Come funziona (in breve)

```
input (pdf/docx/epub/md/html/txt/…)
   │  1. NORMALIZZA con il miglior tool per formato — MAI passando per il PDF
   │     epub→copia · docx/md/html→Pandoc · pdf→Calibre (o Docling) · altro→Calibre
   ▼
EPUB intermedio (lingua originale, grafica e link intatti)
   │  2. TRADUCI a blocchi: testo dei paragrafi/titoli con markup inline
   │     protetto da delimitatori ⟦n⟧…⟦/n⟧ (link, corsivi, note intatti),
   │     glossario opzionale, cache per riprendere gli interrotti
   ▼
   │  3. RICOSTRUISCI: riscrive solo i testi tradotti; immagini/font/CSS
   │     restano byte-identici, id e link non vengono toccati
   ▼
EPUB finale
   │  4. VERIFICA: epubcheck + link/ancore + hash immagini + report QA (.md/.json)
   ▼
libro.it.epub  +  libro.it.qa.md
```

Dettagli, motivazioni e misure reali (Pandoc vs Calibre vs Docling, 1.8B vs 7B,
bug EOS del GGUF) in **[docs/PIPELINE.md](docs/PIPELINE.md)**.

## Installazione

Prerequisiti: Python 3.11+, una GPU NVIDIA per il modello
(testato su **RTX 3060 Laptop 6 GB**), [llama.cpp](https://github.com/ggml-org/llama.cpp)
(build con CUDA), e per i tool esterni vedi sotto.

```bash
git clone <questo-repo> && cd everything2epub
./scripts/setup.sh            # venv + download modello Q6_K + patch EOS
cp config.example.toml everything2epub.toml   # e regola model_path
```

Tool esterni (la pipeline li *chiama*, non li reimplementa — codice nostro minimo):

| Tool | Serve per | Installazione tipica |
|---|---|---|
| **Pandoc** | DOCX/MD/HTML/TXT → EPUB | `sudo apt install pandoc` |
| **Calibre** (`ebook-convert`) | PDF e formati vari → EPUB | https://calibre-ebook.com/download |
| **Docling** (opzionale) | PDF con struttura migliore | venv dedicato, imposta `docling_python` |
| **epubcheck + Java** (opzionale) | validazione finale | https://github.com/w3c/epubcheck |

Il modello è Hy-MT3-1.8B in GGUF **Q6_K** (1,4 GB) da
[huggingface.co/tencent/Hy-MT3-1.8B-GGUF](https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF),
con la **patch EOS** di `scripts/patch_eos.py` (senza, il server non si ferma
mai: vedi docs/PIPELINE.md § "il bug EOS"). In alternativa il 7B Q4_K_M
community è configurabile ma, misurato sulla 3060 6GB, è ~50× più lento
(~2 tok/s contro ~100 tok/s): il default sensato resta il 1.8B.

## Uso

```bash
# libro completo, tradotto in italiano (default)
everything2epub "The Empty Space (1995).pdf"

# lingua sorgente/destinazione a piacere (102 lingue supportate da Hy-MT3)
everything2epub libro.docx --from-lang en --to fr

# termini fissi di dominio (teatro, medicina, legale…)
everything2epub libro.epub --glossary glossary.txt

# prova rapida sui primi capitoli/blocchi (utile per tarare glossario e prompt)
everything2epub libro.pdf --max-chapters 2
everything2epub libro.pdf --max-blocks 50

# solo controllo qualità di un EPUB gia' esistente
everything2epub libro.it.epub --check-only
```

Se un libro si interrompe, rilancia lo stesso comando: la cache in
`.cache/translation` (chiavi: testo+lingua+modello) rende la ripresa quasi
gratuita. L'output finale è accompagnato da `<nome>.qa.md` con esiti di
epubcheck, link rotti (se ce ne sono), conteggio immagini e blocchi tradotti.

### Configurazione

`everything2epub.toml` (vedi `config.example.toml`): lingua target, percorso
del GGUF **oppure** endpoint di un llama-server già attivo, porta/slot del
server, glossario, motore PDF (`calibre`|`docling`), percorsi dei tool.
Ogni chiave è sovrascrivibile da CLI (`--to`, `--model-path`, `--endpoint`, …)
e da variabili `E2E_*` (es. `E2E_MODEL_PATH`). Con OpenCode/Claude Code basta
dire all'agente: *"traduci X in italiano con everything2epub"* — la config è già lì.

## Cosa NON fa (per ora)

- **PDF scansionati/immagine**: nessun OCR (Docling può abilitarlo; per OCR+LLM
  vision esiste `tajirhas9/pdf2epub-ai`, da cui questo progetto prende spunto
  per la QA a pagine ma non il codice — licenza PolyForm Noncommercial).
- **Libri a layout fisso** (fumetti, album illustrati): la traduzione a blocchi
  è pensata per testi rifluibili (reflowable).
- Non modifica mai le immagini: se vuoi ritagliarle/migliorare la qualità
  rispetto al PDF sorgente, è il motore di normalizzazione (Calibre/Docling)
  a doverlo fare a monte.

## Sviluppo

```bash
.venv/bin/python -m pytest      # test di round-trip markup + EPUB sintetico
```

Dipendenza runtime: solo `lxml`. Tutto il resto è riuso di tool esterni.

---
Repo privata per uso personale. I libri convertiti/tradotti non vanno mai
committati (vedi `.gitignore`).
