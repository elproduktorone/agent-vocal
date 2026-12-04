"""Faux LLM compatible OpenAI, pour tester le conteneur sans clé API.

Il enregistre la dernière phrase reçue dans /tmp/fake_llm_last.txt.
"""

import json
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

REPLY = "D'accord, je t'ai bien entendu. Tout fonctionne."


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        users = [m for m in body.get("messages", []) if m.get("role") == "user"]
        last = users[-1]["content"] if users else ""
        if isinstance(last, list):
            last = " ".join(p.get("text", "") for p in last if isinstance(p, dict))
        with open("/tmp/fake_llm_last.txt", "w", encoding="utf-8") as f:
            f.write(str(last))
        print("LLM a reçu :", last, flush=True)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for word in REPLY.split(" "):
            chunk = {
                "id": "x", "object": "chat.completion.chunk", "created": int(time.time()),
                "model": "fake", "choices": [{"index": 0, "delta": {"content": word + " "}, "finish_reason": None}],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        end = {"id": "x", "object": "chat.completion.chunk", "created": int(time.time()), "model": "fake",
               "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        self.wfile.write(f"data: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode())

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 9000), Handler).serve_forever()
