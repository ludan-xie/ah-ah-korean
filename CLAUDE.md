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
src/image_scoring.py         — 照片拉花：内存图片校验、可配置视觉供应商、韩语文本评分
src/text_normalize.py        — 素材字符归一化（键盘打不出的标点/汉字 → 可输入形式）
src/tts.py                   — 服务端语音合成（朗读兜底，edge-tts + 磁盘缓存）
templates/ah-ah.html         — 前端 SPA（单文件，含内联 JS）
static/css/style.css         — 前端样式
static/images/bg-coffee.png  — 页面背景图
data/lyrics.json             — K-Pop 歌词本地素材库（按 difficulty/length 分类）
data/drama.json              — 韩剧台词本地素材库（同上）
data/topik.json              — TOPIK 风格素材库（同上）
data/news.json               — 韩联社新闻素材库（**gitignore，运行时生成**；cron 每天更新，写完必须
                               重启服务；新克隆后需先跑一次 fetch_news.py。见 DEPLOY.md）
                               short=新闻标题（≤50 有效字符）/ long=正文段落（80-120 有效字符）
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
| `/api/custom-sentence` | POST | 🔒 自定义题材：中文句子 → 自然韩语 + 中文回译 |
| `/api/describe` | POST | 🔒 照片拉花：图片场景分析 + 韩语描述评分（图片不落盘） |
| `/api/tts` | GET/POST | 朗读音频（服务端 TTS 兜底；GET 给前端 `<audio>`，POST 给运维 curl） |
| `/api/chat` | POST | 🔒 AI 咖啡师非流式对话（带练习句上下文 + 历史消息） |
| `/api/chat/stream` | POST | 🔒 AI 咖啡师流式回复（关闭思考以降低首段延迟） |
| `/api/analyze` | POST | AI 对比原文和用户输入，返回纠错分析 |
| `/api/save` | POST | 🔒 保存打字成绩 |
| `/api/history` | GET | 🔒 返回本人历史打字记录 |
| `/api/history/<id>` | DELETE | 🔒 删除本人某条记录 |
| `/api/progress` | GET | 🔒 读取最佳成绩与练习天数 |
| `/api/progress` | POST | 🔒 写入进度（upsert） |

### 照片拉花 (`src/image_scoring.py` + `/api/describe`)

视觉模型通过 `VISION_API_KEY` / `VISION_BASE_URL` / `VISION_MODEL` 配置，默认百炼 `qwen3.7-plus`；文本评分继续使用 `ai_handler` 的 DeepSeek 客户端。视觉模型只收到图片，评分模型只收到场景卡和用户韩文。图片在内存中校验、转正、缩放、重编码，不落盘、不入库、不写日志；`image_usage` 只记图片评分额度，`practice_cup_days` 只记已登录用户练满咖啡杯的日期。基础每日额度 4 张，“今日特调”六个内置题材及自定义句子完成练习均计入每日 10 句；照片参考句不计入。连续练满 7/10/15/21/30 天永久升级到 6/8/12/18/24 张，断练不回收已解锁额度。此功能不得修改 `ai_handler.py` 现有函数，所有模型输出必须通过 DOM API / `textContent` 渲染，不得拼进 `innerHTML`，日志不得包含图片、Base64 或用户原文。

### AI 模块 (`src/ai_handler.py`)

使用 OpenAI 兼容客户端连接 DeepSeek API（`https://api.deepseek.com`）。

**模型名只有一个入口**：`MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")`。DeepSeek 的模型 ID 更迭很快（`deepseek-chat` 已于 2026-07-24 停用，`deepseek-v4-flash` 已退役、仅剩临时路由到 V4.1 Flash），所以不要在函数里硬编码模型名，换模型只改 `.env` 的 `DEEPSEEK_MODEL`。

**思考模式通过 `extra_body` 显式声明**（`NO_THINKING` / `THINKING` 两个常量）。实测生成任务开思考 63 output tokens（其中 59 是推理链）、关掉只要 3 tokens，延迟 6.7s → 1.6s，质量无差异。

主要能力函数：

- `get_korean_typing_content(difficulty, topic, length, exclude=None)` — `lyrics` / `drama` / `topik` / `news` 优先查本地 JSON 素材库（难度与长度标注都匹配才算命中）；`news` 的本地格子耗尽后从同格子重抽、**不调模型**（新闻正文必须真实），其余题材（daily, coffee）调用 DeepSeek 生成，带字数校验和最多 5 次重试，失败后多级兜底到硬编码文本（`_fallback_material()`）。模型返回的多条 sentences 会先被 `_merge_sentences()` 合并成一条再校验（否则只读 `sentences[0]` 会误判字数、并在重试耗尽后吐出占位译文）。**关思考**，不设 `max_tokens`。
- `chat_with_barista(user_message, context_text, chat_history)` — 兼容的非流式 AI 咖啡师接口，带练习句上下文和最近 10 轮历史。**开思考**，`max_tokens=3000`，预算耗尽自动关思考重试一次。
- `stream_chat_with_barista(...)` — `/api/chat/stream` 使用的流式接口，共用相同 prompt，关闭思考模式以尽快返回正文；前端以 `textContent` 增量渲染。
- `analyze_typing_error(target_text, user_input)` — 韩语教授角色 prompt，重点检查助词、语尾敬语、连音化拼写错误。**关思考**；纯标点差异由 `_strip_punct()` 确定性判定（只去标点、不去空格，띄어쓰기 错误照旧判错）。
- `translate_custom_sentence(chinese_text)` — 自定义题材：把中文翻译成自然韩语（默认해요체），返回 `{korean, chinese}`。JSON 输出、**关思考**、最多 2 次尝试；输出必须是纯韩语（无英文/汉字/emoji、键盘可输入、2-120 有效字符）。用户文本只作为 user message 中的资料，日志不记录原文。

无 `DEEPSEEK_API_KEY` 时 `client` 为 `None`，生成/纠错/非流式对话各自降级，流式对话与自定义翻译接口返回 503；进程照常启动。

素材长度标准与前端标签一致：短句 5-25 字，长句 25-50 字；自定义翻译的韩语输出限制为 2-120 有效字符。

### 朗读（`src/tts.py` + 前端 `ah-ah.html` 朗读区块）

原生 Web Speech API 优先；**微信内置浏览器（X5/XWeb）不实现该 API**、部分设备没有韩语音色、
语音引擎假死——这三种情况前端自动改播服务端合成音频（`GET /api/tts?text=...`，
浏览器还有 HTTP 缓存）。后端用 edge-tts（微软免 key 接口，`ko-KR-SunHiNeural`），
合成结果缓存在 `instance/tts_cache/`，换供应商只改 `src/tts.py` 的
`_synthesize_to_file()` 和 `PROVIDER_TAG`（缓存键带供应商标签，不会串音色）。
`/api/tts` 支持 `lang=ko|zh`，分别使用韩语和简体中文音色；对话回复的“朗读”按钮按韩文/中文字符分段并选择音色。
练习句朗读优先选择 Natural / Neural / Online / Google / Yuna / SunHi 等高质量音色，老式本地音色（如 Microsoft Heami）降级；网络音色失败后回退本地音色，再回退服务端。练习句整句/整段一次朗读（≤260 字），不按逗号切段，原生语速 0.95，避免逐段重新起调。
咖啡师回复的朗读按钮只在用户点击后启动；点击时按已生成的句子请求 TTS，后续句子会与模型生成并行合成/播放。不要改成默认自动播放。
服务端 TTS 使用常速 `RATE=+0%`；咖啡师回复提供“从头朗读”“继续朗读”和“暂停”控件。
咖啡师流式回复由 `src/text_normalize.py:extract_prosodic_chunks()` 按韩语连接语尾（AP）和句末（IP）发出语音块；过短的 AP 块会先压到约 24 个有效字符，与后续分句合并后再合成（`app.py:CHAT_SPEECH_MIN_CHARS`），避免半句被读成句末语调。当前 edge-tts 会转义输入中的 `<`/`>`，不要直接传自定义 `<break>` SSML。前端按块间短暂停顿连续播放，避免整段等完才开始合成。
流式回复到达前端后会按序预热 TTS 音频（单个在途请求），用户点击时优先复用内存中的音频 Blob；此举会为未点击朗读的回复也生成音频，若要降低 TTS 请求量，应调整 `prewarmChatSpeech()` 的预热范围。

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

- **思考模式与 `max_tokens` 共用预算**：开思考时推理链先吃掉 token，预算耗尽后 `content` 返回空串且 `finish_reason=length`，接口 200 成功但正文为空，错误会被静默吞掉。咖啡师对话已给到 3000 并在耗尽时自动关思考重试。新增 AI 调用时要么关思考，要么显式检查 content 是否为空并当作失败处理。
- `deploy/gunicorn.conf.py` 和 `deploy/ahah.service` 是服务器配置的**存档副本**，服务器上用的是它自己那两份（未纳入 git）。在服务器上改了配置记得同步回仓库。
- nginx 配置尚未纳入 git，换机器时需要重新编写。
- 朗读的服务端兜底依赖 edge-tts，**国内 IP 有 403 限流风险**：处置顺序（升级库 → 校时钟 → 降速 → 换供应商）和冒烟测试见 DEPLOY.md。`instance/tts_cache/` 是合成缓存，删了会重建，但别当垃圾清（预热过的素材靠它秒回）。
- 前端 `ah-ah.html` 的 `TYPING_MAP` 与 `src/text_normalize.py` 的 `MAP` 是**两份手工维护的映射**，靠 `tests/test_app.py` 的 `test_js_map_in_sync` 保证同步；该测试按第一个 `const m = {` 定位，文件里这个标记必须保持唯一。
