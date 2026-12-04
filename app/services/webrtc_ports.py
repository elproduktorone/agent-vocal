"""Réglage WebRTC pour un conteneur Docker sur un VPS.

Par défaut, aiortc (la brique WebRTC de Pipecat) choisit un port UDP au hasard
et annonce l'adresse privée du conteneur. Derrière Docker, le navigateur ne
peut alors pas joindre le serveur.

Ce module change ce comportement quand WEBRTC_PUBLIC_IP est rempli :
- le serveur n'utilise que les ports de WEBRTC_UDP_PORTS (ex. 40000-40009),
  ceux que Coolify publie ;
- il annonce l'adresse IP publique du VPS au navigateur.
"""

import asyncio
import random
import socket

from loguru import logger


def apply(public_ip: str, ports: list[int]) -> None:
    if not public_ip or not ports:
        logger.info("WebRTC : réglage VPS désactivé (WEBRTC_PUBLIC_IP ou ports manquants)")
        return

    from aioice import ice, turn
    from aioice.candidate import Candidate, candidate_foundation, candidate_priority

    original = ice.Connection.get_component_candidates

    async def get_component_candidates(self, component, addresses, timeout=5):
        loop = asyncio.get_running_loop()
        order = ports[:]
        random.shuffle(order)
        for port in order:
            try:
                transport, protocol = await loop.create_datagram_endpoint(
                    lambda: ice.StunProtocol(self), local_addr=("0.0.0.0", port)
                )
            except OSError:
                continue
            sock = transport.get_extra_info("socket")
            if sock is not None:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, turn.UDP_SOCKET_BUFFER_SIZE)
            protocol.local_candidate = Candidate(
                foundation=candidate_foundation("host", "udp", public_ip),
                component=component,
                transport="udp",
                priority=candidate_priority(component, "host"),
                host=public_ip,
                port=port,
                type="host",
            )
            self._protocols.append(protocol)
            logger.debug(f"WebRTC : port UDP {port} utilisé")
            return [protocol.local_candidate]

        logger.warning("WebRTC : tous les ports UDP de la plage sont pris, repli sur un port au hasard")
        return await original(self, component, addresses, timeout)

    ice.Connection.get_component_candidates = get_component_candidates
    logger.info(f"WebRTC : IP publique {public_ip}, ports UDP {ports[0]}-{ports[-1]}")
