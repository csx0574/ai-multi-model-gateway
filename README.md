# AI Multi-Model Gateway

> 🚀 Auto Company 第一个产品：多模型路由与成本优化网关

**用最性价比的方式调用 LLM，自动路由、成本可视化**

## 特性

- **统一入口**：一个 API 端点，替代多个模型 SDK
- **自动路由**：根据提示词复杂度自动选择最优模型
- **成本追踪**：请求级成本记录，实时仪表板
- **OpenAI 兼容**：零改动迁移已有代码

## 快速开始

### 1. 安装

```bash
git clone https://github.com/your-username/auto-company.git
cd auto-company/gateway
pip install -r requirements.txt
```

### 2. 配置

```bash
cp .env.example .env
# 编辑 .env 填入你的 API Keys
```

### 3. 运行

```bash
uvicorn gateway:app --reload --port 3000
```

访问 http://localhost:3000/dashboard 查看成本仪表板

### Docker 部署

```bash
cd docker
docker-compose up -d
```

## API 使用

### 手动指定模型

```bash
curl -X POST http://localhost:3000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o",
    "messages": [{"role": "user", "content": "Hello!"}]
  }'
```

### 自动路由（推荐）

```bash
curl -X POST http://localhost:3000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "auto",
    "messages": [{"role": "user", "content": "Hello!"}]
  }'
```

### 指定路由模式

```bash
# 成本优先（最便宜）
curl -X POST http://localhost:3000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "auto",
    "_routing_mode": "cost",
    "messages": [{"role": "user", "content": "Hello!"}]
  }'

# 速度优先
curl -X POST http://localhost:3000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "auto",
    "_routing_mode": "speed",
    "messages": [{"role": "user", "content": "Hello!"}]
  }'
```

## 支持的模型

| 模型 | 提供商 | 价格 ($/1K tokens) |
|------|--------|-------------------|
| gpt-4o | OpenAI | $0.015 |
| gpt-4o-mini | OpenAI | $0.00015 |
| claude-3-5-sonnet | Anthropic | $0.008 |
| claude-3-haiku | Anthropic | $0.0008 |
| glm-4-flash | 阿里云百炼 | $0.001 |
| qwen3-8b | Ollama (本地) | $0.00 |

## 架构

```
Client → Gateway (FastAPI) → [OpenAI / Anthropic / 百炼 / Ollama]
              ↓
         SQLite (成本记录)
              ↓
         Dashboard (HTMX)
```

## Roadmap

- [ ] Modal 部署版本
- [ ] Redis 缓存层
- [ ] 智能路由（基于 LLM 分类）
- [ ] 企业级功能（多项目、团队管理）

## License

MIT
