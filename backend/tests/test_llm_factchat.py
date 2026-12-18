"""아주LLM(FactChat) 어댑터: 실제 게이트웨이 대신 가짜 HTTP 응답으로 검증한다."""
from dataclasses import replace

import httpx
import pytest

from app import drafting, llm
from app.config import settings

FC = replace(settings, llm_provider="factchat", factchat_base_url="https://gw.test/v1/gateway",
             factchat_api_key="test-key", factchat_model="test-model")


class _Resp:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


def _ok(content, finish="stop", refusal=None):
    return _Resp(200, {"model": "test-model", "choices": [{"finish_reason": finish,
                                                            "message": {"role": "assistant", "content": content, "refusal": refusal}}],
                       "usage": {"prompt_tokens": 120, "completion_tokens": 30}})


@pytest.fixture
def factchat(monkeypatch):
    monkeypatch.setattr(llm, "settings", FC)


def test_factchat_enabled_only_with_url_key_and_model(monkeypatch):
    monkeypatch.setattr(llm, "settings", FC)
    assert llm.is_enabled() and llm.provider_name() == "factchat" and llm.model_name() == "test-model"
    monkeypatch.setattr(llm, "settings", replace(FC, factchat_api_key=""))
    assert not llm.is_enabled()
    monkeypatch.setattr(llm, "settings", replace(FC, llm_provider="none"))
    assert not llm.is_enabled()


def test_factchat_sends_openai_compatible_request_and_records_usage(factchat, monkeypatch):
    sent = {}

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, body=json)
        return _ok('설명입니다 {"claims": [{"text": "30일 이내 신고", "status": "verified", "citations": ["c1"]}]}')
    monkeypatch.setattr(llm.httpx, "post", fake_post)

    with llm.usage_scope() as calls:
        claims = llm.generate_claims("과제", "문맥", [{"id": "c1", "type": "law", "title": "법", "snippet": "원문"}])

    assert sent["url"] == "https://gw.test/v1/gateway/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer test-key"
    assert sent["body"]["model"] == "test-model"
    assert [m["role"] for m in sent["body"]["messages"]] == ["system", "user"]
    assert claims == [{"text": "30일 이내 신고", "status": "verified", "citations": ["c1"]}]
    assert calls[0]["provider"] == "factchat" and calls[0]["prompt_tokens"] == 120 and calls[0]["completion_tokens"] == 30
    assert calls[0]["ok"] is True


@pytest.mark.parametrize("resp, message", [
    (_Resp(429, {}), "한도"),
    (_Resp(500, {}), "오류 500"),
    (_Resp(200, None), "형식"),
    (_ok("", finish="length"), "길이"),
    (_ok("", refusal="no"), "거절"),
    (_ok("JSON 없음"), "형식"),
])
def test_factchat_failures_raise_llm_unavailable(factchat, monkeypatch, resp, message):
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: resp)
    with pytest.raises(llm.LLMUnavailable, match=message):
        llm.generate_claims("과제", "문맥", [])


@pytest.mark.parametrize("text", [
    '```json\n{"claims": [{"text": "A", "status": "verified", "citations": ["c1"]}]}\n```',
    '앞 설명 {"note": "x"} 그리고 {"claims": [{"text": "A", "status": "verified", "citations": ["c1"]}]} 뒤 설명 {끝}',
])
def test_parse_claims_finds_claims_object_in_noisy_output(text):
    assert llm.parse_claims(text) == [{"text": "A", "status": "verified", "citations": ["c1"]}]


def test_factchat_connection_error_is_recorded_as_failed_call(factchat, monkeypatch):
    def boom(*a, **k):
        raise httpx.ConnectTimeout("timeout")
    monkeypatch.setattr(llm.httpx, "post", boom)
    with llm.usage_scope() as calls, pytest.raises(llm.LLMUnavailable, match="연결 실패"):
        llm.generate_claims("과제", "문맥", [])
    assert calls[0]["ok"] is False and calls[0]["prompt_tokens"] is None


def test_llm_body_drops_unknown_citations_and_moves_unsupported_claims(factchat, monkeypatch):
    monkeypatch.setattr(llm.httpx, "post", lambda *a, **k: _ok(
        '{"claims": [{"text": "근거 있음", "status": "verified", "citations": ["c1", "c999"]},'
        ' {"text": "근거 없음", "status": "verified", "citations": []}]}'))
    body = drafting.Body()
    body.add({"id": "c1", "type": "law", "title": "법", "snippet": "원문"})
    body.say("규칙 기반 문장", ["c1"])
    drafting.llm_body(body, "과제", "문맥")
    assert body.opinion == ["근거 있음[c1]"]
    assert body.to_check == ["근거 없음"]


def test_factchat_uses_zero_temperature_and_retries_once_on_bad_json(factchat, monkeypatch):
    bodies = []
    replies = iter([_ok("JSON이 아닌 답"), _ok('{"claims": [{"text": "5%", "status": "verified", "citations": ["c1"]}]}')])

    def fake_post(url, headers, json, timeout):
        bodies.append(json)
        return next(replies)
    monkeypatch.setattr(llm.httpx, "post", fake_post)

    claims = llm.generate_claims("과제", "문맥", [{"id": "c1", "type": "law", "title": "법", "snippet": "원문"}])
    assert claims[0]["text"] == "5%"
    assert len(bodies) == 2 and all(b["temperature"] == 0 for b in bodies)


def test_factchat_does_not_retry_connection_errors(factchat, monkeypatch):
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append(1)
        raise httpx.ConnectError("down")
    monkeypatch.setattr(llm.httpx, "post", fake_post)
    with pytest.raises(llm.LLMUnavailable):
        llm.generate_claims("과제", "문맥", [])
    assert len(calls) == 1
