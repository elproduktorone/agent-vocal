"""Écoute : Groq Whisper, avec faster-whisper local en secours.

On garde le service Groq de Pipecat (découpage par la détection de parole,
conversion en WAV, etc.) et on remplace seulement l'appel de transcription :
si Groq échoue (quota 429, panne, délai dépassé, clé invalide), la phrase est
transcrite sur le serveur avec faster-whisper. Après un échec, Groq est mis
de côté quelques minutes puis réessayé.
"""

import asyncio
import io
import time
import wave
from dataclasses import dataclass

import numpy as np
from loguru import logger

from pipecat.services.groq.stt import GroqSTTService

GROQ_TIMEOUT_SECS = 8.0
GROQ_PAUSE_SECS = 180.0

_local_model = None
_local_lock = asyncio.Lock()


@dataclass
class _LocalTranscription:
    text: str


def load_local_model(model_name: str, download_root: str):
    """Charge le modèle faster-whisper une seule fois (au démarrage)."""
    global _local_model
    if _local_model is None:
        from faster_whisper import WhisperModel

        logger.info(f"Chargement de faster-whisper « {model_name} » (CPU, int8)")
        _local_model = WhisperModel(
            model_name, device="cpu", compute_type="int8", download_root=download_root
        )
    return _local_model


def _wav_to_float32(audio: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(audio), "rb") as wav:
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if rate != 16000 and len(samples) > 0:
        # Ré-échantillonnage simple vers 16 kHz (attendu par Whisper).
        duration = len(samples) / rate
        target = np.linspace(0, len(samples) - 1, int(duration * 16000))
        samples = np.interp(target, np.arange(len(samples)), samples).astype(np.float32)
    return samples


class FallbackSTTService(GroqSTTService):
    def __init__(self, *, api_key: str, language: str, local_model: str, whisper_dir: str, **kwargs):
        super().__init__(api_key=api_key or "absente", **kwargs)
        self._has_key = bool(api_key)
        self._lang_code = language
        self._local_model_name = local_model
        self._whisper_dir = whisper_dir
        self._groq_paused_until = 0.0

    async def _transcribe(self, audio: bytes):
        if self._has_key and time.monotonic() >= self._groq_paused_until:
            try:
                return await asyncio.wait_for(super()._transcribe(audio), GROQ_TIMEOUT_SECS)
            except Exception as e:  # noqa: BLE001
                self._groq_paused_until = time.monotonic() + GROQ_PAUSE_SECS
                logger.warning(
                    f"Groq STT indisponible ({type(e).__name__}), "
                    f"bascule sur faster-whisper pendant {int(GROQ_PAUSE_SECS)} s"
                )
        return await self._transcribe_local(audio)

    async def _transcribe_local(self, audio: bytes) -> _LocalTranscription:
        model = load_local_model(self._local_model_name, self._whisper_dir)
        samples = _wav_to_float32(audio)

        def run() -> str:
            segments, _ = model.transcribe(
                samples, language=self._lang_code, beam_size=1, vad_filter=False
            )
            return " ".join(s.text.strip() for s in segments).strip()

        async with _local_lock:
            text = await asyncio.to_thread(run)
        logger.debug("Transcription locale faite")
        return _LocalTranscription(text=text)
