"""
Tests for gateway.py
"""
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from fastapi.testclient import TestClient
import sys, os

# Ensure gateway module is importable
sys.path.insert(0, os.path.dirname(__file__))

from gateway import app, select_model, estimate_tokens, MODELS


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def client():
    """Sync test client for non-streaming endpoints."""
    return TestClient(app)


@pytest.fixture
def mock_httpx_post():
    """Patch httpx.AsyncClient so upstream is never called."""
    with patch("gateway.httpx.AsyncClient") as mock:
        instance = AsyncMock()
        mock.return_value.__aenter__.return_value = instance
        mock.return_value.__aexit__.return_value = None
        yield instance


# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------

def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# /v1/models
# ---------------------------------------------------------------------------

def test_list_models(client):
    resp = client.get("/v1/models")
    assert resp.status_code == 200
    data = resp.json()
    assert "models" in data
    model_ids = [m["id"] for m in data["models"]]
    for mid in MODELS:
        assert mid in model_ids
    # Each entry has expected fields
    for m in data["models"]:
        assert "id" in m
        assert "provider" in m
        assert "price_per_1k" in m


# ---------------------------------------------------------------------------
# /v1/chat/completions – basic mock
# ---------------------------------------------------------------------------

def test_chat_completions_success(client, mock_httpx_post):
    mock_httpx_post.post.return_value = MagicMock(
        status_code=200,
        text='{"choices":[{"message":{"content":"hello"}}]}',
    )

    with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
        resp = client.post("/v1/chat/completions", json={
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "hi"}],
        })

    assert resp.status_code == 200
    assert "X-Model" in resp.headers
    assert resp.headers["X-Model"] == "gpt-4o"


def test_chat_completions_unsupported_model(client, mock_httpx_post):
    resp = client.post("/v1/chat/completions", json={
        "model": "nonexistent-model",
        "messages": [{"role": "user", "content": "hi"}],
    })
    assert resp.status_code == 400
    assert "不支持的模型" in resp.text


def test_chat_completions_missing_api_key(client, mock_httpx_post):
    # Remove the env var if present
    with patch.dict(os.environ, {}, clear=True):
        resp = client.post("/v1/chat/completions", json={
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "hi"}],
        })
    assert resp.status_code == 500
    assert "缺少环境变量" in resp.text


def test_chat_completions_upstream_failure(client, mock_httpx_post):
    mock_httpx_post.post.side_effect = Exception("connection refused")

    with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
        resp = client.post("/v1/chat/completions", json={
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": "hi"}],
        })

    assert resp.status_code == 502
    assert "上游请求失败" in resp.text


# ---------------------------------------------------------------------------
# /v1/chat/completions – routing modes
# ---------------------------------------------------------------------------

def test_chat_completions_auto_routing(client, mock_httpx_post):
    mock_httpx_post.post.return_value = MagicMock(
        status_code=200,
        text='{"choices":[{"message":{"content":"hello"}}]}',
    )

    with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
        resp = client.post("/v1/chat/completions", json={
            "model": "auto",
            "messages": [{"role": "user", "content": "hi"}],
        })

    assert resp.status_code == 200
    # auto mode should have selected a model (not "auto")
    assert resp.headers["X-Model"] != "auto"
    assert resp.headers["X-Model"] in MODELS


def test_chat_completions_explicit_routing_mode(client, mock_httpx_post):
    mock_httpx_post.post.return_value = MagicMock(
        status_code=200,
        text='{"choices":[{"message":{"content":"hello"}}]}',
    )

    with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
        resp = client.post("/v1/chat/completions", json={
            "model": "gpt-4o",
            "_routing_mode": "cost",
            "messages": [{"role": "user", "content": "hi"}],
        })

    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# select_model
# ---------------------------------------------------------------------------

class TestSelectModel:
    def test_unknown_mode_falls_back_to_balanced(self):
        # Invalid mode should fall back to "balanced"
        result = select_model(100, mode="invalid_mode")
        assert result == select_model(100, mode="balanced")

    def test_short_prompt_uses_cheapest(self):
        # < 500 tokens → first candidate (cheapest in every list)
        for mode, candidates in [
            ("cost", ["qwen3-8b", "glm-4-flash", "claude-3-haiku", "gpt-4o-mini", "claude-3-5-sonnet", "gpt-4o"]),
            ("speed", ["qwen3-8b", "gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"]),
            ("balanced", ["gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"]),
        ]:
            assert select_model(100, mode) == candidates[0], f"mode={mode}"

    def test_medium_prompt_uses_mid_tier(self):
        # 500–2000 tokens → index 2 (or last-1)
        for mode, candidates in [
            ("cost", ["qwen3-8b", "glm-4-flash", "claude-3-haiku", "gpt-4o-mini", "claude-3-5-sonnet", "gpt-4o"]),
            ("balanced", ["gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"]),
        ]:
            expected = candidates[min(2, len(candidates) - 1)]
            assert select_model(1000, mode) == expected, f"mode={mode}"

    def test_long_prompt_uses_strongest(self):
        # >= 2000 tokens → last candidate
        for mode, candidates in [
            ("cost", ["qwen3-8b", "glm-4-flash", "claude-3-haiku", "gpt-4o-mini", "claude-3-5-sonnet", "gpt-4o"]),
            ("speed", ["qwen3-8b", "gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"]),
            ("balanced", ["gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"]),
        ]:
            assert select_model(3000, mode) == candidates[-1], f"mode={mode}"


# ---------------------------------------------------------------------------
# estimate_tokens
# ---------------------------------------------------------------------------

class TestEstimateTokens:
    def test_english_text(self):
        # 4 chars ≈ 1 token
        text = "a" * 400  # 400 chars → 100 tokens
        assert estimate_tokens(text) == 100

    def test_chinese_text(self):
        # 2 chars ≈ 1 token
        text = "中" * 400  # 400 Chinese chars → 200 tokens
        assert estimate_tokens(text) == 200

    def test_mixed_text(self):
        # "中a中a" → 2 Chinese + 2 others = 1 + 0.5 = 1.5 → 1
        result = estimate_tokens("中a中a")
        assert result == 1

    def test_empty_string(self):
        assert estimate_tokens("") == 0

    def test_boundary(self):
        # 500 Chinese = 250 tokens; 500 english = 125 tokens
        assert estimate_tokens("中" * 500) == 250
        assert estimate_tokens("a" * 500) == 125
