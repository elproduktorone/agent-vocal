"""Voix : Edge-TTS (voix neurale Microsoft), avec Piper local en secours.

Pipecat n'a pas de service Edge-TTS : on l'ajoute ici. Le MP3 envoyé par
Edge-TTS est décodé au fil de l'eau par ffmpeg en PCM 16 bits mono 24 kHz,
pour que la voix commence le plus tôt possible.

Si Edge-TTS échoue avant d'avoir produit du son (réseau, réponse vide,
service cassé), la phrase est lue par Piper, sur le serveur. Edge-TTS est
alors mis de côté quelques minutes puis réessayé.
"""

import asyncio
import time
from collections.abc import AsyncGenerator, AsyncIterator

from loguru import logger

from pipecat.frames.frames import Frame
from pipecat.services.piper.tts import PiperTTSService

EDGE_SAMPLE_RATE = 24000
EDGE_FIRST_AUDIO_TIMEOUT_SECS = 6.0
EDGE_PAUSE_SECS = 300.0


class EdgeTTSUnavailable(Exception):
    pass


async def edge_pcm_stream(text: str, voice: str, rate: str) -> AsyncIterator[bytes]:
    """Renvoie l'audio Edge-TTS en PCM 16 bits mono 24 kHz, morceau par morceau."""
    import edge_tts

    # Attendre le premier morceau MP3 avant de lancer ffmpeg : si Edge-TTS est
    # en panne, on le sait tout de suite et on peut basculer sur Piper.
    first = None
    try:
        mp3_stream = edge_tts.Communicate(text, voice, rate=rate).stream()
        while first is None:
            chunk = await asyncio.wait_for(mp3_stream.__anext__(), EDGE_FIRST_AUDIO_TIMEOUT_SECS)
            if chunk.get("type") == "audio" and chunk.get("data"):
                first = chunk["data"]
    except StopAsyncIteration:
        raise EdgeTTSUnavailable("réponse vide") from None
    except Exception as e:  # noqa: BLE001
        raise EdgeTTSUnavailable(type(e).__name__) from e

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "mp3", "-i", "pipe:0",
        "-f", "s16le", "-ac", "1", "-ar", str(EDGE_SAMPLE_RATE), "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )

    async def feed():
        try:
            proc.stdin.write(first)
            await proc.stdin.drain()
            async for chunk in mp3_stream:
                if chunk.get("type") == "audio" and chunk.get("data"):
                    proc.stdin.write(chunk["data"])
                    await proc.stdin.drain()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Edge-TTS coupé en cours de phrase ({type(e).__name__})")
        finally:
            try:
                proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass

    feeder = asyncio.create_task(feed())
    try:
        while True:
            pcm = await proc.stdout.read(4800)  # 0,1 s d'audio
            if not pcm:
                break
            yield pcm
    finally:
        if not feeder.done():
            feeder.cancel()
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()


class FallbackTTSService(PiperTTSService):
    """Edge-TTS d'abord, Piper si Edge-TTS ne répond pas."""

    def __init__(self, *, edge_voice: str, edge_rate: str, **kwargs):
        super().__init__(**kwargs)
        self._edge_voice = edge_voice
        self._edge_rate = edge_rate
        self._edge_paused_until = 0.0

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        if time.monotonic() >= self._edge_paused_until:
            stream = edge_pcm_stream(text, self._edge_voice, self._edge_rate)
            try:
                first = await stream.__anext__()
            except Exception as e:  # noqa: BLE001
                self._edge_paused_until = time.monotonic() + EDGE_PAUSE_SECS
                logger.warning(
                    f"Edge-TTS indisponible ({e or type(e).__name__}), "
                    f"voix Piper pendant {int(EDGE_PAUSE_SECS)} s"
                )
            else:
                async def chained():
                    yield first
                    async for pcm in stream:
                        yield pcm

                await self.start_tts_usage_metrics(text)
                try:
                    async for frame in self._stream_audio_frames_from_iterator(
                        chained(), in_sample_rate=EDGE_SAMPLE_RATE, context_id=context_id
                    ):
                        await self.stop_ttfb_metrics()
                        yield frame
                finally:
                    await stream.aclose()
                    await self.stop_ttfb_metrics()
                return

        async for frame in super().run_tts(text, context_id):
            yield frame
