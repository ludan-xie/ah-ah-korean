# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

「아아」(Ah-Ah) — 一个咖啡主题的韩语打字练习 Web 应用。前端单页面，Flask 后端 + SQLite 数据库，通过 DeepSeek API 提供 AI 生成练习素材和打字纠错分析。

## 启动方式

```bash
pip install -r requirements.txt
python app.py
# 服务器运行在 http://127.0.0.1:5000，debug 模式会自动重载
```

需要 `.env` 文件（已 gitignore）包含 `DEEPSEEK_API_KEY=sk-...`。AI 功能不可用时服务器仍可启动，本地素材库会兜底。

## 架构

```
app.py              — Flask 主程序：路由 + SQLite 初始化
ai_handler.py       — DeepSeek API 封装：素材生成 + 打字纠错
ah-ah.html          — 前端 SPA（单文件，含内联 JS）
style.css           — 前端样式
lyrics.json         — K-Pop 歌词本地素材库（按 difficulty/length 分类）
drama.json          — 韩剧台词本地素材库（同上）
data.db             — SQLite 数据库，存打字成绩记录
bg-coffee.jpg       — 背景图（~1.4MB）
```

### 路由

| 路由 | 方法 | 功能 |
|------|------|------|
| `/` | GET | 返回前端页面 |
| `/<path>` | GET | 静态文件服务 |
| `/api/save` | POST | 保存打字成绩（wpm, accuracy, time_spent） |
| `/api/generate` | POST | 生成韩语打字素材（优先本地库，缺失时调用 AI） |
| `/api/analyze` | POST | AI 对比原文和用户输入，返回纠错分析 |
| `/api/history` | GET | 返回历史打字记录 |

### AI 模块 (`ai_handler.py`)

使用 OpenAI 兼容客户端连接 DeepSeek API（`https://api.deepseek.com`）。两个入口函数：

- `get_korean_typing_content(difficulty, topic, length)` — 当 topic 为 `lyrics` 或 `drama` 时走本地 JSON 素材库；其他题材（daily, coffee, news）调用 DeepSeek 生成，带字数校验和最多 5 次重试。
- `analyze_typing_error(target_text, user_input)` — 韩语教授角色 prompt，重点检查助词、语尾敬语、连音化拼写错误。

## 已知问题

- **`app.py` 第 6 行和第 25 行重复创建了 `app = Flask(__name__)`**。第 10-16 行定义的 `index` 和 `static_files` 路由注册在第一个 app 实例上，该实例随后被覆盖丢弃。目前这些路由实际上不生效——页面能正常访问是因为后续没有覆盖到的地方可能仍被正确注册，但如果发现静态文件或首页无法访问，这是首要排查点。修复方式：删掉第二个 `app = Flask(__name__)` 并将路由定义移到 `CORS(app)` 之前。
- `requirements.txt` 列出了 `gunicorn`，但 `app.py` 没有 gunicorn 配置且仍使用 Flask 内置 dev server。生产部署前需要配置。
- `data.db` 被提交进了 git，包含历史测试数据。重置数据库只需删除 `data.db` 后重启服务器即可自动重建。
