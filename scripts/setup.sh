#!/usr/bin/env bash
# Setup everything2epub su una macchina con GPU NVIDIA (testata su RTX 3060 6GB).
# - crea .venv e installa il pacchetto (lxml runtime + pillow per i ritagli OCR)
# - scarica Hy-MT3-1.8B Q8_0 ufficiale (migliore quant del 1.8B; EOS gia' corretto,
#   la patch EOS resta un no-op di sicurezza) e PaddleOCR-VL-1.8 per l'OCR
# - opzionale DOWNLOAD_7B_IQ2=1: scarica anche Hy-MT3-7B IQ2 (profilo qualita')
# - verifica pandoc / Calibre / epubcheck / llama-server (solo report)
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
if command -v uv >/dev/null 2>&1; then
  uv venv --python 3.12 .venv
  uv pip install --python .venv/bin/python -e ".[ocr]"
else
  "$PY" -m venv .venv
  .venv/bin/pip install -e ".[ocr]"
fi
echo "[setup] venv pronta: .venv/bin/python"

MODELS_DIR="${E2E_MODELS_DIR:-$HOME/llm/models}"
mkdir -p "$MODELS_DIR"
MODEL_18="$MODELS_DIR/Hy-MT3-1.8B-Q8_0.gguf"
if [ ! -f "$MODEL_18" ]; then
  echo "[setup] scarico Hy-MT3-1.8B Q8_0 ufficiale (miglior quant 1.8B) ..."
  curl -L --fail -o "$MODEL_18" \
    "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q8_0.gguf"
fi
# EOS: il Q8_0 ufficiale ha gia' eos_token_id corretto (120020); la patch e'
# un no-op sicuro per build community con il bug. Preferisci .eosfix se esiste.
if [ ! -f "$MODEL_18.eosfix" ] && [ ! -f "${MODEL_18%.gguf}.eosfix.gguf" ]; then
  .venv/bin/python scripts/patch_eos.py "$MODEL_18" || true
fi
MODEL_18_HINT="$MODEL_18"
[ -f "${MODEL_18%.gguf}.eosfix.gguf" ] && MODEL_18_HINT="${MODEL_18%.gguf}.eosfix.gguf"

if [ "${DOWNLOAD_7B_IQ2:-}" = "1" ] && [ ! -f "$MODELS_DIR/Hy-MT3-7B-IQ2.gguf" ]; then
  echo "[setup] scarico Hy-MT3-7B IQ2 ufficiale (profilo qualita', ~3.7 GB) ..."
  curl -L --fail -o "$MODELS_DIR/Hy-MT3-7B-IQ2.gguf" \
    "https://huggingface.co/tencent/Hy-MT3-7B-GGUF/resolve/main/Hy-MT3-7B-IQ2.gguf"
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
  # imposta model_path = "$MODEL_18_HINT"
  # profilo qualita' (piu' lento): model_path = "$MODELS_DIR/Hy-MT3-7B-IQ2.gguf"
  #   con parallel=1, context_per_slot=4096, workers=1 (richiede DOWNLOAD_7B_IQ2=1)
Poi:
  .venv/bin/everything2epub mio-libro.pdf   # target default: inglese
EOF
