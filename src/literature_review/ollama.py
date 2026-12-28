"""Minimal Ollama client for structured and free-text answers."""

import json

import httpx

from literature_review.models import BadAnswer, ReviewError

NUM_CTX = 32768
ATTEMPTS = 4


class Ollama:
    """Talk to one model of a local Ollama server."""

    def __init__(self, url: str, model: str):
        """Keep the server address and the model name."""
        self.url, self.model = url, model
        self._extra: dict | None = None

    def check(self) -> None:
        """Fail early, with a useful message, if the model cannot be used."""
        try:
            response = httpx.post(
                f"{self.url}/api/show", json={"model": self.model}, timeout=15
            )
        except httpx.HTTPError as error:
            raise ReviewError(
                f"Ollama no responde en {self.url}. Inícialo con: systemctl start ollama"
            ) from error
        if response.status_code == 404:
            raise ReviewError(
                f"Falta el modelo {self.model}. Descárgalo con: ollama pull {self.model}"
            )
        response.raise_for_status()
        # Thinking would use up the whole answer before any JSON is written
        thinks = "thinking" in response.json().get("capabilities", [])
        self._extra = {"think": False} if thinks else {}

    def chat(
        self, system: str, user: str, schema: dict | None = None, max_tokens: int = 3500
    ):
        """Return the answer text, or the parsed object when a schema is given."""
        if self._extra is None:
            self.check()
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": {
                "temperature": 0,
                "num_ctx": NUM_CTX,
                "num_predict": max_tokens,
            },
            **self._extra,
        }
        if schema:
            payload["format"] = schema
        for attempt in range(ATTEMPTS):
            try:
                response = httpx.post(
                    f"{self.url}/api/chat", json=payload, timeout=httpx.Timeout(600, connect=10)
                )
                response.raise_for_status()
            except httpx.HTTPError as error:
                raise ReviewError(f"Ollama falló al responder: {error}") from error
            content = response.json()["message"]["content"].strip()
            if not schema:
                return content
            try:
                return json.loads(content)
            except json.JSONDecodeError:
                # Usually the model got stuck repeating one character until the answer was cut
                payload["options"] |= {"temperature": 0.2 * (attempt + 1), "repeat_penalty": 1.15}
        raise BadAnswer("El modelo devolvió una respuesta que no se pudo leer.")
