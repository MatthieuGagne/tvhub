"""Minimal DeepSeek chat-completions client returning one JSON object."""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from .tls import default_ssl_context

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DEEPSEEK_TIMEOUT_S = 120.0

Post = Callable[[str, dict[str, str], dict[str, Any]], str]


class DeepSeekError(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(f"deepseek: {detail}")
        self.detail = detail


class DeepSeekMissing(DeepSeekError):
    pass


def _parse_content(content: str) -> Any:
    """Parse the first JSON object in model output, ignoring fences or trailing text."""
    text = content.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
    if not starts:
        raise ValueError("no JSON value found")
    value, _ = json.JSONDecoder().raw_decode(text[min(starts):])
    return value


# Where secrets are read from when no env_file is given; tests point it at an empty file.
DOTENV = Path(".env")


def read_dotenv(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file; ignore comments and blank lines."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


class DeepSeekClient:
    def __init__(
        self,
        api_key: str | None = None,
        model: str = "deepseek-chat",
        *,
        timeout: float = DEEPSEEK_TIMEOUT_S,
        post: Post | None = None,
        env_file: Path | str | None = None,
    ) -> None:
        if api_key is None:
            api_key = os.environ.get("DEEPSEEK_API_KEY") or read_dotenv(
                Path(env_file) if env_file is not None else DOTENV
            ).get("DEEPSEEK_API_KEY")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self._post = post or self._http_post

    def require_key(self) -> None:
        if not self.api_key:
            raise DeepSeekMissing("DEEPSEEK_API_KEY is not set")

    def _http_post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> str:
        try:
            resp = httpx.post(
                url, headers=headers, json=payload, timeout=self.timeout,
                verify=default_ssl_context(),
            )
        except httpx.HTTPError as e:
            raise DeepSeekError(f"request failed: {e}") from e
        if resp.status_code != 200:
            raise DeepSeekError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        return resp.text

    def complete_json(self, system: str, user: str, *, max_tokens: int = 2400) -> dict[str, Any]:
        self.require_key()
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        error: DeepSeekError | None = None
        for attempt in range(2):
            payload = {
                "model": self.model,
                "messages": messages,
                "response_format": {"type": "json_object"},
                "temperature": 0.7 if attempt == 0 else 0.2,
                "max_tokens": max_tokens,
            }
            body = self._post(DEEPSEEK_URL, headers, payload)
            try:
                data = json.loads(body)
                content = data["choices"][0]["message"]["content"]
            except (json.JSONDecodeError, KeyError, TypeError, IndexError) as e:
                error = DeepSeekError(f"invalid response: {e}")
                content = ""
            else:
                if not isinstance(content, str):
                    raise DeepSeekError("response content is not text")
                try:
                    result = _parse_content(content)
                except (json.JSONDecodeError, ValueError) as e:
                    error = DeepSeekError(f"invalid response: {e}; content: {content[:200]!r}")
                else:
                    if not isinstance(result, dict):
                        raise DeepSeekError("response is not a JSON object")
                    return result
            messages = messages + [
                {"role": "assistant", "content": content},
                {
                    "role": "user",
                    "content": f"Your previous reply was not valid JSON ({error}). "
                    "Reply again with only the corrected JSON object.",
                },
            ]
        assert error is not None
        raise error
