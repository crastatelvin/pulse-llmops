#!/usr/bin/env python3
"""A tiny stand-in for Ollama's embedding endpoint, for local verification.

It is **not** a semantic model. It builds a deterministic bag-of-words vector
(hashing tokens into 768 dimensions and L2-normalising), which is enough to
verify the plumbing end to end — capture → backfill → pgvector → kNN → UI —
without a download or a credential. Retrieval *quality* would need a real model;
capitalised note for anyone reading the demo output.
"""

from __future__ import annotations

import hashlib
import json
import math
from http.server import BaseHTTPRequestHandler, HTTPServer

DIM = 768


def vectorise(text: str) -> list[float]:
    vector = [0.0] * DIM
    for token in text.lower().split():
        cleaned = "".join(character for character in token if character.isalnum())
        if not cleaned:
            continue
        digest = hashlib.sha256(cleaned.encode()).digest()
        index = int.from_bytes(digest[:2], "big") % DIM
        sign = 1.0 if digest[2] % 2 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    if norm:
        return [value / norm for value in vector]
    return [0.0] * DIM


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        if self.path.startswith("/api/chat"):
            return self.do_POST_chat()
        length = int(self.headers.get("content-length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        text = payload.get("prompt") or payload.get("input") or ""
        if isinstance(text, list):
            text = " ".join(str(item) for item in text)
        body = json.dumps({"embedding": vectorise(str(text))}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST_chat(self):
        length = int(self.headers.get("content-length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        last = (payload.get("messages") or [{}])[-1].get("content", "")
        reply = f"Local model answering: {str(last)[:120]}"
        body = json.dumps(
            {"model": payload.get("model", "fake"), "message": {"role": "assistant", "content": reply},
             "prompt_eval_count": 12, "eval_count": 8, "done": True}
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/api/version"):
            body = json.dumps({"version": "fake-ollama"}).encode()
        elif self.path.startswith("/api/tags"):
            body = json.dumps({"models": [{"name": "nomic-embed-text"}]}).encode()
        else:
            body = b"{}"
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", 11434), Handler)
    print("fake ollama embeddings on http://127.0.0.1:11434 (768 dims, bag-of-words)", flush=True)
    server.serve_forever()
