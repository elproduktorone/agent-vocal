"""Construction et lancement du pipeline vocal (Pipecat)."""

import asyncio
import time

from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame, ManuallySwitchServiceFrame, TTSSpeakFrame
from pipecat.pipeline.llm_switcher import LLMSwitcher
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from app import config
from app.services.fallback_stt import FallbackSTTService
from app.services.fallback_tts import FallbackTTSService
from app.services.llm_failover import ContextTrimmer, FailoverOnAnyError, build_llms

GREETING = "Bonjour, je t'écoute."
LIMITED_MESSAGE = "Je suis momentanément limité. Réessaie dans une minute."
RETURN_TO_PRIMARY_SECS = 300
RETRY_WINDOW_SECS = 15


def _language() -> Language:
    try:
        return Language(config.STT_LANGUAGE)
    except ValueError:
        return Language.FR


def _cascade(transport, context):
    from pipecat.services.groq.stt import GroqSTTService

    stt = FallbackSTTService(
        api_key=config.GROQ_API_KEY,
        language=config.STT_LANGUAGE,
        local_model=config.LOCAL_WHISPER_MODEL,
        whisper_dir=config.WHISPER_DIR,
        settings=GroqSTTService.Settings(model=config.GROQ_STT_MODEL, language=_language()),
    )

    from pathlib import Path

    tts = FallbackTTSService(
        edge_voice=config.EDGE_TTS_VOICE,
        edge_rate=config.EDGE_TTS_RATE,
        download_dir=Path(config.PIPER_DIR),
        settings=FallbackTTSService.Settings(voice=config.PIPER_VOICE),
    )

    llms = build_llms()
    llm = LLMSwitcher(llms=llms, strategy_type=FailoverOnAnyError)

    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context, user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer())
    )

    pipeline = Pipeline(
        [
            transport.input(),
            stt,
            user_aggregator,
            ContextTrimmer(config.MAX_HISTORY_MESSAGES),
            llm,
            tts,
            transport.output(),
            assistant_aggregator,
        ]
    )
    return pipeline, llm, llms


def _gemini_live(transport, context):
    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

    llm = GeminiLiveLLMService(
        api_key=config.GOOGLE_API_KEY,
        settings=GeminiLiveLLMService.Settings(
            model=config.GEMINI_LIVE_MODEL,
            voice=config.GEMINI_LIVE_VOICE,
            language=Language.FR_FR,
            system_instruction=config.SYSTEM_PROMPT,
        ),
    )
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(context)
    pipeline = Pipeline(
        [transport.input(), user_aggregator, llm, transport.output(), assistant_aggregator]
    )
    return pipeline


async def run_bot(webrtc_connection: SmallWebRTCConnection):
    transport = SmallWebRTCTransport(
        webrtc_connection=webrtc_connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    context = LLMContext()

    live = config.PIPELINE_MODE == "gemini_live"
    switcher = None
    llms = []
    if live:
        if not config.GOOGLE_API_KEY:
            raise RuntimeError("Le mode gemini_live demande GOOGLE_API_KEY")
        pipeline = _gemini_live(transport, context)
        logger.info("Mode Gemini Live")
    else:
        pipeline, switcher, llms = _cascade(transport, context)
        logger.info("Mode cascade (écoute, cerveau, voix)")

    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=True),
        processor_unusable_policy=ProcessorUnusablePolicy.CONTINUE,
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    if switcher is not None:
        state = {"last_retry": 0.0, "return_task": None}
        primary = llms[0]

        async def back_to_primary():
            await asyncio.sleep(RETURN_TO_PRIMARY_SECS)
            logger.info("Retour au LLM principal")
            await worker.queue_frames([ManuallySwitchServiceFrame(service=primary)])

        @switcher.strategy.event_handler("on_service_switched")
        async def on_switched(strategy, service):
            if service is primary:
                return
            now = time.monotonic()
            if now - state["last_retry"] > RETRY_WINDOW_SECS:
                state["last_retry"] = now
                await worker.queue_frames([LLMRunFrame()])
            else:
                await worker.queue_frames([TTSSpeakFrame(LIMITED_MESSAGE)])
            if state["return_task"] is None or state["return_task"].done():
                state["return_task"] = asyncio.create_task(back_to_primary())

    async def session_limit():
        await asyncio.sleep(config.SESSION_MAX_MINUTES * 60)
        logger.info("Durée maximale de session atteinte")
        await runner.cancel()

    limit_task = None

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        nonlocal limit_task
        logger.info("Navigateur connecté")
        limit_task = asyncio.create_task(session_limit())
        if live:
            context.add_message(
                {"role": "developer", "content": "Salue la personne en une phrase courte."}
            )
            await worker.queue_frames([LLMRunFrame()])
        else:
            await worker.queue_frames([TTSSpeakFrame(GREETING)])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Navigateur déconnecté")
        await runner.cancel()

    try:
        await runner.run()
    finally:
        if limit_task:
            limit_task.cancel()
