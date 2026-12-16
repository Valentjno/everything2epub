#!/usr/bin/env bash
# Setup everything2epub su una macchina con GPU NVIDIA (testata su RTX 3060 6GB).
# - crea .venv e installa il pacchetto (solo lxml come dipendenza runtime)
# - scarica Hy-MT3-1.8B Q6_K ufficiale e applica la patch EOS (.eosfix.gguf)
# - verifica pandoc / Calibre / epubcheck / llama-server (solo report)
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
if command -v uv >/dev/null 2>&1; then
  uv venv --python 3.12 .venv
  uv pip install --python .venv/bin/python -e .
else
  "$PY" -m venv .venv
  .venv/bin/pip install -e .
fi
echo "[setup] venv pronta: .venv/bin/python"

MODELS_DIR="${E2E_MODELS_DIR:-$HOME/llm/models}"
mkdir -p "$MODELS_DIR"
if [ ! -f "$MODELS_DIR/Hy-MT3-1.8B.Q6_K.gguf" ]; then
  echo "[setup] scarico Hy-MT3-1.8B Q6_K da huggingface.co/tencent/Hy-MT3-1.8B-GGUF ..."
  # il nome esatto del file Q6_K lo prendiamo dall'API HF (robusto ai cambi di nome)
  FILE="$(curl -fsSL 'https://huggingface.co/api/models/tencent/Hy-MT3-1.8B-GGUF' \
    | .venv/bin/python -c "import sys,json; d=json.load(sys.stdin); print(next(s['rfilename'] for s in d['siblings'] if 'Q6_K' in s['rfilename']))")"
  echo "[setup] file: $FILE"
  curl -L --fail -o "$MODELS_DIR/Hy-MT3-1.8B.Q6_K.gguf" \
    "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/main/$FILE"
fi
if [ ! -f "$MODELS_DIR/Hy-MT3-1.8B.Q6_K.eosfix.gguf" ]; then
  .venv/bin/python scripts/patch_eos.py "$MODELS_DIR/Hy-MT3-1.8B.Q6_K.gguf"
fi

if [ -z "${SKIP_OCR_MODEL:-}" ] && [ ! -f "$MODELS_DIR/paddleocr-vl-1.8/PaddleOCR-VL-1.8-GGUF.gguf" ]; then
  echo "[setup] scarico PaddleOCR-VL-1.8 GGUF ufficiale (motore OCR, ~1.8 GB) ..."
  mkdir -p "$MODELS_DIR/paddleocr-vl-1.8"
  curl -L --fail -o "$MODELS_DIR/paddleocr-vl-1.8/PaddleOCR-VL-1.8-GGUF.gguf" \
    "https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF/resolve/main/PaddleOCR-VL-1.8-GGUF.gguf"
  curl -L --fail -o "$MODELS_DIR/paddleocr-vl-1.8/PaddleOCR-VL-1.8-GGUF-mmproj.gguf" \
    "https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF/resolve/main/PaddleOCR-VL-1.8-GGUF-mmproj.gguf"
fi

echo "[setup] controllo tool esterni:"
for t in pandoc ebook-convert epubcheck java; do
  if command -v "$t" >/dev/null 2>&1; then echo "  OK   $t"; else echo "  MISS $t (vedi README, sezione Tool)"; fi
done
if ls "$HOME"/llm/bin/*/llama-server >/dev/null 2>&1 || command -v llama-server >/dev/null 2>&1; then
  echo "  OK   llama-server"
else
  echo "  MISS llama-server (compila llama.cpp o scarica un build, vedi README)"
fi

cat <<EOF

[setup] fatto. Configura everything2epub.toml:
  cp config.example.toml everything2epub.toml
  # imposta model_path = "$MODELS_DIR/Hy-MT3-1.8B.Q6_K.eosfix.gguf"
Poi:
  .venv/bin/everything2epub mio-libro.pdf --to it
EOF
