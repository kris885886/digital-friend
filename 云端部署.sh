#!/usr/bin/env bash
set -e

echo "=== Digital Friend 云端一键安装与启动 ==="

# 1. Install Docker if not installed
if ! command -v docker >/dev/null 2>&1; then
  echo "[1/3] 正在安装 Docker..."
  curl -fsSL https://get.docker.com | sh
  systemctl enable docker
  systemctl start docker
else
  echo "[1/3] Docker 已安装，跳过"
fi

# 2. Open port 8000 if ufw is enabled
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  echo "[2/3] 放行 8000 端口..."
  ufw allow 8000/tcp || true
else
  echo "[2/3] 无需额外配置 ufw 防火墙"
fi

# 3. Build and start 24/7 container (persists ./soul automatically!)
echo "[3/3] 正在构建并启动 24 小时后台服务..."
docker compose up -d --build

echo ""
echo "============================================"
echo "  ✅ 部署成功！你的数字朋友已 24 小时在线！"
echo "  打开浏览器访问: http://$(curl -s ifconfig.me):8000"
echo "============================================"
