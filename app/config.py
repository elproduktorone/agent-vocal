"""Réglages lus dans les variables d'environnement (saisies dans Coolify).

Aucune valeur secrète n'est écrite ici : seulement des noms de variables
et des valeurs par défaut sans danger.
"""

import os


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return value.strip() if value else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


# --- Accès ---
ACCESS_TOKEN = _env("ACCESS_TOKEN")

# --- Clés des services (jamais affichées dans les logs) ---
GROQ_API_KEY = _env("GROQ_API_KEY")
GOOGLE_API_KEY = _env("GOOGLE_API_KEY")

# --- Mode du pipeline ---
PIPELINE_MODE = _env("PIPELINE_MODE", "cascade").lower()  # cascade | gemini_live

# --- Cerveau (LLM) ---
LLM_PROVIDER = _env("LLM_PROVIDER", "groq").lower()  # groq | gemini | openai_compatible
LLM_MODEL = _env("LLM_MODEL")  # vide = modèle par défaut du fournisseur choisi
GROQ_LLM_MODEL = _env("GROQ_LLM_MODEL", "openai/gpt-oss-120b")
GEMINI_LLM_MODEL = _env("GEMINI_LLM_MODEL", "gemini-3.5-flash")
OPENAI_COMPAT_BASE_URL = _env("OPENAI_COMPAT_BASE_URL")
OPENAI_COMPAT_API_KEY = _env("OPENAI_COMPAT_API_KEY")
OPENAI_COMPAT_MODEL = _env("OPENAI_COMPAT_MODEL")
MAX_HISTORY_MESSAGES = _env_int("MAX_HISTORY_MESSAGES", 20)

# --- Écoute (STT) ---
STT_LANGUAGE = _env("STT_LANGUAGE", "fr")
GROQ_STT_MODEL = _env("GROQ_STT_MODEL", "whisper-large-v3-turbo")
LOCAL_WHISPER_MODEL = _env("LOCAL_WHISPER_MODEL", "small")

# --- Voix (TTS) ---
EDGE_TTS_VOICE = _env("EDGE_TTS_VOICE", "fr-FR-RemyMultilingualNeural")
EDGE_TTS_RATE = _env("EDGE_TTS_RATE", "+0%")
PIPER_VOICE = _env("PIPER_VOICE", "fr_FR-tom-medium")
PIPER_DIR = _env("PIPER_DIR", "/models/piper")
WHISPER_DIR = _env("WHISPER_DIR", "/models/whisper")

# --- Gemini Live ---
GEMINI_LIVE_MODEL = _env("GEMINI_LIVE_MODEL", "gemini-3.1-flash-live-preview")
GEMINI_LIVE_VOICE = _env("GEMINI_LIVE_VOICE", "Charon")  # voix d'homme

# --- Session ---
SESSION_MAX_MINUTES = _env_int("SESSION_MAX_MINUTES", 30)

# --- WebRTC sur le VPS ---
# Adresse IP publique du serveur, annoncée au navigateur.
WEBRTC_PUBLIC_IP = _env("WEBRTC_PUBLIC_IP")
# Plage de ports UDP ouverte dans Coolify (ex. 40000-40009).
WEBRTC_UDP_PORTS = _env("WEBRTC_UDP_PORTS", "40000-40009")

DEFAULT_SYSTEM_PROMPT = (
    "Tu es un assistant vocal francophone, chaleureux et direct. "
    "Tu parles avec la personne à voix haute : réponds toujours en français, "
    "en 2 ou 3 phrases courtes et naturelles, comme à l'oral. "
    "N'utilise jamais de listes, de titres, de markdown, d'emojis ni de symboles. "
    "Écris les nombres et les sigles comme on les prononce. "
    "Si tu ne sais pas, dis-le simplement."
)
SYSTEM_PROMPT = _env("SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT)


def parse_port_range(value: str) -> list[int]:
    """Transforme « 40000-40009 » en liste de ports."""
    try:
        if "-" in value:
            start, end = (int(p) for p in value.split("-", 1))
        else:
            start = end = int(value)
    except ValueError:
        return []
    if start < 1 or end > 65535 or end < start:
        return []
    return list(range(start, end + 1))
