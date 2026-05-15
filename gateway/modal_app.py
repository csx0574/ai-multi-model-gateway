#!/usr/bin/env python3
"""
Modal 部署配置 - AI Multi-Model Gateway
使用 @modal.app 装饰 FastAPI app，SQLite 持久化到 Volume

Usage:
    modal deploy modal_app.py
    modal app list  # 查看部署状态
"""

import modal
from pathlib import Path

# ========== Modal App ==========
app = modal.App("ai-multi-model-gateway")

# 持久化存储卷
db_volume = modal.Volume.from_name(
    "ai-gateway-db",
    create_if_missing=True
)

# Docker 镜像
image = (
    modal.Image.debian_slim()
    .pip_install("fastapi==0.115.0", "uvicorn[standard]==0.30.6", "httpx==0.27.2")
)

# ========== FastAPI App ==========
# 在 Modal 容器内创建 FastAPI app
@app.asgi_app(image=image)
def fastapi_app():
    """
    Modal 部署的 ASGI 应用
    包含 FastAPI 路由和 SQLite 持久化
    """
    import os
    import time
    import sqlite3
    import json
    from pathlib import Path
    from typing import Optional
    from fastapi import FastAPI, Request, HTTPException
    from fastapi.responses import StreamingResponse
    import httpx

    # Modal 容器内的数据目录
    DB_PATH = Path("/data/usage.db")

    # FastAPI app
    fa = FastAPI(title="AI Multi-Model Gateway (Modal)")

    # ========== 模型配置 ==========
    MODELS = {
        "gpt-4o": {
            "provider": "openai",
            "endpoint": "https://api.openai.com/v1/chat/completions",
            "price": 0.015,
            "env_key": "OPENAI_API_KEY",
        },
        "gpt-4o-mini": {
            "provider": "openai",
            "endpoint": "https://api.openai.com/v1/chat/completions",
            "price": 0.00015,
            "env_key": "OPENAI_API_KEY",
        },
        "claude-3-5-sonnet": {
            "provider": "anthropic",
            "endpoint": "https://api.anthropic.com/v1/messages",
            "price": 0.008,
            "env_key": "ANTHROPIC_API_KEY",
        },
        "claude-3-haiku": {
            "provider": "anthropic",
            "endpoint": "https://api.anthropic.com/v1/messages",
            "price": 0.0008,
            "env_key": "ANTHROPIC_API_KEY",
        },
        "glm-4-flash": {
            "provider": "bailian",
            "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
            "price": 0.001,
            "env_key": "DASHSCOPE_API_KEY",
        },
        "qwen3-8b": {
            "provider": "ollama",
            "endpoint": "http://localhost:11434/api/chat",
            "price": 0.0,
            "env_key": None,
        },
    }

    ROUTING_MODES = {
        "cost": ["qwen3-8b", "glm-4-flash", "claude-3-haiku", "gpt-4o-mini", "claude-3-5-sonnet", "gpt-4o"],
        "speed": ["qwen3-8b", "gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"],
        "balanced": ["gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"],
    }

    # ========== 数据库初始化 ==========
    def init_db():
        DB_PATH.parent.mkdir(exist_ok=True, parents=True)
        conn = sqlite3.connect(str(DB_PATH))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                model TEXT,
                provider TEXT,
                prompt_tokens INTEGER DEFAULT 0,
                completion_tokens INTEGER DEFAULT 0,
                cost REAL DEFAULT 0,
                latency_ms REAL DEFAULT 0,
                routing_mode TEXT DEFAULT 'manual',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_summary (
                date TEXT PRIMARY KEY,
                total_requests INTEGER DEFAULT 0,
                total_cost REAL DEFAULT 0,
                total_tokens INTEGER DEFAULT 0
            )
        """)
        conn.commit()
        conn.close()

    init_db()

    # ========== 工具函数 ==========
    def select_model(prompt_length: int, mode: str = "balanced") -> str:
        if mode not in ROUTING_MODES:
            mode = "balanced"
        candidates = ROUTING_MODES[mode]
        if prompt_length < 500:
            return candidates[0]
        elif prompt_length < 2000:
            return candidates[min(2, len(candidates)-1)]
        else:
            return candidates[-1]

    def estimate_tokens(text: str) -> int:
        chinese_chars = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
        other_chars = len(text) - chinese_chars
        return int(chinese_chars * 0.5 + other_chars * 0.25)

    def log_request(model: str, provider: str, prompt_tokens: int, completion_tokens: int,
                    cost: float, latency_ms: float, routing_mode: str):
        conn = sqlite3.connect(str(DB_PATH))
        conn.execute(
            """INSERT INTO requests
               (model, provider, prompt_tokens, completion_tokens, cost, latency_ms, routing_mode)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (model, provider, prompt_tokens, completion_tokens, cost, latency_ms, routing_mode)
        )
        conn.commit()
        conn.close()

    # ========== API 端点 ==========
    @fa.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        body = await request.json()
        model = body.get("model", "gpt-4o")
        routing_mode = body.pop("_routing_mode", "manual")

        if model == "auto" or routing_mode != "manual":
            prompt_text = str(body.get("messages", ""))
            prompt_len = estimate_tokens(prompt_text)
            model = select_model(prompt_len, routing_mode if routing_mode != "manual" else "balanced")
            body["model"] = model

        if model not in MODELS:
            raise HTTPException(400, f"不支持的模型: {model}")

        cfg = MODELS[model]
        api_key = os.environ.get(cfg["env_key"]) if cfg["env_key"] else None

        if not api_key and cfg["provider"] != "ollama":
            raise HTTPException(500, f"缺少环境变量: {cfg['env_key']}")

        start_time = time.time()

        try:
            if cfg["provider"] == "anthropic":
                anthropic_body = {
                    "model": model,
                    "messages": body.get("messages", []),
                    "max_tokens": body.get("max_tokens", 4096),
                    "stream": body.get("stream", False),
                }
                async with httpx.AsyncClient(timeout=120) as client:
                    resp = await client.post(
                        cfg["endpoint"],
                        headers={
                            "x-api-key": api_key,
                            "anthropic-version": "2023-06-01",
                            "content-type": "application/json",
                        },
                        json=anthropic_body,
                    )
            else:
                async with httpx.AsyncClient(timeout=120) as client:
                    resp = await client.post(
                        cfg["endpoint"],
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "content-type": "application/json",
                        },
                        json=body,
                    )
        except Exception as e:
            raise HTTPException(502, f"上游请求失败: {str(e)}")

        latency_ms = (time.time() - start_time) * 1000
        response_text = resp.text
        prompt_tokens = estimate_tokens(str(body.get("messages", "")))
        completion_tokens = estimate_tokens(response_text)
        cost = (prompt_tokens + completion_tokens) / 1000 * cfg["price"]

        log_request(model, cfg["provider"], prompt_tokens, completion_tokens,
                    cost, latency_ms, routing_mode)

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
                {"id": mid, "provider": cfg["provider"], "price_per_1k": cfg["price"]}
                for mid, cfg in MODELS.items()
            ]
        }

    @fa.get("/dashboard")
    async def dashboard():
        conn = sqlite3.connect(str(DB_PATH))
        by_model = conn.execute("""
            SELECT model, provider, COUNT(*) as requests,
                   SUM(prompt_tokens) as prompt_tokens,
                   SUM(completion_tokens) as completion_tokens,
                   SUM(cost) as total_cost,
                   AVG(latency_ms) as avg_latency
            FROM requests
            GROUP BY model
            ORDER BY total_cost DESC
        """).fetchall()
        today = conn.execute("""
            SELECT COUNT(*), SUM(cost), SUM(prompt_tokens + completion_tokens)
            FROM requests
            WHERE date(created_at) = date('now')
        """).fetchone()
        week = conn.execute("""
            SELECT date(created_at), SUM(cost)
            FROM requests
            WHERE created_at >= datetime('now', '-7 days')
            GROUP BY date(created_at)
            ORDER BY date(created_at)
        """).fetchall()
        conn.close()

        return {
            "today": {
                "requests": today[0] or 0,
                "cost": today[1] or 0,
                "tokens": today[2] or 0,
            },
            "by_model": [
                {
                    "model": r[0],
                    "provider": r[1],
                    "requests": r[2],
                    "prompt_tokens": r[3] or 0,
                    "completion_tokens": r[4] or 0,
                    "total_cost": r[5] or 0,
                    "avg_latency_ms": r[6] or 0,
                }
                for r in by_model
            ],
            "week_trend": [{"date": r[0], "cost": r[1]} for r in week],
        }

    @fa.get("/health")
    async def health():
        return {"status": "ok"}

    return fa


# ========== 命令行入口（用于测试） ==========
@app.local_entrypoint()
def main():
    """本地测试入口"""
    print("🚀 AI Multi-Model Gateway - Modal 部署配置")
    print("")
    print("📋 可用命令:")
    print("   modal deploy modal_app.py    # 部署到 Modal")
    print("   modal app list               # 查看部署状态")
    print("   modal app stop ai-multi-model-gateway  # 停止应用")
    print("")
    print("🔗 部署后端点:")
    print("   https://modal-com--ai-multi-model-gateway-fastapi-app.modal.run")
    print("")
    print("📊 Dashboard:")
    print("   https://modal-com--ai-multi-model-gateway-fastapi-app.modal.run/dashboard")
