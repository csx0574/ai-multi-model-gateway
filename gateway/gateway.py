"""
AI Multi-Model Gateway - 核心网关
自动路由 LLM 请求到性价比最高模型，成本可视化

Usage:
    uvicorn gateway:app --reload --port 3000
    modal deploy gateway:app  # 生产部署
"""

import os
import time
import sqlite3
import json
from pathlib import Path
from typing import Optional, Literal
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse
import httpx

app = FastAPI(title="AI Multi-Model Gateway")

# ============================================================
# 模型配置：模型ID → (provider, endpoint, price_per_1k_tokens)
# ============================================================
MODELS = {
    "gpt-4o": {
        "provider": "openai",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "price": 0.015,  # $0.015 / 1K tokens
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
        "price": 0.0,  # 本地免费
        "env_key": None,
    },
}

# 路由模式
ROUTING_MODES = {
    "cost": ["qwen3-8b", "glm-4-flash", "claude-3-haiku", "gpt-4o-mini", "claude-3-5-sonnet", "gpt-4o"],
    "speed": ["qwen3-8b", "gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"],
    "balanced": ["gpt-4o-mini", "claude-3-haiku", "glm-4-flash", "claude-3-5-sonnet", "gpt-4o"],
}

# ============================================================
# 数据库初始化
# ============================================================
DB_PATH = Path("data/usage.db")

def init_db():
    DB_PATH.parent.mkdir(exist_ok=True, parents=True)
    sqlite3.connect(DB_PATH).execute("""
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
    sqlite3.connect(DB_PATH).execute("""
        CREATE TABLE IF NOT EXISTS daily_summary (
            date TEXT PRIMARY KEY,
            total_requests INTEGER DEFAULT 0,
            total_cost REAL DEFAULT 0,
            total_tokens INTEGER DEFAULT 0
        )
    """)

init_db()

# ============================================================
# 工具函数
# ============================================================
def select_model(prompt_length: int, mode: str = "balanced") -> str:
    """根据提示词长度和路由模式选择模型"""
    if mode not in ROUTING_MODES:
        mode = "balanced"
    
    candidates = ROUTING_MODES[mode]
    
    # 简单规则：短提示词用便宜模型，长提示词用强模型
    if prompt_length < 500:
        return candidates[0]  # 最便宜的
    elif prompt_length < 2000:
        return candidates[min(2, len(candidates)-1)]
    else:
        return candidates[-1]  # 最强的

def estimate_tokens(text: str) -> int:
    """简单估算 token 数（中英文混合）"""
    # 中文约 2 字符 ≈ 1 token，英文约 4 字符 ≈ 1 token
    chinese_chars = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
    other_chars = len(text) - chinese_chars
    return int(chinese_chars * 0.5 + other_chars * 0.25)

def log_request(model: str, provider: str, prompt_tokens: int, completion_tokens: int, 
                cost: float, latency_ms: float, routing_mode: str):
    """记录请求到数据库"""
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """INSERT INTO requests 
           (model, provider, prompt_tokens, completion_tokens, cost, latency_ms, routing_mode)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (model, provider, prompt_tokens, completion_tokens, cost, latency_ms, routing_mode)
    )
    conn.commit()
    conn.close()

# ============================================================
# API 端点
# ============================================================
@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    """
    统一入口，兼容 OpenAI 格式
    支持自动路由或手动指定模型
    """
    body = await request.json()
    model = body.get("model", "gpt-4o")
    routing_mode = body.pop("_routing_mode", "manual")  # auto, cost, speed, balanced, manual
    
    # 自动路由模式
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
            # Anthropic 格式不同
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
    
    # 估算 token 和成本
    response_text = resp.text
    prompt_tokens = estimate_tokens(str(body.get("messages", "")))
    completion_tokens = estimate_tokens(response_text)
    cost = (prompt_tokens + completion_tokens) / 1000 * cfg["price"]
    
    # 异步记录（不阻塞响应）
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

@app.get("/v1/models")
async def list_models():
    """列出支持的模型"""
    return {
        "models": [
            {
                "id": mid,
                "provider": cfg["provider"],
                "price_per_1k": cfg["price"],
            }
            for mid, cfg in MODELS.items()
        ]
    }

@app.get("/dashboard")
async def dashboard():
    """简单仪表板数据"""
    conn = sqlite3.connect(DB_PATH)
    
    # 按模型统计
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
    
    # 今日统计
    today = conn.execute("""
        SELECT COUNT(*), SUM(cost), SUM(prompt_tokens + completion_tokens)
        FROM requests 
        WHERE date(created_at) = date('now')
    """).fetchone()
    
    # 本周趋势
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

@app.get("/health")
async def health():
    return {"status": "ok"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=3000)
