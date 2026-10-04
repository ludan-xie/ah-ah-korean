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
app.py                       — Flask 主程序：路由 + SQLite 初始化 + 用户会话
wsgi.py                      — WSGI 入口（线上 gunicorn 用）
src/ai_handler.py            — DeepSeek API 封装：素材生成 + 咖啡师对话 + 打字纠错
src/text_normalize.py        — 素材字符归一化（键盘打不出的标点/汉字 → 可输入形式）
src/tts.py                   — 服务端语音合成（朗读兜底，edge-tts + 磁盘缓存）
templates/ah-ah.html         — 前端 SPA（单文件，含内联 JS）
static/css/style.css         — 前端样式
static/images/bg-coffee.jpg  — 背景图（~1.4MB）
data/lyrics.json             — K-Pop 歌词本地素材库（按 difficulty/length 分类）
data/drama.json              — 韩剧台词本地素材库（同上）
data/topik.json              — TOPIK 风格素材库（同上）
data/news.json               — 韩联社新闻标题库（服务器 cron 每天更新，见 DEPLOY.md）
scripts/                     — 素材脚本：fetch_news / import_docs / clean_materials / prewarm_tts
instance/data.db             — SQLite 数据库（gitignore，启动时自动创建）
instance/secret_key          — Flask session 密钥（gitignore，首次运行自动生成）
instance/tts_cache/          — 朗读音频缓存（gitignore，删了会自动重建）
deploy/                      — 线上配置存档，见 DEPLOY.md
tests/test_app.py            — 测试
```

`instance/` 和 `*.db` 都在 gitignore 里，重置数据库删掉 `instance/data.db` 重启即可自动重建。

### 路由

标 🔒 的需要登录（`@login_required`，未登录返回 401）。

| 路由 | 方法 | 功能 |
|------|------|------|
| `/` | GET | 返回前端页面（`templates/ah-ah.html`） |
| `/<path>` | GET | 静态文件服务（从 `static/`） |
| `/api/register` | POST | 注册，成功后自动登录 |
| `/api/login` | POST | 登录，session 保持 30 天 |
| `/api/logout` | POST | 登出 |
| `/api/me` | GET | 查询当前登录状态 |
| `/api/generate` | POST | 生成韩语打字素材（优先本地库，无匹配时调用 AI） |
| `/api/tts` | GET/POST | 朗读音频（服务端 TTS 兜底；GET 给前端 `<audio>`，POST 给运维 curl） |
| `/api/chat` | POST | AI 咖啡师对话（带练习句上下文 + 历史消息） |
| `/api/analyze` | POST | AI 对比原文和用户输入，返回纠错分析 |
| `/api/save` | POST | 🔒 保存打字成绩 |
| `/api/history` | GET | 🔒 返回本人历史打字记录 |
| `/api/history/<id>` | DELETE | 🔒 删除本人某条记录 |
| `/api/progress` | GET | 🔒 读取最佳成绩与练习天数 |
| `/api/progress` | POST | 🔒 写入进度（upsert） |

### AI 模块 (`src/ai_handler.py`)

使用 OpenAI 兼容客户端连接 DeepSeek API（`https://api.deepseek.com`）。三个入口函数：

- `get_korean_typing_content(difficulty, topic, length)` — topic 为 `lyrics` / `drama` / `topik` 时优先查本地 JSON 素材库（难度、长度标注、实际字数三者都匹配才算命中）；无命中或其他题材（daily, coffee, news）调用 DeepSeek 生成，带字数校验和最多 5 次重试，失败后多级兜底到硬编码文本。用 `deepseek-v4-flash`，不设 `max_tokens`。
- `chat_with_barista(user_message, context_text, chat_history)` — AI 咖啡师对话，中韩双语讲解韩语语法词汇。可带当前练习句作上下文、最近 10 轮历史。用 `deepseek-chat`。
- `analyze_typing_error(target_text, user_input)` — 韩语教授角色 prompt，重点检查助词、语尾敬语、连音化拼写错误。

素材长度标准与前端标签一致：短句 5-25 字，长句 25-50 字。

### 朗读（`src/tts.py` + 前端 `ah-ah.html` 朗读区块）

原生 Web Speech API 优先；**微信内置浏览器（X5/XWeb）不实现该 API**、部分设备没有韩语音色、
语音引擎假死——这三种情况前端自动改播服务端合成音频（`GET /api/tts?text=...`，
浏览器还有 HTTP 缓存）。后端用 edge-tts（微软免 key 接口，`ko-KR-SunHiNeural`），
合成结果缓存在 `instance/tts_cache/`，换供应商只改 `src/tts.py` 的
`_synthesize_to_file()` 和 `PROVIDER_TAG`（缓存键带供应商标签，不会串音色）。

前端两个不能碰的约束：① `primeAudio()` 必须在点击处理器的**同步段**调用（iOS/微信
要求手势内解锁音频元素）；② 所有朗读异步续点都有 `speakSeq` 代际守卫，重构时别丢。

## 部署

线上跑在腾讯云 Ubuntu 上：systemd 服务 `ahah.service` + gunicorn + unix socket + nginx。
更新流程、故障排查、从零重建的完整步骤见 **[DEPLOY.md](DEPLOY.md)**。

更新线上代码就一条命令：

```bash
cd ~/ah-ah-korean && git pull origin main && sudo systemctl restart ahah
```

两个必须知道的约束：

- `src/ai_handler.py` 等模块在进程启动时被 import，**改了必须重启服务才生效**，只 pull 没用。
- **绝不要在服务器上手动执行 `gunicorn` 命令**。会和 systemd 管理的实例抢同一个 unix socket，后启动的把先启动的顶掉，导致「服务 active、重启也成功、但改动就是不生效」。

## 已知问题

- 调用 DeepSeek 时**不要给推理型模型（`deepseek-v4-flash`）设小的 `max_tokens`**：思维链会吃光预算，`content` 返回空串且 `finish_reason=length`，接口是 200 成功但正文为空，错误会被静默吞掉。对话已改用 `deepseek-chat`。新增 AI 调用时应显式检查 content 是否为空并当作失败处理。
- `deploy/gunicorn.conf.py` 和 `deploy/ahah.service` 是服务器配置的**存档副本**，服务器上用的是它自己那两份（未纳入 git）。在服务器上改了配置记得同步回仓库。
- nginx 配置尚未纳入 git，换机器时需要重新编写。
- 朗读的服务端兜底依赖 edge-tts，**国内 IP 有 403 限流风险**：处置顺序（升级库 → 校时钟 → 降速 → 换供应商）和冒烟测试见 DEPLOY.md。`instance/tts_cache/` 是合成缓存，删了会重建，但别当垃圾清（预热过的素材靠它秒回）。
- 前端 `ah-ah.html` 的 `TYPING_MAP` 与 `src/text_normalize.py` 的 `MAP` 是**两份手工维护的映射**，靠 `tests/test_app.py` 的 `test_js_map_in_sync` 保证同步；该测试按第一个 `const m = {` 定位，文件里这个标记必须保持唯一。
