"""Serveur web : page, signalisation WebRTC, contrôle du jeton, /health."""

import asyncio
import hmac
import os
import sys
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from loguru import logger

from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)

from app import config
from app.services import webrtc_ports

logger.remove()
logger.add(sys.stderr, level=os.getenv("LOG_LEVEL", "INFO").upper())

STATIC = Path(__file__).parent / "static"

MAX_FAILED_ATTEMPTS = 10
FAILED_WINDOW_SECS = 15 * 60
_failed: dict[str, deque] = defaultdict(deque)

_handler = SmallWebRTCRequestHandler()
_current: dict = {"connection": None, "task": None}


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "inconnu"


def _check_token(request: Request) -> None:
    """Refuse la requête (401) sans jeton valide ; 429 après trop d'essais."""
    ip = _client_ip(request)
    now = time.monotonic()
    attempts = _failed[ip]
    while attempts and now - attempts[0] > FAILED_WINDOW_SECS:
        attempts.popleft()
    if len(attempts) >= MAX_FAILED_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Trop d'essais, réessaie plus tard")

    header = request.headers.get("authorization", "")
    given = header[7:].strip() if header.lower().startswith("bearer ") else ""
    expected = config.ACCESS_TOKEN
    ok = bool(expected) and len(expected) >= 16 and hmac.compare_digest(
        given.encode(), expected.encode()
    )
    if not ok:
        attempts.append(now)
        logger.warning("Jeton refusé")
        raise HTTPException(status_code=401, detail="Jeton invalide")
    _failed.pop(ip, None)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not config.ACCESS_TOKEN:
        logger.error("ACCESS_TOKEN est vide : toutes les connexions seront refusées")
    webrtc_ports.apply(config.WEBRTC_PUBLIC_IP, config.parse_port_range(config.WEBRTC_UDP_PORTS))
    if config.PIPELINE_MODE != "gemini_live":
        # Charger les modèles de secours une seule fois, au démarrage.
        from app.services.fallback_stt import load_local_model

        await asyncio.to_thread(load_local_model, config.LOCAL_WHISPER_MODEL, config.WHISPER_DIR)
    yield
    await _handler.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=()"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/")
async def index():
    # La page ne contient rien de secret : c'est elle qui demande le jeton.
    return FileResponse(STATIC / "index.html")


@app.post("/api/check")
async def check(request: Request):
    _check_token(request)
    return {"ok": True}


@app.post("/api/offer")
async def offer(request: Request):
    _check_token(request)
    body = await request.json()
    sdp = body.get("sdp")
    if not isinstance(sdp, str) or body.get("type") != "offer":
        raise HTTPException(status_code=400, detail="Offre WebRTC invalide")

    # Une seule conversation à la fois : la nouvelle remplace l'ancienne.
    old = _current["connection"]
    if old is not None:
        logger.info("Nouvelle conversation : fermeture de la précédente")
        try:
            await old.disconnect()
        except Exception:  # noqa: BLE001
            pass
        _current["connection"] = None

    async def on_connection(connection: SmallWebRTCConnection):
        from app.bot import run_bot

        _current["connection"] = connection

        async def run():
            try:
                await run_bot(connection)
            except Exception as e:  # noqa: BLE001
                logger.error(f"Erreur du bot : {type(e).__name__}: {e}")
            finally:
                if _current["connection"] is connection:
                    _current["connection"] = None

        _current["task"] = asyncio.create_task(run())

    answer = await _handler.handle_web_request(
        SmallWebRTCRequest(sdp=sdp, type="offer"), on_connection
    )
    return JSONResponse(answer)


@app.post("/api/hangup")
async def hangup(request: Request):
    _check_token(request)
    conn = _current["connection"]
    if conn is not None:
        await conn.disconnect()
    return {"ok": True}
