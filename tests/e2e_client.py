"""Test de bout en bout : un faux navigateur parle à l'assistant en WebRTC.

1. Vérifie /health et le refus sans jeton (401).
2. Se connecte en WebRTC avec le jeton, envoie une phrase en français (WAV).
3. Vérifie que l'assistant répond avec du son, et que le faux LLM a reçu
   la phrase transcrite.
"""

import asyncio
import json
import os
import sys
import time
import urllib.request
import wave

import numpy as np
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import AudioStreamTrack
from av import AudioFrame

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8080")
TOKEN = os.environ["ACCESS_TOKEN"]
WAV = sys.argv[1]


def http(path, data=None, token=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(data).encode() if data is not None else None,
                                 method="POST" if data is not None else "GET")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, None


class SpeechTrack(AudioStreamTrack):
    """Silence, puis la phrase du fichier WAV, puis du silence."""

    def __init__(self, path, delay):
        super().__init__()
        with wave.open(path, "rb") as w:
            assert w.getsampwidth() == 2 and w.getnchannels() == 1
            self.rate = w.getframerate()
            self.pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        self.delay_samples = int(delay * self.rate)
        self.pos = -self.delay_samples
        self.t0 = None
        self.n = 0

    async def recv(self):
        samples = int(0.02 * self.rate)
        if self.t0 is None:
            self.t0 = time.time()
        wait = self.t0 + self.n * 0.02 - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        chunk = np.zeros(samples, dtype=np.int16)
        start = self.pos
        for i in range(samples):
            idx = start + i
            if 0 <= idx < len(self.pcm):
                chunk[i] = self.pcm[idx]
        self.pos += samples
        frame = AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = self.rate
        frame.pts = self.n * samples
        from fractions import Fraction
        frame.time_base = Fraction(1, self.rate)
        self.n += 1
        return frame


async def main():
    status, body = http("/health")
    assert status == 200 and body == {"status": "ok"}, (status, body)
    print("OK /health")
    assert http("/api/check", {})[0] == 401
    assert http("/api/check", {}, "mauvais-jeton-mauvais-jeton")[0] == 401
    print("OK refus sans jeton (401)")
    assert http("/api/check", {}, TOKEN)[0] == 200
    print("OK jeton accepté")

    pc = RTCPeerConnection()
    pc.addTrack(SpeechTrack(WAV, delay=4.0))
    channel = pc.createDataChannel("chat")
    loud = {"chunks": 0, "first_at": []}

    @pc.on("track")
    def on_track(track):
        async def read():
            while True:
                try:
                    frame = await track.recv()
                except Exception:
                    return
                a = frame.to_ndarray()
                if np.abs(a).mean() > 200:
                    loud["chunks"] += 1
                    loud["first_at"].append(time.time())
        asyncio.ensure_future(read())

    async def ping():
        while True:
            await asyncio.sleep(1)
            if channel.readyState == "open":
                channel.send("ping: 1")
    asyncio.ensure_future(ping())

    await pc.setLocalDescription(await pc.createOffer())
    status, answer = http("/api/offer", {"sdp": pc.localDescription.sdp, "type": "offer"}, TOKEN)
    assert status == 200, status
    await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
    lo, hi = (int(x) for x in os.environ.get("WEBRTC_UDP_PORTS", "40000-40009").split("-"))
    cands = [l.split() for l in answer["sdp"].splitlines() if l.startswith("a=candidate:")]
    print("Candidats du serveur :", [(c[4], c[5]) for c in cands])
    assert cands and all(lo <= int(c[5]) <= hi for c in cands), "port UDP hors plage"
    assert all(c[4] == os.environ["WEBRTC_PUBLIC_IP"] for c in cands), "IP publique non annoncée"
    print("OK offre WebRTC acceptée, port UDP dans la plage")

    t_start = time.time()
    for _ in range(60):
        await asyncio.sleep(1)
        if pc.connectionState == "connected":
            break
    assert pc.connectionState == "connected", pc.connectionState
    print("OK WebRTC connecté")

    # Accueil puis réponse : on attend du son, puis que le faux LLM reçoive la phrase.
    got_llm = ""
    for _ in range(90):
        await asyncio.sleep(1)
        if os.path.exists("/tmp/fake_llm_last.txt"):
            got_llm = open("/tmp/fake_llm_last.txt", encoding="utf-8").read()
            if got_llm:
                break
    print("Phrase transcrite reçue par le LLM :", repr(got_llm))
    before = loud["chunks"]
    await asyncio.sleep(8)
    print("Morceaux audio entendus :", loud["chunks"], "(dont après la réponse :", loud["chunks"] - before, ")")
    await pc.close()

    assert before > 20, "aucune voix reçue (accueil)"
    assert loud["chunks"] - before > 10, "pas de réponse vocale après la phrase"
    assert got_llm, "le LLM n'a rien reçu"
    words = [w for w in ("bonjour", "météo", "demain") if w in got_llm.lower()]
    assert words, "transcription inattendue"
    print("OK conversation complète. Durée :", round(time.time() - t_start, 1), "s")


asyncio.run(main())
