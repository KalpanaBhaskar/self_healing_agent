"""Exercise the Groq transport without sending evidence to an external service."""
import asyncio
import json

import httpx
import pytest

from agent.config import ModelConfig
from agent.llm import build_model_provider


def provider():
    return build_model_provider(ModelConfig(provider="groq", model_name="openai/gpt-oss-20b",
                                          api_key_env="GROQ_API_KEY", base_url="https://invalid.example"))


def test_missing_key(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        provider()


def test_groq_contract(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-credential")
    model = provider()
    replies = [{"failure_class": "generic_fallback"},
               {"symptom":"failed", "immediate_failure":"load", "root_cause":"missing column",
                "causal_chain":[{"step":1,"component":"load","role":"root_cause",
                                 "description":"column missing","evidence_ids":["ev1"]}]}]

    async def post(self, url, json, headers):
        assert url == "https://api.groq.com/openai/v1/chat/completions"
        assert headers["Authorization"] == "Bearer test-credential"
        assert "test-credential" not in str(json)
        assert json["response_format"]["type"] == "json_object"
        assert json["model"] == model.model_name
        if len(replies) == 1:
            assert "ev1" in json["messages"][1]["content"]
        return response(replies.pop(0))

    def response(body):
        return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(body)}}],
                                        "usage":{"prompt_tokens":27,"completion_tokens":12}})

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert asyncio.run(model.classify({}, "log", "generic_fallback"))[1:] == (27,12)
    result, _, _ = asyncio.run(model.synthesize_rca({}, "generic_fallback","db","load",[],[],{},
        [{"source":"sql_errors","evidence_id":"ev1","payload":{"error":"column missing"}}],[],[],[]))
    assert result["causal_chain"][0]["evidence_ids"] == ["ev1"]


def test_provider_error_never_uses_simulation(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY","test-credential")

    async def limited(*args, **kwargs):
        return httpx.Response(429)

    monkeypatch.setattr(httpx.AsyncClient, "post", limited)
    with pytest.raises(RuntimeError, match="Model HTTP 429"):
        asyncio.run(provider().classify({}, "", ""))
