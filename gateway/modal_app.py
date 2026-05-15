#!/usr/bin/env python3
"""
AI Multi-Model Gateway - Modal 部署
透明代理：用户传自己的 API Key，Gateway 做路由 + 计费 + 流量管控

支持的模型列表（2026-05 更新）：
- OpenAI: GPT-4o, GPT-4o-mini, GPT-4-turbo, GPT-3.5-turbo
- Anthropic: Claude 3.5 Sonnet, Claude 3.5 Haiku, Claude 3 Opus, Claude 3 Sonnet
- Google Gemini: Gemini 2.0 Flash, Gemini 1.5 Flash, Gemini 1.5 Pro
- Mistral: mistral-large, mistral-small, codestral
- xAI: Grok-3, Grok-2
- DeepSeek: deepseek-chat, deepseek-coder, deepseek-reasoner
- 阿里云百炼: qwen-max, qwen-plus, qwen-turbo, yi-large
- 火山引擎豆包: doubao-pro, doubao-lite
- 腾讯混元: hunyuan-pro, hunyuan-standard, hunyuan-lite
- 百度文心: ernie-4.0, ernie-3.5, ernie-speed
- 智谱GLM: glm-4-32b, glm-z1-32b, glm-z1-rumination, glm-z1-9b, glm-4-9b (GLM-4-0414系列)
- Kimi/Moonshot: moonshot-v1-32k, moonshot-v1-128k, moonshot-v1-200k

Usage:
    modal deploy gateway/modal_app.py
"""

import modal
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse
import httpx
import os, time, sqlite3
from pathlib import Path
from typing import Literal

app = modal.App("ai-multi-model-gateway")
db_volume = modal.Volume.from_name("ai-gateway-db", create_if_missing=True)

image = (
    modal.Image.debian_slim()
    .pip_install("fastapi==0.115.0", "uvicorn[standard]==0.30.6", "httpx==0.27.2")
)


# ============================================================
# 模型配置表
# auth_mode: bearer | anthropic | google | qianfan | volceengine | hunyuan | dashscope | zhipu
# ============================================================
MODELS: dict[str, dict] = {
    # ---------- OpenAI ----------
    "gpt-4o": {
        "provider": "openai",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "auth": "bearer",
        "price": 2.50,   # per 1M input (参考价)
    },
    "gpt-4o-mini": {
        "provider": "openai",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "auth": "bearer",
        "price": 0.15,
    },
    "gpt-4-turbo": {
        "provider": "openai",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "auth": "bearer",
        "price": 10.00,
    },
    "gpt-3.5-turbo": {
        "provider": "openai",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "auth": "bearer",
        "price": 0.50,
    },

    # ---------- Anthropic ----------
    "claude-3.5-sonnet": {
        "provider": "anthropic",
        "endpoint": "https://api.anthropic.com/v1/messages",
        "auth": "anthropic",
        "price": 3.00,
    },
    "claude-3.5-haiku": {
        "provider": "anthropic",
        "endpoint": "https://api.anthropic.com/v1/messages",
        "auth": "anthropic",
        "price": 0.80,
    },
    "claude-3-opus": {
        "provider": "anthropic",
        "endpoint": "https://api.anthropic.com/v1/messages",
        "auth": "anthropic",
        "price": 15.00,
    },
    "claude-3-sonnet": {
        "provider": "anthropic",
        "endpoint": "https://api.anthropic.com/v1/messages",
        "auth": "anthropic",
        "price": 3.00,
    },

    # ---------- Google Gemini ----------
    "gemini-2.0-flash": {
        "provider": "google",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
        "auth": "google",
        "price": 0.0,
    },
    "gemini-1.5-flash": {
        "provider": "google",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent",
        "auth": "google",
        "price": 0.0,
    },
    "gemini-1.5-pro": {
        "provider": "google",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-pro:generateContent",
        "auth": "google",
        "price": 1.25,
    },

    # ---------- Mistral ----------
    "mistral-large": {
        "provider": "mistral",
        "endpoint": "https://api.mistral.ai/v1/chat/completions",
        "auth": "bearer",
        "price": 2.00,
    },
    "mistral-small": {
        "provider": "mistral",
        "endpoint": "https://api.mistral.ai/v1/chat/completions",
        "auth": "bearer",
        "price": 0.20,
    },
    "codestral": {
        "provider": "mistral",
        "endpoint": "https://api.mistral.ai/v1/chat/completions",
        "auth": "bearer",
        "price": 0.20,
    },

    # ---------- xAI ----------
    "grok-3": {
        "provider": "xai",
        "endpoint": "https://api.x.ai/v1/chat/completions",
        "auth": "bearer",
        "price": 5.00,
    },
    "grok-2": {
        "provider": "xai",
        "endpoint": "https://api.x.ai/v1/chat/completions",
        "auth": "bearer",
        "price": 5.00,
    },

    # ---------- DeepSeek ----------
    "deepseek-chat": {
        "provider": "deepseek",
        "endpoint": "https://api.deepseek.com/chat/completions",
        "auth": "bearer",
        "price": 0.27,
    },
    "deepseek-coder": {
        "provider": "deepseek",
        "endpoint": "https://api.deepseek.com/chat/completions",
        "auth": "bearer",
        "price": 0.27,
    },
    "deepseek-reasoner": {
        "provider": "deepseek",
        "endpoint": "https://api.deepseek.com/chat/completions",
        "auth": "bearer",
        "price": 0.55,
    },

    # ---------- 阿里云百炼 ----------
    "qwen-max": {
        "provider": "dashscope",
        "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "auth": "bearer",
        "price": 0.04,
    },
    "qwen-plus": {
        "provider": "dashscope",
        "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "auth": "bearer",
        "price": 0.001,
    },
    "qwen-turbo": {
        "provider": "dashscope",
        "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "auth": "bearer",
        "price": 0.0005,
    },
    "yi-large": {
        "provider": "dashscope",
        "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "auth": "bearer",
        "price": 0.02,
    },
    "glm-4-flash": {
        "provider": "dashscope",
        "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        "auth": "bearer",
        "price": 0.001,
    },

    # ---------- 火山引擎豆包 ----------
    "doubao-pro-32k": {
        "provider": "volceengine",
        "endpoint": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        "auth": "bearer",
        "price": 0.30,
    },
    "doubao-pro-128k": {
        "provider": "volceengine",
        "endpoint": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        "auth": "bearer",
        "price": 0.80,
    },
    "doubao-lite-32k": {
        "provider": "volceengine",
        "endpoint": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        "auth": "bearer",
        "price": 0.10,
    },

    # ---------- 腾讯混元 ----------
    "hunyuan-pro": {
        "provider": "hunyuan",
        "endpoint": "https://hunyuan.cloud.tencent.com/hyunapi/v1/chat/completions",
        "auth": "bearer",
        "price": 0.06,
    },
    "hunyuan-standard": {
        "provider": "hunyuan",
        "endpoint": "https://hunyuan.cloud.tencent.com/hyunapi/v1/chat/completions",
        "auth": "bearer",
        "price": 0.006,
    },
    "hunyuan-lite": {
        "provider": "hunyuan",
        "endpoint": "https://hunyuan.cloud.tencent.com/hyunapi/v1/chat/completions",
        "auth": "bearer",
        "price": 0.001,
    },

    # ---------- 百度文心 ----------
    "ernie-4.0-8k": {
        "provider": "qianfan",
        "endpoint": "https://qianfan.baidubce.com/v2/chat/completions",
        "auth": "bearer",
        "price": 0.12,
    },
    "ernie-4.0-32k": {
        "provider": "qianfan",
        "endpoint": "https://qianfan.baidubce.com/v2/chat/completions",
        "auth": "bearer",
        "price": 0.24,
    },
    "ernie-3.5-8k": {
        "provider": "qianfan",
        "endpoint": "https://qianfan.baidubce.com/v2/chat/completions",
        "auth": "bearer",
        "price": 0.008,
    },
    "ernie-speed-128k": {
        "provider": "qianfan",
        "endpoint": "https://qianfan.baidubce.com/v2/chat/completions",
        "auth": "bearer",
        "price": 0.004,
    },

    # ---------- 智谱GLM (GLM-4-0414系列 2025年4月) ----------
    # 旗舰对话模型
    "glm-4-32b": {
        "provider": "zhipu",
        "endpoint": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "auth": "bearer",
        "price": 0.10,
    },
    # 推理模型（对标 DeepSeek R1）
    "glm-z1-32b": {
        "provider": "zhipu",
        "endpoint": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "auth": "bearer",
        "price": 0.12,
    },
    # 深度研究推理（内置搜索工具，对标 OpenAI Deep Research）
    "glm-z1-rumination": {
        "provider": "zhipu",
        "endpoint": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "auth": "bearer",
        "price": 0.15,
    },
    # 轻量推理模型
    "glm-z1-9b": {
        "provider": "zhipu",
        "endpoint": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "auth": "bearer",
        "price": 0.02,
    },
    # 对话基座 9B
    "glm-4-9b": {
        "provider": "zhipu",
        "endpoint": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "auth": "bearer",
        "price": 0.005,
    },

    # ---------- Kimi / Moonshot ----------
    "moonshot-v1-32k": {
        "provider": "kimi",
        "endpoint": "https://api.moonshot.cn/v1/chat/completions",
        "auth": "bearer",
        "price": 0.012,
    },
    "moonshot-v1-128k": {
        "provider": "kimi",
        "endpoint": "https://api.moonshot.cn/v1/chat/completions",
        "auth": "bearer",
        "price": 0.06,
    },
    "moonshot-v1-200k": {
        "provider": "kimi",
        "endpoint": "https://api.moonshot.cn/v1/chat/completions",
        "auth": "bearer",
        "price": 0.12,
    },
    "moonshot-v1-8k": {
        "provider": "kimi",
        "endpoint": "https://api.moonshot.cn/v1/chat/completions",
        "auth": "bearer",
        "price": 0.006,
    },
}

# 路由优先级表
ROUTING_MODES: dict[str, list[str]] = {
    "cost":     ["glm-4-9b", "qwen-turbo", "moonshot-v1-8k", "ernie-speed-128k", "hunyuan-lite", "deepseek-chat", "mistral-small", "claude-3.5-haiku", "doubao-lite-32k", "gpt-4o-mini", "glm-z1-9b", "yi-large", "qwen-plus", "moonshot-v1-32k", "hunyuan-standard", "ernie-3.5-8k", "doubao-pro-32k", "codestral", "claude-3.5-sonnet", "gpt-4o", "mistral-large", "grok-2", "glm-4-32b", "moonshot-v1-128k", "ernie-4.0-8k", "qwen-max", "gemini-1.5-pro", "glm-z1-32b", "deepseek-reasoner", "hunyuan-pro", "doubao-pro-128k", "glm-z1-rumination", "grok-3", "moonshot-v1-200k", "ernie-4.0-32k", "claude-3-opus"],
    "speed":    ["gpt-4o-mini", "claude-3.5-haiku", "mistral-small", "glm-4-9b", "doubao-lite-32k", "moonshot-v1-8k", "qwen-turbo", "ernie-speed-128k", "hunyuan-lite", "deepseek-chat", "gpt-3.5-turbo", "doubao-pro-32k", "codestral", "claude-3.5-sonnet", "moonshot-v1-32k", "yi-large", "qwen-plus", "hunyuan-standard", "ernie-3.5-8k", "mistral-large", "gpt-4-turbo", "deepseek-coder", "claude-3-sonnet", "gemini-2.0-flash", "grok-2", "qwen-max", "moonshot-v1-128k", "ernie-4.0-8k", "gemini-1.5-flash", "hunyuan-pro", "doubao-pro-128k", "glm-4-32b", "moonshot-v1-200k", "glm-z1-32b", "glm-z1-rumination", "grok-3", "claude-3-opus"],
    "balanced": ["gpt-4o-mini", "claude-3.5-haiku", "deepseek-chat", "glm-4-9b", "mistral-small", "doubao-pro-32k", "moonshot-v1-32k", "yi-large", "qwen-plus", "claude-3.5-sonnet", "gpt-4o", "mistral-large", "grok-2", "moonshot-v1-128k", "ernie-4.0-8k", "qwen-max", "gemini-1.5-pro", "glm-4-32b", "glm-z1-32b", "deepseek-reasoner", "hunyuan-pro", "doubao-pro-128k", "glm-z1-rumination", "grok-3", "moonshot-v1-200k", "ernie-4.0-32k", "claude-3-opus"],
}

# ============================================================
# 工具函数
# ============================================================
def estimate_tokens(text: str) -> int:
    return int(sum(1 for c in text if '\u4e00' <= c <= '\u9fff') * 0.5 + len(text) * 0.25)


def select_model(prompt_length: int, mode: str = "balanced") -> str:
    candidates = ROUTING_MODES.get(mode, ROUTING_MODES["balanced"])
    if prompt_length < 500:
        return candidates[0]
    elif prompt_length < 2000:
        return candidates[min(2, len(candidates) - 1)]
    return candidates[-1]


def build_headers(cfg: dict, auth_value: str) -> dict:
    """根据 auth 模式构建转发 headers"""
    auth = cfg["auth"]
    headers = {"content-type": "application/json"}

    if auth == "bearer":
        headers["authorization"] = auth_value
    elif auth == "anthropic":
        headers["x-api-key"] = auth_value
        headers["anthropic-version"] = "2023-06-01"
    elif auth == "google":
        # Google 用 API key 作为 query param，在 URL 中处理
        pass
    elif auth == "qianfan":
        headers["authorization"] = auth_value
    elif auth == "hunyuan":
        headers["authorization"] = auth_value
    elif auth == "volceengine":
        headers["authorization"] = auth_value
    elif auth == "dashscope":
        headers["authorization"] = auth_value
    elif auth == "zhipu":
        headers["authorization"] = auth_value
    else:
        headers["authorization"] = auth_value

    return headers


def get_auth_from_request(request: Request, cfg: dict) -> str:
    """从请求中提取 API key"""
    auth = request.headers.get("authorization", "")
    google_key = request.headers.get("x-google-api-key", "")

    if not auth and not google_key:
        raise HTTPException(401, detail="缺少认证信息，请提供 Authorization header")

    auth_val = auth.removeprefix("Bearer ").removeprefix("bearer ")
    if not auth_val and google_key:
        auth_val = google_key

    return auth_val


def build_request_body(cfg: dict, body: dict, model: str) -> dict:
    """根据不同 provider 构建请求体"""
    provider = cfg["provider"]

    if provider == "anthropic":
        return {
            "model": model,
            "messages": body.get("messages", []),
            "max_tokens": body.get("max_tokens", 4096),
            "stream": body.get("stream", False),
        }
    elif provider == "google":
        # Google Gemini 格式
        return {
            "contents": _convert_to_gemini_format(body.get("messages", [])),
            "generationConfig": {
                "maxOutputTokens": body.get("max_tokens", 2048),
                "temperature": body.get("temperature", 0.7),
            },
        }
    elif provider == "hunyuan":
        # 混元 API
        return {
            "model": model,
            "messages": body.get("messages", []),
            "stream": body.get("stream", False),
        }
    else:
        # 标准 OpenAI ChatCompletions 格式
        return body


def _convert_to_gemini_format(messages: list) -> list:
    """将 OpenAI messages 格式转换为 Gemini format"""
    contents = []
    for msg in messages:
        role = msg.get("role", "user")
        if role == "assistant":
            role = "model"
        elif role == "system":
            role = "user"
        parts = [{"text": msg.get("content", "")}]
        contents.append({"role": role, "parts": parts})
    return contents


# ============================================================
# FastAPI App
# ============================================================
fa = FastAPI(title="AI Multi-Model Gateway")
DB_PATH = Path("/data/usage.db")


@fa.on_event("startup")
def startup():
    DB_PATH.parent.mkdir(exist_ok=True, parents=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""CREATE TABLE IF NOT EXISTS requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT, model TEXT, provider TEXT,
        prompt_tokens INTEGER DEFAULT 0, completion_tokens INTEGER DEFAULT 0,
        cost REAL DEFAULT 0, latency_ms REAL DEFAULT 0, routing_mode TEXT DEFAULT 'manual',
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS daily_summary (
        date TEXT PRIMARY KEY, total_requests INTEGER DEFAULT 0,
        total_cost REAL DEFAULT 0, total_tokens INTEGER DEFAULT 0)""")
    conn.commit(); conn.close()


def log_request(model, provider, prompt_tokens, completion_tokens, cost, latency_ms, routing_mode):
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""INSERT INTO requests (model, provider, prompt_tokens, completion_tokens, cost, latency_ms, routing_mode)
        VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (model, provider, prompt_tokens, completion_tokens, cost, latency_ms, routing_mode))
    conn.commit(); conn.close()


@fa.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    model = body.pop("model", None)
    routing_mode = body.pop("_routing_mode", "manual")

    # 自动路由
    if model == "auto" or routing_mode != "manual":
        prompt_text = str(body.get("messages", ""))
        model = select_model(estimate_tokens(prompt_text), routing_mode if routing_mode != "manual" else "balanced")

    if model not in MODELS:
        available = ", ".join(sorted(MODELS.keys()))
        raise HTTPException(400, detail=f"不支持的模型: {model}，可用: {available}")

    cfg = MODELS[model]
    auth_value = get_auth_from_request(request, cfg)

    # 构建请求体
    req_body = build_request_body(cfg, body, model)
    headers = build_headers(cfg, auth_value)

    # Google 特殊：API key 放 query param
    url = cfg["endpoint"]
    if cfg["auth"] == "google":
        url = f"{url}?key={auth_value}"
        headers.pop("content-type", None)
        headers["x-goog-api-key"] = auth_value

    start_time = time.time()

    try:
        async with httpx.AsyncClient(timeout=180) as client:
            resp = await client.request(
                method="POST",
                url=url,
                headers=headers,
                json=req_body,
            )
    except httpx.TimeoutException:
        raise HTTPException(504, detail="上游请求超时")
    except Exception as e:
        raise HTTPException(502, detail=f"上游请求失败: {str(e)}")

    latency_ms = (time.time() - start_time) * 1000
    response_text = resp.text

    # 估算 token
    prompt_tokens = estimate_tokens(str(body.get("messages", "")))
    completion_tokens = estimate_tokens(response_text)
    cost = (prompt_tokens + completion_tokens) / 1000 * cfg["price"]

    log_request(model, cfg["provider"], prompt_tokens, completion_tokens, cost, latency_ms, routing_mode)

    return StreamingResponse(
        iter([response_text]),
        media_type="application/json",
        headers={
            "X-Model": model,
            "X-Provider": cfg["provider"],
            "X-Cost": f"{cost:.6f}",
            "X-Latency-Ms": f"{latency_ms:.0f}",
        }
    )


@fa.get("/v1/models")
async def list_models():
    return {
        "models": [
            {
                "id": mid,
                "provider": cfg["provider"],
                "auth": cfg["auth"],
                "price_per_1m_input": cfg["price"],
            }
            for mid, cfg in MODELS.items()
        ]
    }


@fa.get("/v1/providers")
async def list_providers():
    """按 provider 分组列出所有模型"""
    providers: dict[str, list] = {}
    for mid, cfg in MODELS.items():
        p = cfg["provider"]
        if p not in providers:
            providers[p] = []
        providers[p].append({"id": mid, "price_per_1m": cfg["price"]})
    return {"providers": providers}


@fa.get("/dashboard")
async def dashboard():
    conn = sqlite3.connect(str(DB_PATH))
    by_model = conn.execute("""SELECT model, provider, COUNT(*), SUM(prompt_tokens), SUM(completion_tokens),
        SUM(cost), AVG(latency_ms) FROM requests GROUP BY model ORDER BY total_cost DESC""").fetchall()
    today = conn.execute("""SELECT COUNT(*), SUM(cost), SUM(prompt_tokens + completion_tokens)
        FROM requests WHERE date(created_at) = date('now')""").fetchone()
    week = conn.execute("""SELECT date(created_at), SUM(cost) FROM requests
        WHERE created_at >= datetime('now', '-7 days') GROUP BY date(created_at) ORDER BY date(created_at)""").fetchall()
    conn.close()
    return {
        "total_models": len(MODELS),
        "today": {"requests": today[0] or 0, "cost": round(today[1] or 0, 6), "tokens": today[2] or 0},
        "by_model": [
            {"model": r[0], "provider": r[1], "requests": r[2], "prompt_tokens": r[3] or 0,
             "completion_tokens": r[4] or 0, "total_cost": round(r[5] or 0, 6), "avg_latency_ms": round(r[6] or 0, 0)}
            for r in by_model
        ],
        "week_trend": [{"date": r[0], "cost": round(r[1] or 0, 6)} for r in week],
    }


@fa.get("/health")
async def health():
    return {"status": "ok", "models_count": len(MODELS)}


# ============================================================
# Modal 部署
# ============================================================
@app.function(image=image, volumes={"/data": db_volume})
@modal.asgi_app(label="gateway")
def create_asgi() -> FastAPI:
    return fa
