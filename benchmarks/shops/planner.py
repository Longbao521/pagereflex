"""Harness-side selection among visible controls using a metered chat model."""
from __future__ import annotations

from functools import lru_cache
from http.client import HTTPException
import json
import os
import re
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


OPENAI_MODEL = "gpt-6.2-sol"
OPENAI_ENDPOINT = "https://api.openai.com/v1/chat/completions"


def model_defaults():
    if os.environ.get("PAGEREFLEX_MODEL_PROVIDER") == "openai":
        return OPENAI_ENDPOINT, OPENAI_MODEL
    base = os.environ.get("LLAMA_BASE_URL", "").rstrip("/")
    return base + "/chat/completions", os.environ.get("LLAMA_MODEL")


@lru_cache(maxsize=1)
def _openai_key():
    # CLI preflight calls this before launching Playwright and Rust.
    key = os.environ.pop("OPENAI_API_KEY", "").strip()
    if not key:
        raise ValueError("set OPENAI_API_KEY for the GPT-6.2 Sol benchmark")
    return key


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Planner:
    """One independent, metered request per decision. No automatic retries."""

    request_timeout = 30

    def __init__(self, endpoint: str, model: str):
        match = re.fullmatch(
            r"http://(?:127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?/v1/chat/completions",
            endpoint,
        )
        self._openai = endpoint == OPENAI_ENDPOINT
        if not self._openai and (not match or not 1 <= int(match[1] or "80") <= 65535):
            raise ValueError("expected the official OpenAI or a loopback chat completions endpoint")
        if self._openai and model != OPENAI_MODEL:
            raise ValueError(f"expected {OPENAI_MODEL} for the official OpenAI endpoint")
        if not model or not model.strip():
            raise ValueError("missing model name")
        self._endpoint = endpoint.replace("://localhost", "://127.0.0.1")
        self._key = _openai_key() if self._openai else None
        self._client = (build_opener(_NoRedirect()) if self._openai
                        else build_opener(ProxyHandler({}), _NoRedirect()))
        self.model = model
        self.calls = self.prompt_tokens = self.completion_tokens = 0
        self.elapsed_ms = 0.0
        self.usage_complete = True
        self.last_choices = []
        self.last_selection = None

    @property
    def tokens(self) -> int:
        """Known subtotal only. Exclude incomplete measurements from comparisons."""
        return self.prompt_tokens + self.completion_tokens

    def _request(self, payload: dict, *, allowed: list[str]) -> dict:
        headers = {"Content-Type": "application/json"}
        if self._openai:
            headers["Authorization"] = f"Bearer {self._key}"
            payload = {name: value for name, value in payload.items()
                       if name not in ("temperature", "max_tokens", "grammar")}
            system, *rest = payload["messages"]
            payload.update(
                messages=[{**system, "content": system["content"] + " 将选项放入 JSON 的 choice 字段。"},
                          *rest],
                reasoning_effort="low",
                max_completion_tokens=512,
                store=False,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "benchmark_choice",
                        "strict": True,
                        "schema": {
                            "type": "object",
                            "properties": {"choice": {"type": "string", "enum": list(dict.fromkeys(allowed))}},
                            "required": ["choice"],
                            "additionalProperties": False,
                        },
                    },
                },
            )
        req = Request(self._endpoint, data=json.dumps(payload, ensure_ascii=False).encode(), headers=headers)
        try:
            with self._client.open(req, timeout=self.request_timeout) as response:
                data = json.loads(response.read(65536))
        except HTTPError as exc:
            exc.close()
            raise ValueError(f"model HTTP error {exc.code}") from None
        except (OSError, HTTPException, ValueError) as exc:
            raise ValueError("model request failed or response unreadable") from exc

        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            raise ValueError("model did not report token usage")
        prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
        total = usage.get("total_tokens", None)
        if (type(prompt) is not int or prompt <= 0 or type(completion) is not int or completion < 0
                or ("total_tokens" in usage and (type(total) is not int or total != prompt + completion))):
            raise ValueError("invalid model token usage")
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        return data

    def _choice_text(self, content):
        if not self._openai:
            return content
        if not isinstance(content, str):
            raise ValueError("missing structured model choice")
        choice = json.loads(content)
        if not isinstance(choice, dict) or set(choice) != {"choice"}:
            raise ValueError("invalid structured model choice")
        return choice["choice"]

    def choose(self, goal: str, choices: list[str]) -> int:
        """Resolve an exact visible label to its unique, zero-based index."""
        self.last_choices = []
        self.last_selection = None
        if (not isinstance(choices, list) or not 1 <= len(choices) <= 9
                or any(not isinstance(s, str) or not s.strip() for s in [goal, *choices])):
            raise ValueError("expected a goal and one to nine visible labels")
        options = json.dumps(choices, ensure_ascii=False)
        payload = {
            "model": self.model, "temperature": 0, "max_tokens": 8, "stream": False,
            "messages": [
                {"role": "system", "content": "根据用户需求，从给出的网页按钮里选出最合适的一个，直接复制选中的按钮文字。"},
                {"role": "user", "content": f"按钮列表：{options}\n用户需求：{goal}\n要点击的按钮是"},
            ],
        }
        self.last_choices = choices.copy()
        self.calls += 1
        start = time.monotonic()
        try:
            data = self._request(payload, allowed=choices)
        except ValueError:
            self.usage_complete = False
            raise
        finally:
            self.elapsed_ms += (time.monotonic() - start) * 1000

        # Even an invalid choice consumes all tokens reported above.
        try:
            choice = data["choices"][0]
            text = self._choice_text(choice["message"]["content"])
        except (IndexError, KeyError, TypeError):
            raise ValueError("missing model choice") from None
        if choice.get("finish_reason", "stop") != "stop":
            raise ValueError("incomplete model choice")
        if not isinstance(text, str) or choices.count(text.strip()) != 1:
            raise ValueError("expected one unique visible label from the model")
        self.last_selection = text.strip()
        return choices.index(self.last_selection)
