#!/bin/bash
#
# AI Multi-Model Gateway - Modal 部署脚本
#
# Usage:
#   ./deploy.sh [dev|prod]
#

set -e

APP_NAME="ai-multi-model-gateway"
GATEWAY_DIR="$(cd "$(dirname "$0")" && pwd)"

# 颜色输出
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}╔════════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║     AI Multi-Model Gateway - Modal 部署脚本            ║${NC}"
echo -e "${GREEN}╚════════════════════════════════════════════════════════╝${NC}"
echo ""

# ========== 环境检查 ==========
echo -e "${YELLOW}📦 检查环境...${NC}"

# 检查 Python
if ! command -v python3 &> /dev/null; then
    echo -e "${RED}❌ 需要 Python 3.8+${NC}"
    exit 1
fi
echo "   Python: $(python3 --version)"

# 检查 Modal
if ! command -v modal &> /dev/null; then
    echo -e "${YELLOW}⚠️  Modal 未安装，正在安装...${NC}"
    pip install modal -q
fi
echo "   Modal: $(modal --version 2>/dev/null || echo 'installed')"

# ========== 检查 .env 配置 ==========
echo ""
echo -e "${YELLOW}🔐 检查环境变量配置...${NC}"

if [ ! -f "$GATEWAY_DIR/.env" ]; then
    if [ -f "$GATEWAY_DIR/.env.example" ]; then
        echo -e "${YELLOW}⚠️  .env 文件不存在，从 .env.example 创建...${NC}"
        cp "$GATEWAY_DIR/.env.example" "$GATEWAY_DIR/.env"
        echo -e "${RED}⚠️  请编辑 $GATEWAY_DIR/.env 填入 API Keys${NC}"
        exit 1
    else
        echo -e "${RED}❌ 缺少 .env 配置文件${NC}"
        exit 1
    fi
fi

# 加载环境变量
export $(grep -v '^#' "$GATEWAY_DIR/.env" | grep -v '^$' | xargs)

# ========== Volume 准备 ==========
echo ""
echo -e "${YELLOW}💾 准备持久化存储卷...${NC}"
modal volume create ai-gateway-db 2>/dev/null || echo "   Volume 已存在"

# ========== 部署 ==========
echo ""
echo -e "${GREEN}🚀 开始部署到 Modal...${NC}"
echo "   应用名称: $APP_NAME"
echo "   部署文件: $GATEWAY_DIR/modal_app.py"
echo ""

cd "$GATEWAY_DIR"
modal deploy modal_app.py

# ========== 部署结果 ==========
echo ""
echo -e "${GREEN}╔════════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║                  ✅ 部署完成！                          ║${NC}"
echo -e "${GREEN}╚════════════════════════════════════════════════════════╝${NC}"
echo ""
echo -e "${YELLOW}📍 API 端点:${NC}"
echo "   https://modal-com--ai-multi-model-gateway-fastapi-app.modal.run"
echo ""
echo -e "${YELLOW}📊 Dashboard:${NC}"
echo "   https://modal-com--ai-multi-model-gateway-fastapi-app.modal.run/dashboard"
echo ""
echo -e "${YELLOW}📋 API 文档:${NC}"
echo "   https://modal-com--ai-multi-model-gateway-fastapi-app.modal.run/docs"
echo ""
echo -e "${YELLOW}🧪 测试命令:${NC}"
cat << EOF
curl -X POST "https://modal-com--ai-multi-model-gateway-fastapi-app.modal.run/v1/chat/completions" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "auto",
    "messages": [{"role": "user", "content": "Hello!"}]
  }'
EOF
echo ""
echo -e "${YELLOW}💰 费用提示:${NC}"
echo "   Modal Free Tier: 每月 $15 免费额度"
echo "   不用时运行: modal app stop $APP_NAME"
echo ""
echo -e "${YELLOW}📋 管理命令:${NC}"
echo "   modal app list              # 查看部署状态"
echo "   modal app stop $APP_NAME     # 停止应用"
echo "   modal logs $APP_NAME         # 查看日志"
echo ""
