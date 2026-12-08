# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## 项目概述

「아아」(Ah-Ah) — 一个咖啡主题的韩语打字练习 Web 应用。前端单页面，Flask 后端 + SQLite 数据库，通过 DeepSeek API 提供 AI 生成练习素材、AI 咖啡师对话和打字纠错分析，通过 edge-tts 提供朗读兜底。

## 启动方式

```bash
pip install -r requirements.txt
python app.py
# 服务器运行在 http://127.0.0.1:5000，debug 模式会自动重载
```

需要 `.env` 文件（已 gitignore）包含 `DEEPSEEK_API_KEY=sk-...`。AI 功能不可用时服务器仍可启动，本地素材库会兜底。线上部署与排障见 [DEPLOY.md](DEPLOY.md)。

## 架构

```
app.py                       — Flask 主程序：路由 + SQLite 建表/迁移 + 用户 session
wsgi.py                      — WSGI 入口（线上 gunicorn 用）
src/ai_handler.py            — DeepSeek API 封装：素材生成 + 咖啡师对话 + 打字纠错
src/image_scoring.py         — 照片拉花：上传图片内存处理、视觉场景卡与韩语评分
src/text_normalize.py        — 素材字符归一化（键盘打不出的标点/汉字 → 可输入形式）
src/tts.py                   — 服务端朗读兜底（edge-tts + 磁盘缓存）
templates/ah-ah.html         — 前端 SPA（单文件，含内联 CSS 与 JS）
static/css/style.css         — 前端样式
static/images/bg-coffee.png  — 页面背景图
data/lyrics.json             — K-Pop 歌词本地素材库（按 difficulty/length 分类）
data/drama.json              — 韩剧台词本地素材库（同上）
data/topik.json              — TOPIK 真题句本地素材库（同上）
data/news.json               — 韩联社新闻素材库（**gitignore，运行时生成**，cron 每日改写；
                               新克隆后需先跑一次 scripts/fetch_news.py，否则该题材 503）
                               short=新闻标题（≤50 有效字符）；long=正文段落（80-120 有效字符）
scripts/                     — 离线脚本：fetch_news / import_docs / clean_materials / prewarm_tts
deploy/                      — systemd 与 gunicorn 配置存档副本（服务器上另有独立两份）
instance/data.db             — SQLite 数据库（gitignore，启动时自动创建）
instance/secret_key          — Flask session 密钥（gitignore，首次运行自动生成）
instance/tts_cache/          — 朗读音频缓存（gitignore，删了会自动重建）
tests/test_app.py            — 测试
```

`instance/` 和 `*.db` 都在 gitignore 里。重置数据库只需删除 `instance/data.db` 后重启服务，会自动重建表结构。

### 路由

标 🔒 的需要登录（`@login_required`，未登录返回 401）。

| 路由 | 方法 | 功能 |
|------|------|------|
| `/` | GET | 返回前端页面（`templates/ah-ah.html`） |
| `/<path:path>` | GET | 静态文件服务（从 `static/`） |
| `/api/register` | POST | 注册，成功后自动登录 |
| `/api/login` | POST | 登录，session 保持 30 天 |
| `/api/logout` | POST | 登出 |
| `/api/me` | GET | 查询当前登录状态 |
| `/api/generate` | POST | 生成韩语打字素材（优先本地库，无匹配时调用 AI） |
| `/api/custom-sentence` | POST | 🔒 自定义题材：中文句子 → 自然韩语 + 中文回译 |
| `/api/describe` | POST | 🔒 照片拉花图片描述评分（图片不保存） |
| `/api/tts` | GET/POST | 朗读音频（服务端 TTS 兜底；GET 给前端 `<audio>`，POST 给运维 curl） |
| `/api/chat` | POST | 🔒 AI 咖啡师非流式对话（带练习句上下文 + 最近 10 轮历史） |
| `/api/chat/stream` | POST | 🔒 AI 咖啡师流式回复（关闭思考以降低首段延迟） |
| `/api/analyze` | POST | AI 对比原文和用户输入，返回纠错分析 |
| `/api/save` | POST | 🔒 保存打字成绩 |
| `/api/history` | GET | 🔒 返回本人历史打字记录 |
| `/api/history/<id>` | DELETE | 🔒 删除本人某条记录 |
| `/api/progress` | GET | 🔒 读取最佳成绩与练习天数 |
| `/api/progress` | POST | 🔒 写入进度（upsert） |

### AI 模块 (`src/ai_handler.py`)

使用 OpenAI 兼容客户端连接 DeepSeek API（`https://api.deepseek.com`）。

**模型名只有一个入口**：`MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")`。DeepSeek 的模型 ID 更迭很快（`deepseek-chat` 已于 2026-07-24 停用，`deepseek-v4-flash` 已退役、仅剩临时路由到 V4.1 Flash），所以不要在函数里硬编码模型名，换模型只改 `.env` 的 `DEEPSEEK_MODEL`。

**思考模式显式声明**：`NO_THINKING = {"thinking": {"type": "disabled"}}` / `THINKING = {"thinking": {"type": "enabled"}}`，通过 `extra_body` 传入。实测生成任务开思考 63 output tokens（其中 59 是推理链）、关掉只要 3 tokens，延迟从 6.7s 降到 1.6s，质量无差异。

主要能力函数：

- `get_korean_typing_content(difficulty, topic, length, exclude=None)` — topic 为 `lyrics` / `drama` / `topik` / `news` 时优先查本地 JSON 素材库（难度与长度标注都匹配才算命中）；无命中或其他题材（daily, coffee）调用 DeepSeek 生成，带字数校验和最多 5 次重试，失败后多级兜底到硬编码文本（`_fallback_material()`）。生成结果先经 `clean_content()` 归一化、再经 `_merge_sentences()` 把模型返回的多条 sentences **合并成一条**才校验长度（模型习惯把一条素材拆成 2-3 个对象，只看 `sentences[0]` 会把「合计 41 字」误判成「首句 23 字不合格」，重试 5 次耗尽后配占位译文返回——这就是前端「有韩语句子、译文显示 (自动生成)」的成因）。重试耗尽时保留模型给出的真译文，缺译文再用 `_translate_text()` 补一次纯翻译；两者都失败才退回 `_fallback_material()`，**任何路径都不输出占位译文**。**关思考**，不设 `max_tokens`。
  - `exclude` 是「已练过」的素材指纹集合（`content_key()` = md5 前 16 位），命中的本地条目会被跳过。**`news` 是例外**：本地格子耗尽后从同格子 `random.choice` 重抽，**不调模型**（新闻正文必须真实，不能让 AI 编造韩联社报道）；只有 `drama` / `lyrics` / `topik` 才是「全部跳过 → 落到 AI 生成」。仅 `/api/generate` 对 `topic=news` 传入。
  - 清单的存放位置按身份分两路（`app.py`）：**登录用户写 `news_seen` 表**（`user_id` + `content_key`，上限 `NEWS_SEEN_DB_MAX=200`，超了按 `id DESC` 剪枝），关浏览器、换设备、退出重登都不会清零；**匿名访客只能存 session**（`NEWS_SEEN_KEY`，上限 `NEWS_SEEN_MAX=20` 条），关浏览器即失效。登录/注册时 `_merge_session_news()` 把匿名期间的清单并入账号。两条路都只存指纹不存原文。
  - 新闻库各（难度+长度）格子条数很不均：`medium/short` 通常上百条，`easy` 只有十几条。匿名 20 条上限装不下整个格子，所以「练完之前不重样」只有登录用户能完整成立——写测试时别拿匿名 client 去遍历整格。
- `chat_with_barista(user_message, context_text, chat_history)` — 兼容的非流式 AI 咖啡师接口，带练习句上下文和最近 10 轮历史。**开思考**，`max_tokens=3000`，预算耗尽自动关思考重试一次。
- `stream_chat_with_barista(...)` — `/api/chat/stream` 使用的流式接口，共用相同 prompt，关闭思考模式以尽快返回正文；前端以 `textContent` 增量渲染。
- `analyze_typing_error(target_text, user_input)` — 韩语教授角色 prompt，重点检查助词、语尾敬语、连音化拼写错误。**关思考**。纯标点差异（全角/半角、引号弯直）由 `_strip_punct()` 做确定性判定，不进模型；只去标点不去空格，띄어쓰기 错误仍会被判错。
- `translate_custom_sentence(chinese_text)` — 自定义题材：把中文翻译成自然韩语（默认해요체），返回 `{korean, chinese}`。JSON 输出、**关思考**、最多 2 次尝试；输出必须是纯韩语（无英文/汉字/emoji、键盘可输入、2-120 有效字符）。用户文本只作为 user message 中的资料，日志不记录原文。

无 `DEEPSEEK_API_KEY` 时 `client` 为 `None`，生成/纠错/非流式对话各自降级（本地库 → 硬编码素材 / 兜底文案），流式对话与自定义翻译接口返回 503；进程照常启动。

素材长度标准：TOPIK 按真题文档分界（短 ≤45 / 长 >45 字）；`news` 按素材形态分（short=新闻标题 ≤50 有效字符 / long=正文段落 80-120 有效字符，见 `scripts/fetch_news.py`）；其余题材与前端标签一致（短 5-25 / 长 26-50 字）；自定义翻译的韩语输出限制为 2-120 有效字符。

**`news` 的长短不是字数分档，是两种素材形态**：`short` 是韩联社 RSS 标题，`long` 是从文章页正文摘出来的 80-120 字段落。前端选中「新闻时事」时，`len-select` 的文案会切成「短标题 / 长段」（`ah-ah.html` 的 `LEN_OPTIONS` + `updateLenOptions()`），历史记录里的长短列按 `r.topic` 选 `LEN_NAMES_NEWS`。后端 `match_local` 只按 `length` 字段匹配，不校验字数，所以这两种形态对 `ai_handler` 是透明的。

### 朗读（`src/tts.py` + `ah-ah.html` 朗读区块）

原生 Web Speech API 优先；微信内置浏览器不实现该 API、部分设备没有韩语音色、语音引擎假死时，前端自动改播服务端合成音频（`GET /api/tts?text=...`）。后端用 edge-tts（`ko-KR-SunHiNeural`，rate +0%），结果缓存在 `instance/tts_cache/`。`/api/tts` 也支持 `lang=ko|zh`，供咖啡师回复按韩文/中文字符分段选择对应音色。练习句朗读优先选择 Natural / Neural / Online / Google / Yuna / SunHi 等高质量音色，老式本地音色（如 Microsoft Heami）降级；网络音色失败后回退本地音色，再回退服务端。练习句整句/整段一次朗读（≤260 字），不按逗号切段，原生语速 0.95。咖啡师回复只在用户点击朗读后播放；已生成句子与模型后续生成并行处理，不要改成默认自动播放。对话语音提供从头朗读、继续朗读和暂停控件。
咖啡师流式回复由 `src/text_normalize.py:extract_prosodic_chunks()` 按韩语连接语尾（AP）和句末（IP）发出语音块；过短的 AP 块会先压到约 24 个有效字符，与后续分句合并后再合成（`app.py:CHAT_SPEECH_MIN_CHARS`），避免半句被读成句末语调。当前 edge-tts 会转义输入中的 `<`/`>`，不要直接传自定义 `<break>` SSML。前端按块间短暂停顿连续播放，避免整段等完才开始合成。
流式回复到达前端后会按序预热 TTS 音频（单个在途请求），用户点击时优先复用内存中的音频 Blob；此举会为未点击朗读的回复也生成音频，若要降低 TTS 请求量，应调整 `prewarmChatSpeech()` 的预热范围。

前端两个不能碰的约束：① `primeAudio()` 必须在点击处理器的同步段调用（iOS/微信要求手势内解锁音频元素）；② 所有朗读异步续点都有 `speakSeq` 代际守卫，重构时别丢。

### 照片拉花

视觉模型通过 `VISION_API_KEY` / `VISION_BASE_URL` / `VISION_MODEL` 配置，默认百炼 `qwen3.7-plus`；韩语评分继续使用 DeepSeek `ai_handler`。不要修改 `ai_handler.py` 现有函数。图片仅在请求内存处理，不落盘、不入库、不写日志；不记录用户原文或 Base64。模型输出必须通过 DOM API / `textContent` 渲染，禁止拼进 `innerHTML`。照片额度从每日 4 张开始，登录用户连续练满“今日特调”第一杯 7/10/15/21/30 天时永久升至 6/8/12/18/24 张；“今日特调”六个内置题材及自定义句子完成练习都计入（每日 10 句），照片参考句不计入；断练只重置连续天数，已解锁额度保留。

## 已知问题

- **`/<path:path>` 兜底路由覆盖所有未匹配路径**：访问不存在的 `/api/xxx` 会去 `static/` 找文件，返回 HTML 404 而不是 JSON，前端按 JSON 解析时会静默失败。新增 API 时务必确认路径已显式注册。
- **前后端映射表是两份手工维护的副本**：`ah-ah.html` 的 `TYPING_MAP` 与 `src/text_normalize.py` 的 `MAP` 必须一致，靠 `tests/test_app.py::test_js_map_in_sync` 保证同步；该测试按第一个 `const m = {` 定位，文件里这个标记必须保持唯一。
- **思考模式和 `max_tokens` 共用预算**：开思考时推理链先消耗 token，预算被吃光后 `content` 返回空串而 `finish_reason=length`，接口 200 成功但正文为空。咖啡师对话已给到 3000 并在耗尽时自动关思考重试；新增 AI 调用时要么关思考，要么显式检查 `content` 是否为空并当作失败处理。
- **`deploy/` 里两份配置只是存档副本**：服务器实际使用 `~/ah-ah-korean/gunicorn.conf.py` 和 `/etc/systemd/system/ahah.service`（均未纳入 git）。在服务器上改过配置要同步回仓库，否则换机器就丢。nginx 配置尚未纳入 git。
- **线上更新必须重启服务**：`src/*.py` 在进程启动时被 import，只 `git pull` 不重启跑的还是旧代码。且**绝不要在服务器上手动执行 `gunicorn`**，会和 systemd 管理的实例抢同一个 unix socket，症状是「服务 active、重启也成功、改动就是不生效」。
- **新闻素材更新同样要重启**：`ai_handler.REAL_NEWS` 在 import 时一次性加载后常驻内存（gunicorn `workers=2, sync`，未开 `reload`），所以 `scripts/fetch_news.py` 写完 `data/news.json` 只换了磁盘文件，不 `systemctl restart ahah` 线上照旧用旧标题。cron 行末尾已串上 `restart`（含 sudo 免密要求），见 DEPLOY.md。
- **`git pull` 与 `restart` 必须用 `&&` 串起来**：`git pull && sudo systemctl restart ahah`。分开敲过一次真实事故——pull 因为冲突 `Aborting` 了，紧接着的 restart 照常成功，`systemctl status` 显示 active，页面却还是旧文案，排查方向全跑偏。判断代码是否真的更新要看 `git log --oneline -1`，不是 `systemctl status`。
- **`git commit -m "..."` 不带路径 = 全量暂存**：会把 `data/news.json`、`.tmp_*` 这类本地残留一起提交，进而在服务器上引发 pull 冲突。只 `git add` 自己改的那个文件；`data/news.json` 现已移出版本控制（gitignore），不再需要刻意排除。
- **朗读兜底依赖 edge-tts，国内 IP 有 403 限流风险**：处置顺序（升级库 → 校时钟 → 降速 → 换供应商）与冒烟测试见 DEPLOY.md。`instance/tts_cache/` 别当垃圾清理，预热过的素材靠它秒回。
