"""Cache persistente delle traduzioni (JSONL append-only).

Chiave: hash di (testo sorgente + lingua target + modello + versione prompt).
Serve per riprendere un libro interrotto senza ritradurre i blocchi gia' fatti
e per riusare glossari frequenti (es. "Contents" -> "Contenuti").
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

PROMPT_VERSION = "v4"  # v4: invalida i blocchi con leak da prompt (Brook)


def cache_key(text: str, target_lang: str, model_tag: str) -> str:
    h = hashlib.sha256()
    h.update(PROMPT_VERSION.encode())
    h.update(b"\0")
    h.update(target_lang.encode())
    h.update(b"\0")
    h.update(model_tag.encode())
    h.update(b"\0")
    h.update(text.encode("utf-8"))
    return h.hexdigest()


class TranslationCache:
    def __init__(self, cache_dir: str | Path | None):
        self.dir = Path(cache_dir) if cache_dir else None
        self.path = self.dir / "translations.jsonl" if self.dir else None
        self._data: dict[str, str] = {}
        self._lock = threading.Lock()
        if self.path and self.path.is_file():
            for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if rec.get("k") and rec.get("v"):
                    self._data[rec["k"]] = rec["v"]

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._data.get(key)

    def put(self, key: str, value: str) -> None:
        if not value:
            return
        with self._lock:
            if key in self._data:
                return
            self._data[key] = value
            if self.path:
                self.dir.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"k": key, "v": value}, ensure_ascii=False) + "\n")

    def __len__(self) -> int:
        return len(self._data)
