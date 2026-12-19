import json

import pytest

from tvhub.deepseek import DeepSeekClient, DeepSeekError, DeepSeekMissing, DEEPSEEK_URL


def chat_body(content: str) -> str:
    return json.dumps({"choices": [{"message": {"content": content}}]})


def test_complete_json_posts_json_object_request_and_parses_content():
    calls = []

    def post(url, headers, payload):
        calls.append((url, headers, payload))
        return chat_body('{"proposals": [{"title": "Alpha", "year": 2000}]}')

    client = DeepSeekClient(api_key="secret", model="deepseek-chat", post=post)
    out = client.complete_json("system", "user")
    assert out == {"proposals": [{"title": "Alpha", "year": 2000}]}
    url, headers, payload = calls[0]
    assert url == DEEPSEEK_URL
    assert headers["Authorization"] == "Bearer secret"
    assert payload["model"] == "deepseek-chat"
    assert payload["response_format"] == {"type": "json_object"}
    assert [m["role"] for m in payload["messages"]] == ["system", "user"]


def test_missing_key_raises_missing_without_calling_http():
    client = DeepSeekClient(api_key="", post=lambda *a: (_ for _ in ()).throw(AssertionError("http called")))
    with pytest.raises(DeepSeekMissing):
        client.require_key()


def test_invalid_response_content_raises_typed_error():
    client = DeepSeekClient(api_key="k", post=lambda *a: chat_body("not json"))
    with pytest.raises(DeepSeekError):
        client.complete_json("s", "u")


def test_complete_json_retries_once_on_invalid_json():
    calls = []

    def post(url, headers, payload):
        calls.append(payload)
        return chat_body("not json" if len(calls) == 1 else '{"picks": []}')

    client = DeepSeekClient(api_key="k", post=post)
    assert client.complete_json("s", "u") == {"picks": []}
    assert len(calls) == 2
    assert calls[1]["temperature"] < calls[0]["temperature"]
    assert "not valid JSON" in calls[1]["messages"][-1]["content"]
    assert calls[1]["messages"][-2] == {"role": "assistant", "content": "not json"}


def test_complete_json_gives_up_after_two_invalid_replies():
    calls = []

    def post(url, headers, payload):
        calls.append(payload)
        return chat_body('{"picks": [{"title": "X", "reason": "bad "quote""}]}')

    client = DeepSeekClient(api_key="k", post=post)
    with pytest.raises(DeepSeekError):
        client.complete_json("s", "u")
    assert len(calls) == 2


def test_non_object_json_raises_typed_error():
    client = DeepSeekClient(api_key="k", post=lambda *a: chat_body("[1,2]"))
    with pytest.raises(DeepSeekError):
        client.complete_json("s", "u")


def test_complete_json_ignores_extra_data_after_first_object():
    client = DeepSeekClient(api_key="k", post=lambda *a: chat_body('{"picks": []}\n{"extra": 1}'))
    assert client.complete_json("s", "u") == {"picks": []}


def test_complete_json_handles_markdown_fence_and_trailing_prose():
    content = '```json\n{"picks": [1]}\n```\nHere is an explanation.'
    client = DeepSeekClient(api_key="k", post=lambda *a: chat_body(content))
    assert client.complete_json("s", "u") == {"picks": [1]}


def test_api_key_read_from_dotenv_when_env_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nexport DEEPSEEK_API_KEY=\"sk-file\"\n", encoding="utf-8")
    client = DeepSeekClient(env_file=env_file)
    assert client.api_key == "sk-file"


def test_env_var_wins_over_dotenv(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    env_file = tmp_path / ".env"
    env_file.write_text("DEEPSEEK_API_KEY=sk-file\n", encoding="utf-8")
    assert DeepSeekClient(env_file=env_file).api_key == "sk-env"


def test_missing_dotenv_leaves_key_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    client = DeepSeekClient(env_file=tmp_path / ".env")
    assert client.api_key is None
    with pytest.raises(DeepSeekMissing):
        client.require_key()
