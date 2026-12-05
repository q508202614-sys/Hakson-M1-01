"""JSON-mode adapter for an OpenAI-compatible chat completion endpoint."""

# M1-01 · 窗口 2 · AI 工程

import json
from http.client import HTTPException
import math
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ValidationError

from ..contracts import ErrorCode, ServiceError


class OpenAICompatibleProvider:
    provider_name = "openai-compatible"

    def __init__(self, *, api_key: str, model_name: str, base_url: str,
                 timeout: float = 20, max_attempts: int = 3,
                 enable_thinking: bool | None = None):
        if not api_key.strip() or not model_name.strip():
            raise ServiceError(ErrorCode.AI_PROVIDER_UNAVAILABLE, "请配置 M1_AI_API_KEY 和 M1_AI_MODEL。")
        if not math.isfinite(timeout) or timeout <= 0 or not 1 <= max_attempts <= 5:
            raise ValueError("timeout must be positive and max_attempts must be between 1 and 5")
        self._api_key = api_key
        self.model_name = model_name
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._timeout = timeout
        self._max_attempts = max_attempts
        self._enable_thinking = enable_thinking

    @classmethod
    def from_env(cls, *, model_name=None):
        thinking = os.getenv("LLM_ENABLE_THINKING", "").strip().lower()
        if thinking not in {"", "true", "false"}:
            raise ValueError("LLM_ENABLE_THINKING must be true or false")
        return cls(
            api_key=os.getenv("LLM_API_KEY") or os.getenv("M1_AI_API_KEY", ""),
            model_name=model_name or os.getenv("LLM_MODEL") or os.getenv("M1_AI_MODEL", ""),
            base_url=os.getenv("LLM_BASE_URL") or os.getenv("M1_AI_BASE_URL", "https://api.openai.com/v1"),
            timeout=float(os.getenv("LLM_TIMEOUT") or os.getenv("M1_AI_TIMEOUT", "30")),
            max_attempts=int(os.getenv("M1_AI_MAX_ATTEMPTS", "3")),
            enable_thinking=(thinking == "true") if thinking else None,
        )

    def generate_structured(
        self, *, system_prompt: str, user_text: str, schema: type[BaseModel]
    ) -> BaseModel:
        body = {
            "model": self.model_name,
            "response_format": {"type": "json_object"},
            "max_tokens": 8192,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt + "\n仅返回符合此 JSON Schema 的对象：\n"
                 + json.dumps(schema.model_json_schema(), ensure_ascii=False)},
                {"role": "user", "content": user_text},
            ],
        }
        if self._enable_thinking is not None:
            body["enable_thinking"] = self._enable_thinking
        request = Request(self._url, data=json.dumps(body).encode("utf-8"), headers={
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        })
        for attempt in range(self._max_attempts):
            code = ErrorCode.AI_PROVIDER_UNAVAILABLE
            details = {}
            try:
                with urlopen(request, timeout=self._timeout) as response:
                    result = json.load(response)
                choice = result["choices"][0]
                if choice.get("finish_reason") != "stop" or choice["message"].get("refusal"):
                    raise ValueError("Incomplete or refused response")
                return schema.model_validate_json(choice["message"]["content"])
            except HTTPError as exc:
                retryable = exc.code in {408, 429} or 500 <= exc.code < 600
                exc.close()
                if not retryable:
                    raise ServiceError(code, f"模型接口拒绝请求（HTTP {exc.code}）。") from None
            except (URLError, TimeoutError, OSError, HTTPException):
                pass
            except ValidationError as exc:
                code = ErrorCode.AI_OUTPUT_INVALID
                details["fields"] = [".".join(map(str, item["loc"])) for item in exc.errors()
                                     if item["loc"]]
            except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                code = ErrorCode.AI_OUTPUT_INVALID
            if attempt + 1 < self._max_attempts:
                time.sleep(0.25 * 2 ** attempt)
        message = "请重试模型接口。" if code == ErrorCode.AI_PROVIDER_UNAVAILABLE else "模型输出未通过校验。"
        raise ServiceError(code, message, recoverable=True, details=details)
