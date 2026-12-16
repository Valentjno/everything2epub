#!/usr/bin/env python3
"""Corregge eos_token_id nel GGUF ufficiale Hy-MT3-1.8B (bug Tencent).

Il GGUF tencent/Hy-MT3-1.8B-GGUF.Q6_K dichiara tokenizer.ggml.eos_token_id=3
(un normale pezzo BPE) invece di 120020 (<｜hy_place▁holder▁no▁2｜>, il vero
fine-turno del modello). Risultato con llama.cpp: il server non si ferma mai
e il modello continua con frasi inventate fino a max_tokens.

Questa patch riscrive SOLO quei 4 byte di metadato in una copia del file
(--in-place per modificarlo sul posto). Per altri GGUF (es. il 7B community,
che ha un tokenizer diverso e si ferma gia' da solo) usa --eos-id <id>:
l'id si ricava lanciando llama-completion con -sp e leggendo il token
speciale subito dopo la traduzione corretta.

Uso:
  python3 scripts/patch_eos.py ~/llm/models/Hy-MT3-1.8B.Q6_K.gguf
  # -> crea Hy-MT3-1.8B.Q6_K.eosfix.gguf
"""

from __future__ import annotations

import argparse
import shutil
import struct
import sys
from pathlib import Path

KNOWN_EOS = {
    "1.8b": 120020,  # <｜hy_place▁holder▁no▁2｜> in tencent/Hy-MT3-1.8B-GGUF
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("gguf")
    ap.add_argument("--eos-id", type=int, default=None, help="id EOS corretto (default: 120020 per Hy-MT3-1.8B)")
    ap.add_argument("--in-place", action="store_true", help="modifica il file originale invece di copiarlo")
    args = ap.parse_args()

    src = Path(args.gguf)
    if not src.is_file():
        print(f"non trovato: {src}", file=sys.stderr)
        return 1
    name = src.name.lower()
    eos_id = args.eos_id
    if eos_id is None:
        for key, val in KNOWN_EOS.items():
            if key in name:
                eos_id = val
                break
    if eos_id is None:
        print("id EOS ignoto per questo file: passa --eos-id (vedi docstring).", file=sys.stderr)
        return 1

    dst = src if args.in_place else src.with_name(src.stem + ".eosfix" + src.suffix)
    if dst.resolve() != src.resolve():
        shutil.copyfile(src, dst)
    key = b"tokenizer.ggml.eos_token_id"
    pattern = struct.pack("<Q", len(key)) + key + struct.pack("<I", 4)  # tipo UINT32
    with open(dst, "r+b") as fh:
        head = fh.read(16 * 1024 * 1024)
        idx = head.find(pattern)
        if idx < 0:
            print("chiave tokenizer.ggml.eos_token_id non trovata nel metadato", file=sys.stderr)
            return 1
        off = idx + len(pattern)
        old = struct.unpack_from("<I", head, off)[0]
        print(f"{dst.name}: eos_token_id {old} -> {eos_id}")
        if old == eos_id:
            print("gia' corretto, nessuna modifica necessaria")
            return 0
        fh.seek(off)
        fh.write(struct.pack("<I", eos_id))
    print(f"fatto: {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
