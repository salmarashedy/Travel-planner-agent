from __future__ import annotations

from typing import Any

import httpx

from core.config import Settings
from core.exceptions import LLMClientError


class OllamaClient:
    """Small transport-only client for Ollama; prompts and agent logic stay elsewhere."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.base_url = settings.ollama_base_url.rstrip("/")
        self.model = settings.ollama_model
        self.temperature = settings.ollama_temperature
        self.seed = settings.ollama_seed
        self.num_ctx = settings.ollama_num_ctx
        self.timeout = settings.ollama_timeout
        self._client = client

    async def chat_structured(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        max_tokens: int | None = None,
        free_order: bool = False,
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            # a schema makes Ollama write the keys in the schema's order, so a model that
            # writes facts in the user's order can skip some; "json" only asks for valid JSON
            "format": "json" if free_order else schema,
            "stream": False,
            "think": False,
            "options": {
                "temperature": self.temperature,
                "seed": self.seed,
                "num_ctx": self.num_ctx,
            },
        }
        if max_tokens:
            payload["options"]["num_predict"] = max_tokens
        try:
            if self._client is not None:
                response = await self._client.post(
                    f"{self.base_url}/api/chat", json=payload, timeout=self.timeout
                )
                response.raise_for_status()
                data = response.json()
            else:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(f"{self.base_url}/api/chat", json=payload)
                    response.raise_for_status()
                    data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            # timeouts have an empty message, so add the type
            raise LLMClientError(
                f"Unable to get structured chat output: {type(exc).__name__}: {exc}"
            ) from exc
        message = data.get("message") if isinstance(data, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise LLMClientError("Ollama returned an invalid chat payload.")
        return content
