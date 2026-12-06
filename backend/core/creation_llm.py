"""Model adapters for the novel-to-screenplay creation workspace.

The workbench defaults to a local OpenAI-compatible endpoint. Dify Chatflow is
an explicit alternative provider; it is never silently selected and secrets
are not returned by the public configuration endpoint.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


class CreationLLMError(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int = 503):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class CreationLLMConfig:
    provider: str
    base_url: str
    model: str
    api_key: str
    timeout_seconds: float
    temperature: float
    max_tokens: int
    dify_input_context_key: str

    @classmethod
    def from_env(cls) -> "CreationLLMConfig":
        provider = os.getenv("CREATION_LLM_PROVIDER", "local").strip().lower() or "local"
        if provider == "openai":
            provider = "local"
        base_url = os.getenv("CREATION_LLM_BASE_URL", "http://127.0.0.1:11434/v1").strip().rstrip("/")
        model = os.getenv("CREATION_LLM_MODEL", "qwen3:8b").strip()
        api_key = os.getenv("CREATION_LLM_API_KEY", "").strip()
        timeout_raw = os.getenv("CREATION_LLM_TIMEOUT_SECONDS", "120").strip()
        temperature_raw = os.getenv("CREATION_LLM_TEMPERATURE", "0.7").strip()
        max_tokens_raw = os.getenv("CREATION_LLM_MAX_TOKENS", "4096").strip()
        try:
            timeout_seconds = max(5.0, min(float(timeout_raw), 900.0))
        except ValueError:
            timeout_seconds = 120.0
        try:
            temperature = max(0.0, min(float(temperature_raw), 2.0))
        except ValueError:
            temperature = 0.7
        try:
            max_tokens = max(256, min(int(max_tokens_raw), 32768))
        except ValueError:
            max_tokens = 4096

        if provider == "dify":
            base_url = os.getenv("CREATION_DIFY_BASE_URL", "http://127.0.0.1:80").strip().rstrip("/")
            api_key = os.getenv("CREATION_DIFY_API_KEY", "").strip()
            model = os.getenv("CREATION_DIFY_APP_ID", "creation-chatflow").strip()

        return cls(
            provider=provider,
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            temperature=temperature,
            max_tokens=max_tokens,
            dify_input_context_key=os.getenv("CREATION_DIFY_INPUT_CONTEXT_KEY", "context").strip() or "context",
        )

    def public_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "configured": bool(self.base_url and self.model and (self.provider != "dify" or self.api_key)),
            "local_first": self.provider == "local",
            "context_limit_chars": 30000,
        }

    def probe(self) -> dict[str, Any]:
        if not self.public_dict()["configured"]:
            return {"available": False, "status": "not_configured"}
        endpoint = f"{self.base_url}/v1/parameters" if self.provider == "dify" else f"{self.base_url}/models"
        request = urllib.request.Request(endpoint, headers=_authorization_header(self.api_key), method="GET")
        try:
            with urllib.request.urlopen(request, timeout=min(self.timeout_seconds, 1.5)) as response:
                response.read(1024)
            return {"available": True, "status": "available"}
        except urllib.error.HTTPError as exc:
            if exc.code in {401, 403}:
                return {"available": False, "status": "unauthorized"}
            return {"available": False, "status": "http_error", "http_status": exc.code}
        except (urllib.error.URLError, TimeoutError, OSError):
            return {"available": False, "status": "unreachable"}


@dataclass(frozen=True)
class CreationLLMReply:
    content: str
    provider: str
    model: str
    usage: dict[str, Any]
    conversation_id: str | None = None


def _request_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_seconds: float,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise CreationLLMError("creation_llm_http_error", f"模型服务返回 HTTP {exc.code}: {detail}", status_code=502) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CreationLLMError("creation_llm_unreachable", f"模型服务不可达：{exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CreationLLMError("creation_llm_invalid_response", "模型服务返回的不是有效 JSON", status_code=502) from exc
    if not isinstance(data, dict):
        raise CreationLLMError("creation_llm_invalid_response", "模型服务返回格式无效", status_code=502)
    return data


def _authorization_header(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _chat_openai_compatible(config: CreationLLMConfig, messages: list[dict[str, str]]) -> CreationLLMReply:
    payload = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
        "stream": False,
    }
    data = _request_json(
        f"{config.base_url}/chat/completions",
        payload,
        _authorization_header(config.api_key),
        config.timeout_seconds,
    )
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise CreationLLMError("creation_llm_invalid_response", "模型服务没有返回 choices", status_code=502)
    message = choices[0].get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise CreationLLMError("creation_llm_invalid_response", "模型服务没有返回文本内容", status_code=502)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return CreationLLMReply(content=content.strip(), provider=config.provider, model=config.model, usage=usage)


def _chat_dify(config: CreationLLMConfig, messages: list[dict[str, str]], conversation_id: str | None) -> CreationLLMReply:
    if not config.api_key:
        raise CreationLLMError("creation_llm_not_configured", "Dify 已选择，但 CREATION_DIFY_API_KEY 未配置")
    system = next((item["content"] for item in messages if item.get("role") == "system"), "")
    history = [item for item in messages if item.get("role") != "system"]
    latest = history[-1]["content"] if history else ""
    prior = history[:-1]
    context = "\n\n".join(item["content"] for item in prior[-8:])
    query = latest
    inputs = {
        config.dify_input_context_key: f"{system}\n\n{context}".strip(),
    }
    payload: dict[str, Any] = {
        "inputs": inputs,
        "query": query,
        "response_mode": "blocking",
        "user": "ai-movie-studio-creation",
    }
    if conversation_id:
        payload["conversation_id"] = conversation_id
    data = _request_json(
        f"{config.base_url}/v1/chat-messages",
        payload,
        _authorization_header(config.api_key),
        config.timeout_seconds,
    )
    answer = data.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise CreationLLMError("creation_llm_invalid_response", "Dify 没有返回 answer", status_code=502)
    returned_conversation_id = data.get("conversation_id") if isinstance(data.get("conversation_id"), str) else None
    return CreationLLMReply(content=answer.strip(), provider="dify", model=config.model, usage=data.get("metadata", {}), conversation_id=returned_conversation_id)


def chat_completion(
    messages: list[dict[str, str]],
    *,
    session_id: str,
    provider_conversation_id: str | None = None,
    config: CreationLLMConfig | None = None,
) -> CreationLLMReply:
    selected = config or CreationLLMConfig.from_env()
    if selected.provider in {"disabled", "none", ""}:
        raise CreationLLMError("creation_llm_disabled", "对话创作模型已禁用")
    if not selected.base_url or not selected.model:
        raise CreationLLMError("creation_llm_not_configured", "对话创作模型尚未配置")
    if selected.provider == "dify":
        return _chat_dify(selected, messages, provider_conversation_id)
    if selected.provider not in {"local", "openai-compatible"}:
        raise CreationLLMError("creation_llm_provider_unknown", f"不支持的对话创作模型提供方：{selected.provider}")
    return _chat_openai_compatible(selected, messages)
