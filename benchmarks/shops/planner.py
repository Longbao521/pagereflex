"""Harness-side selection among visible controls using a local chat model."""
from __future__ import annotations

from http.client import HTTPException
import json
import re
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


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
        if not match or not 1 <= int(match[1] or "80") <= 65535:
            raise ValueError("expected a loopback HTTP chat completions endpoint")
        if not model.strip():
            raise ValueError("missing model name")
        self._endpoint = endpoint.replace("://localhost", "://127.0.0.1")
        self._client = build_opener(ProxyHandler({}), _NoRedirect())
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

    def _request(self, payload: dict) -> dict:
        req = Request(self._endpoint, data=json.dumps(payload, ensure_ascii=False).encode(),
                      headers={"Content-Type": "application/json"})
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
            data = self._request(payload)
        except ValueError:
            self.usage_complete = False
            raise
        finally:
            self.elapsed_ms += (time.monotonic() - start) * 1000

        # Even an invalid choice consumes all tokens reported above.
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (IndexError, KeyError, TypeError):
            raise ValueError("missing model choice") from None
        if choice.get("finish_reason", "stop") != "stop":
            raise ValueError("incomplete model choice")
        if not isinstance(text, str) or choices.count(text.strip()) != 1:
            raise ValueError("expected one unique visible label from the model")
        self.last_selection = text.strip()
        return choices.index(self.last_selection)
