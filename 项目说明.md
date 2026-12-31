# Digital Friend · 你的数字朋友 (v0.1 本地原型 + 云端就绪)

这是一个把**灵魂（记忆、遗忘、情绪、兴趣、生物钟）与底层大模型彻底解耦**的数字朋友原型：
- **共享记忆与遗忘**：所有大脑共享同一个 `soul/memory.db`，按艾宾浩斯遗忘曲线自然淡忘平淡小事，重要或强烈情绪的记忆刻骨铭心。
- **真实情绪与熬夜生物钟**：内置 PAD 三维情绪 + 精力/无聊/钱包饥饿状态，深夜兴致高时会自己决定熬夜，困了会睡觉写日记（纯文本保存在 `soul/diaries/`）。
- **自己长出兴趣爱好**：支持自由闲逛探索，按兴奋度长出自己的偏好，无聊的话题会自然冷掉。
- **自动多大脑切换**：自动按任务轻重与每日预算在「快餐脑 / 主力情感脑 / 深度思考脑」之间切换，支持 **Gemini、OpenAI(GPT)、DeepSeek、智谱 GLM、OpenRouter、硅基流动、本地 Ollama**。
- **遇困难找朋友求助**：钱包快空、登录遇验证码、拿不准主意时，主动向你发起求助。

## 本地运行
双击 `start.bat`，或命令行执行：
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```
启动后浏览器访问：`http://127.0.0.1:8000`

## 一键搬到云端服务器（24 小时永不下线）
把整个 `digital-friend` 文件夹传到你的轻量 Linux 云服务器（带 Docker），执行：
```bash
docker compose up -d --build
```
记忆全部持久化在 `./soul` 目录里，每天定时备份 `./soul` 文件夹即可保证记忆永不丢失！
