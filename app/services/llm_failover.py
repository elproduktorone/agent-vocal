"""Cerveau : choix du fournisseur et bascule automatique en cas d'erreur.

Ordre : le fournisseur choisi (LLM_PROVIDER), puis Groq, puis Gemini, puis
le proxy (seulement ceux qui sont configurés). Si le fournisseur actif renvoie une erreur
(quota 429, panne, clé refusée...), on passe au suivant et on relance la
réponse. Au bout de quelques minutes, on revient au fournisseur choisi.
"""

from loguru import logger

from pipecat.frames.frames import ErrorFrame, LLMContextFrame
from pipecat.pipeline.service_switcher import ServiceSwitcherStrategyManual
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.utils.errors import ErrorCategory

from app import config

IGNORED_CATEGORIES = {ErrorCategory.APPLICATION, ErrorCategory.CONTENT_FILTERED}


class FailoverOnAnyError(ServiceSwitcherStrategyManual):
    """Passe au service suivant dès que le service actif signale une erreur."""

    async def handle_error(self, error: ErrorFrame):
        if getattr(error, "category", None) in IGNORED_CATEGORIES:
            return None
        failed = error.processor or self._active_service
        if failed is not self._active_service and failed not in self._services:
            return None
        logger.warning(f"LLM {self._active_service.name} en erreur, bascule sur le suivant")
        idx = self._services.index(self._active_service)
        for offset in range(1, len(self._services)):
            candidate = self._services[(idx + offset) % len(self._services)]
            if candidate.is_usable:
                return await self._set_active_if_available(candidate)
        return None


class ContextTrimmer(FrameProcessor):
    """Garde seulement les derniers messages, pour rester sous les quotas."""

    def __init__(self, max_messages: int):
        super().__init__()
        self._max = max(4, max_messages)

    async def process_frame(self, frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            messages = frame.context.get_messages()
            if len(messages) > self._max:
                kept = messages[-self._max:]
                # Commencer sur un message de la personne, pas au milieu d'un échange.
                while kept and isinstance(kept[0], dict) and kept[0].get("role") not in ("user",):
                    kept = kept[1:]
                if kept:
                    frame.context.set_messages(kept)
        await self.push_frame(frame, direction)


def _groq(model: str | None):
    from pipecat.services.groq.llm import GroqLLMService

    model = model or config.GROQ_LLM_MODEL
    extra = {"reasoning_effort": "low"} if model.startswith("openai/gpt-oss") else {}
    return GroqLLMService(
        api_key=config.GROQ_API_KEY,
        settings=GroqLLMService.Settings(
            model=model, system_instruction=config.SYSTEM_PROMPT, extra=extra
        ),
    )


def _gemini(model: str | None):
    from pipecat.services.google.llm import GoogleLLMService

    return GoogleLLMService(
        api_key=config.GOOGLE_API_KEY,
        settings=GoogleLLMService.Settings(
            model=model or config.GEMINI_LLM_MODEL, system_instruction=config.SYSTEM_PROMPT
        ),
    )


def _openai_compatible(model: str | None):
    from pipecat.services.openai.llm import OpenAILLMService

    return OpenAILLMService(
        api_key=config.OPENAI_COMPAT_API_KEY or "sans-cle",
        base_url=config.OPENAI_COMPAT_BASE_URL,
        settings=OpenAILLMService.Settings(
            model=model or config.OPENAI_COMPAT_MODEL, system_instruction=config.SYSTEM_PROMPT
        ),
    )


def build_llms() -> list:
    """Renvoie la liste des LLM dans l'ordre de bascule."""
    available = {
        "groq": bool(config.GROQ_API_KEY),
        "gemini": bool(config.GOOGLE_API_KEY),
        "openai_compatible": bool(config.OPENAI_COMPAT_BASE_URL and config.OPENAI_COMPAT_MODEL),
    }
    builders = {"groq": _groq, "gemini": _gemini, "openai_compatible": _openai_compatible}

    chosen = config.LLM_PROVIDER if config.LLM_PROVIDER in builders else "groq"
    order = [chosen] + [p for p in ("groq", "gemini", "openai_compatible") if p != chosen]

    llms = []
    for provider in order:
        if not available[provider]:
            continue
        # LLM_MODEL ne s'applique qu'au fournisseur choisi.
        model = config.LLM_MODEL if provider == chosen else None
        llms.append(builders[provider](model or None))
        logger.info(f"LLM disponible : {provider}")
    if not llms:
        raise RuntimeError("Aucun LLM configuré : ajoute GROQ_API_KEY ou GOOGLE_API_KEY dans Coolify")
    return llms
