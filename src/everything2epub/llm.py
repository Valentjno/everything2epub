"""Client per il modello di traduzione locale (Hy-MT3 via llama.cpp).

Prompt ufficiali dalla scheda del modello Tencent (Hy-MT3-1.8B-GGUF):
default, delimitatori (per proteggere il markup) e terminologia (glossario).

Nota EOS: il GGUF ufficiale 1.8B ha eos_token_id=3 (sbagliato), quindi il
server non si ferma mai. Usare la copia corretta con scripts/patch_eos.py;
qui in piu' applichiamo stop-string e pulizia anti-spazzatura come rete di
sicurezza per endpoint non patchati.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .config import Settings

# Codici -> nome completo in inglese (i prompt Tencent vogliono i nomi pieni).
LANG_NAMES = {
    "it": "Italian", "en": "English", "fr": "French", "de": "German",
    "es": "Spanish", "pt": "Portuguese", "pl": "Polish", "nl": "Dutch",
    "ru": "Russian", "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
    "tr": "Turkish", "ar": "Arabic", "hi": "Hindi", "sv": "Swedish",
    "da": "Danish", "nb": "Norwegian", "fi": "Finnish", "cs": "Czech",
    "el": "Greek", "ro": "Romanian", "hu": "Hungarian", "uk": "Ukrainian",
    "he": "Hebrew", "id": "Indonesian", "vi": "Vietnamese", "th": "Thai",
}

# Token speciali noti che possono filtrare nella risposta se non rimossi.
_SPECIAL_LEAKS = [
    "<｜hy_place▁holder▁no▁2｜>", "<|eos|>", "<｜hy_Assistant｜>",
    "<｜hy_User｜>", "<｜hy_place▁holder▁no▁3｜>",
]
_META_CUTS = [
    "\n**Translation", "**Translation Requirements", "**Translation of",
    "\n---\n", "\n**Explanation", "\n**Final Translation",
    "\n**Verification", "I am ready to begin.",
]


class TranslationError(RuntimeError):
    pass


def language_name(code_or_name: str) -> str:
    code = (code_or_name or "").strip().lower()
    if code in LANG_NAMES:
        return LANG_NAMES[code]
    return code_or_name.strip().title() if code_or_name else "Italian"


def language_code(code_or_name: str) -> str:
    name = (code_or_name or "").strip().lower()
    for code, full in LANG_NAMES.items():
        if full.lower() == name:
            return code
    return name[:2] if name else "en"


# Frasi che tradiscono l'eco delle istruzioni del prompt dentro l'output.
# Misurato su Brook: "Devi **mantenere esattamente lo stesso numero di
# delimitatori nella traduzione. Non omettere…**" in mezzo a un paragrafo.
_LEAK_PATTERNS = [
    "delimit",
    "exact same number of",
    "only output the translated result",
    "retain the exact",
    "mantenere esattamente",
    "non omettere, non",
    "strictly do not omit",
]


def has_instruction_leak(text: str) -> bool:
    low = (text or "").lower()
    return any(p in low for p in _LEAK_PATTERNS)


def cleanup_output(raw: str) -> str:
    """Taglia code di spazzatura tipiche dei modelli MT senza EOS affidabile."""
    text = raw or ""
    for leak in _SPECIAL_LEAKS:
        idx = text.find(leak)
        if idx >= 0:
            text = text[:idx]
    cut = len(text)
    for pat in _META_CUTS:
        idx = text.find(pat)
        if idx >= 0:
            cut = min(cut, idx)
    text = text[:cut]
    return text.strip().strip('"').strip()


class Glossary:
    """Glossario riga-per-riga: 'termine = traduzione' (accetta anche ->)."""

    def __init__(self, path: str | Path | None = None):
        self.entries: dict[str, str] = {}
        if path and Path(path).is_file():
            for line in Path(path).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                sep = "=" if "=" in line else ("->" if "->" in line else None)
                if not sep:
                    continue
                src, dst = line.split(sep, 1)
                if src.strip():
                    self.entries[src.strip().lower()] = dst.strip()

    def prompt_for(self, text: str, limit: int = 12) -> str:
        if not self.entries:
            return ""
        low = text.lower()
        hits = [(s, t) for s, t in self.entries.items() if s in low][:limit]
        if not hits:
            return ""
        lines = "\n".join(f"{s} translates to {t}" for s, t in hits)
        return f"Reference the following translations:\n{lines}\n\n"


def _is_local_endpoint(endpoint: str) -> bool:
    """True se l'hostname e' locale/privato (llama.cpp, LM Studio, Ollama...)."""
    host = (urlparse(endpoint).hostname or "").lower()
    if host in ("localhost", "::1") or host.endswith(".local") or "." not in host:
        return True
    parts = host.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        a, b = int(parts[0]), int(parts[1])
        return a in (10, 127) or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31)
    return False


class Translator:
    """Traduce blocchi di testo via API OpenAI-compatible (chat completions).

    Flavor ``llamacpp`` (default per endpoint locali): invia anche i parametri
    specifici di llama.cpp (`top_k`, `repeat_penalty`) e non richiede chiave.
    Flavor ``openai`` (endpoint remoti/cloud): niente parametri non standard,
    `Authorization: Bearer <api_key>` se impostata, campo `model` se impostato.
    Con ``endpoint_flavor="auto"`` la scelta segue la localita' dell'host.
    """

    def __init__(
        self,
        endpoint: str,
        settings: Settings,
        glossary: Glossary | None = None,
        timeout: float = 600.0,
    ):
        self.endpoint = endpoint.rstrip("/")
        if not self.endpoint.endswith("/v1"):
            self.endpoint += "/v1"
        self.url = self.endpoint + "/chat/completions"
        self.s = settings
        self.glossary = glossary or Glossary()
        self.timeout = timeout
        self.target_name = language_name(settings.target_language)
        flavor = (settings.endpoint_flavor or "auto").lower()
        if flavor == "auto":
            flavor = "llamacpp" if _is_local_endpoint(endpoint) else "openai"
        self.flavor = flavor

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.s.api_key:
            headers["Authorization"] = f"Bearer {self.s.api_key}"
        return headers

    def _build_body(self, prompt: str, text_len: int, seed: int) -> dict:
        # max_tokens proporzionale: con EOS sano il modello si ferma da solo;
        # questo tetto evita comunque code infinite su GGUF non patchati.
        max_tokens = int(min(self.s.max_output_tokens, text_len * 0.75 + 96))
        body: dict = {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self.s.temperature,
            "top_p": self.s.top_p,
            "max_tokens": max_tokens,
            "seed": seed,
            "stop": ["\n\n\n"],
        }
        if self.flavor == "llamacpp":
            body["top_k"] = self.s.top_k
            body["repeat_penalty"] = self.s.repeat_penalty
        if self.s.model_name:
            body["model"] = self.s.model_name
        return body

    # -- prompt ufficiali Tencent -------------------------------------------------
    def _prompt(self, text: str, delimiters: bool, use_glossary: bool = True) -> str:
        gloss = self.glossary.prompt_for(text) if use_glossary else ""
        if delimiters:
            head = (
                "Please accurately translate the following text into "
                f"{self.target_name}.\n"
                "You must **retain the exact same number of delimiters in the "
                "translation. Strictly do not omit, escape, or translate these "
                "symbols, and pay close attention to their placement**.\n\n"
            )
            return gloss + head + text
        return (
            gloss
            + f"Translate the following text into {self.target_name}. Note that "
            "you should **only output the translated result without any "
            f"explanation**:\n\n{text}"
        )

    def _request(self, prompt: str, text_len: int, seed: int) -> str:
        body = self._build_body(prompt, text_len, seed)
        req = urllib.request.Request(
            self.url,
            json.dumps(body).encode("utf-8"),
            self._headers(),
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.load(resp)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise TranslationError(f"llama.cpp non raggiungibile ({self.url}): {exc}") from exc
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise TranslationError(f"risposta inattesa dal server: {str(data)[:400]}") from exc
        return content or ""

    def translate(self, text: str, delimiters: bool = False, attempt: int = 0) -> str:
        """Traduce un blocco di testo con il template ufficiale Tencent.

        Parameters
        ----------
        text : str
            Testo sorgente (eventualmente con delimitatori `⟦n⟧`).
        delimiters : bool, default False
            Se True usa il template "delimiters" (conserva i marcatori);
            altrimenti il template default. Il glossario viene allegato
            solo se il testo contiene termini noti.
        attempt : int, default 0
            Indice di ritentativo: varia il seed per ottenere una nuova
            generazione dal modello.

        Returns
        -------
        str
            Traduzione ripulita (eventuali code meta-verbali tagliate).

        Raises
        ------
        TranslationError
            Se il server non risponde o la risposta non e' utilizzabile.
        """
        text = text.strip()
        if not text:
            return ""
        seed = (int(hashlib.sha256(text.encode()).hexdigest()[:8], 16) + attempt * 7919) % 2_000_000_000
        raw = self._request(self._prompt(text, delimiters), len(text), seed)
        return cleanup_output(raw)

    def ping(self) -> bool:
        try:
            req = urllib.request.Request(
                self.endpoint + "/models", headers=self._headers()
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status == 200
        except Exception:
            return False


# ---------------------------------------------------------------------------
# Gestione del server llama.cpp locale
# ---------------------------------------------------------------------------


class ServerHandle:
    def __init__(
        self,
        proc: subprocess.Popen | None,
        endpoint: str,
        model_name: str = "",
    ):
        self.proc = proc
        self.endpoint = endpoint
        # nome file del modello effettivamente servito (per la cache chiavi)
        self.model_name = model_name

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def _health_ok(endpoint: str) -> bool:
    try:
        with urllib.request.urlopen(endpoint.rstrip("/") + "/health", timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False


def find_llama_server(settings: Settings) -> str:
    if settings.llama_server:
        return str(Path(settings.llama_server).expanduser())
    found = shutil.which("llama-server")
    if found:
        return found
    candidates = sorted(glob.glob(str(Path.home() / "llm/bin/*/llama-server")))
    if candidates:
        return candidates[-1]
    return shutil.which("llama.cpp") or "llama-server"


def _free_port(preferred: int) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 50)):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise TranslationError("nessuna porta libera per llama-server")


def ensure_server(settings: Settings, log=print) -> ServerHandle:
    """Usa un endpoint esistente, oppure avvia llama-server dal GGUF.

    Parameters
    ----------
    settings : Settings
        Configurazione (endpoint oppure model_path/porta/slot).
    log : callable, default print
        Callback di logging.

    Returns
    -------
    ServerHandle
        Handle con endpoint ``/v1`` pronto; ``stop()`` termina il processo
        solo se lo ha avviato questa funzione.

    Raises
    ------
    TranslationError
        Se manca la configurazione del modello, l'endpoint dichiarato non
        risponde, o il server avviato non diventa sano entro 300 s.
    """
    if settings.endpoint:
        ep = settings.endpoint.rstrip("/")
        if not ep.endswith("/v1"):
            ep += "/v1"
        if _health_ok(ep.removesuffix("/v1")) or Translator(ep, settings).ping():
            log(f"[model] endpoint esistente: {ep}")
            return ServerHandle(None, ep, model_name=settings.model_tag)
        raise TranslationError(
            f"endpoint {ep} non raggiungibile: avvia llama-server oppure "
            "imposta model_path in config."
        )
    candidates = model_candidates(settings)
    existing = [c for c in candidates if c.is_file()]
    if not candidates:
        raise TranslationError(
            "Serve un modello: imposta model_path (GGUF) o endpoint in "
            "everything2epub.toml / config.example.toml."
        )
    if not existing:
        raise TranslationError(
            "Nessun GGUF trovato tra i configurati: "
            + ", ".join(str(c) for c in candidates)
            + " (lancialo con ./scripts/setup.sh per scaricarli)"
        )
    errors: list[str] = []
    for model in existing:
        try:
            return _launch_llama_server(settings, model, log=log)
        except TranslationError as exc:
            errors.append(f"{model.name}: {exc}")
            if len(existing) > 1:
                log(f"[model] avvio fallito con {model.name} ({exc}); ripiego sul modello successivo")
    raise TranslationError("Tutti i modelli configurati sono falliti: " + " | ".join(errors))


def model_candidates(settings: Settings) -> list[Path]:
    """Catena di modelli da provare, in ordine: primario, fallback, discovery.

    Parameters
    ----------
    settings : Settings
        Configurazione con eventuali `model_path` / `fallback_model_path`.

    Returns
    -------
    list of Path
        Se `model_path` o `fallback_model_path` sono impostati: quelli (in
        quest'ordine). Altrimenti discovery in `~/llm/models/` preferendo il
        migliore che entra in 6 GB: 7B-IQ2, poi 1.8B-Q8_0, poi Q6_K eosfix.
    """
    configured: list[Path] = []
    for raw in (settings.model_path, settings.fallback_model_path):
        if raw:
            configured.append(Path(raw).expanduser())
    if configured:
        return configured
    base = Path.home() / "llm" / "models"
    discovered = [
        base / "Hy-MT3-7B-IQ2.gguf",
        base / "Hy-MT3-1.8B-Q8_0.gguf",
        base / "Hy-MT3-1.8B.Q6_K.eosfix.gguf",
        base / "Hy-MT3-1.8B.Q6_K.gguf",
    ]
    return [p for p in discovered if p.is_file()]


def _launch_llama_server(settings: Settings, model: Path, log=print) -> ServerHandle:
    """Avvia llama-server per un singolo GGUF; solleva se non diventa sano."""
    binary = find_llama_server(settings)
    port = _free_port(settings.port)
    endpoint = f"http://127.0.0.1:{port}/v1"
    ctx = settings.context_per_slot * max(1, settings.parallel)
    cmd = [
        binary, "-m", str(model),
        "-ngl", "99",
        "-c", str(ctx),
        "-np", str(settings.parallel),
        "--jinja",
        "--host", "127.0.0.1", "--port", str(port),
        "--temp", str(settings.temperature),
        "--top-p", str(settings.top_p),
        "--top-k", str(settings.top_k),
        "--repeat-penalty", str(settings.repeat_penalty),
    ]
    log(f"[model] avvio llama-server: {model.name} su {endpoint} (slot={settings.parallel}, ctx/slot={settings.context_per_slot})")
    log_path = Path("llama-server.log")
    log_fh = open(log_path, "ab")
    proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT)
    deadline = time.time() + 300
    while time.time() < deadline:
        if proc.poll() is not None:
            log_fh.close()
            raise TranslationError(
                f"llama-server terminato subito (vedi {log_path}). "
                f"Comando: {' '.join(cmd)}"
            )
        if _health_ok(endpoint.removesuffix("/v1")):
            return ServerHandle(proc, endpoint, model_name=model.name)
        time.sleep(1.5)
    raise TranslationError(f"llama-server non pronto entro 300s (vedi {log_path})")
