# ☕ 아아 (Ah-Ah) — 韩语打字练习

一个咖啡主题的韩语打字练习 Web 应用。边喝咖啡边练韩语打字，享受轻松愉快的学习体验。

## ✨ 功能

- 🎯 **主题打字练习** — 支持日常对话、咖啡文化、K-Pop 歌词、韩剧台词等多种题材；也可输入中文句子，由 AI 翻译成自然韩语后练习
- 🤖 **AI 驱动** — DeepSeek API 生成练习素材 & 智能纠错分析
- ☕ **AI 咖啡师** — 回复逐段流式显示，可点击朗读；中文与韩语自动选择对应音色
- 📷 **照片拉花** — 上传照片并用韩语描述，获得语法、内容和图文符合度评分
- 📊 **数据闭环** — 打字成绩记录、历史回顾、进度追踪
- 👤 **用户系统** — 注册/登录，个人进度独立保存
- 🎨 **优雅 UI** — 温暖咖啡色调，响应式设计

## 🚀 快速开始

```bash
# 克隆项目
git clone https://github.com/ludan-xie/ah-ah.git
cd ah-ah

# 安装依赖
pip install -r requirements.txt

# 创建 .env 文件（可选，AI 功能需要）
echo "DEEPSEEK_API_KEY=sk-your-api-key" > .env

# 启动服务
python app.py
```

浏览器打开 `http://127.0.0.1:5000` 即可使用。

> 💡 没有 API Key 也能运行，AI 功能不可用时会自动使用本地素材库兜底。

可选环境变量（写在 `.env` 里，不填就用默认值）：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DEEPSEEK_MODEL` | `deepseek-flash` | 模型 ID。官方下线旧模型时改这一行即可，不用动代码 |
| `DEEPSEEK_TIMEOUT` | `60` | 单次请求超时（秒） |
| `DEEPSEEK_CHAT_MAX_TOKENS` | `3000` | 咖啡师对话的 token 预算（推理 + 正文） |
| `VISION_API_KEY` | 无 | 百炼视觉模型 API Key；配置后启用照片拉花 |
| `VISION_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | 视觉模型 OpenAI 兼容端点 |
| `VISION_MODEL` | `qwen3.7-plus` | 视觉模型 ID |
| `IMAGE_PER_MINUTE_LIMIT` | `3` | 每位用户每分钟成功评分次数 |

照片拉花还需要配置 `DEEPSEEK_API_KEY` 用于韩语文本评分。上传照片和韩文描述分别发送给视觉服务与 DeepSeek；照片仅在请求期间处理，不由本站保存。未配置视觉 API 时该功能不可用，其他功能不受影响。
图片额度基础为每日 4 张；登录用户连续 7 / 10 / 15 / 21 / 30 天将“今日特调”的练习次数练满 10 句后，额度永久提升至每日 6 / 8 / 12 / 18 / 24 张。六个内置题材与自定义句子的完成记录都计入咖啡杯；照片参考句不计入。断练会中断连续天数，但不收回已解锁额度。

## 📁 项目结构

```
ah-ah/
├── app.py                      # Flask 主程序：路由 + 建表/迁移 + session
├── wsgi.py                     # WSGI 入口（线上 gunicorn 用）
├── requirements.txt            # Python 依赖
├── .env                        # DEEPSEEK_API_KEY（gitignore）
│
├── src/                        # 能力层
│   ├── __init__.py
│   ├── ai_handler.py           # DeepSeek 封装：素材生成 / 咖啡师对话 / 打字纠错
│   ├── image_scoring.py        # 照片拉花：图片处理、视觉场景卡与韩语评分
│   ├── text_normalize.py       # 素材字符归一化（键盘打不出的符号 → 可输入形式）
│   └── tts.py                  # 服务端朗读兜底（edge-tts + 磁盘缓存）
│
├── templates/
│   └── ah-ah.html              # 前端 SPA（单文件，内联 CSS + JS）
├── static/
│   ├── css/style.css           # 前端样式
│   └── images/bg-coffee.png    # 页面背景图
│
├── data/                       # 本地素材库（JSON 数组，共 819 条）
│   ├── lyrics.json             # K-Pop 歌词（197 条）
│   ├── drama.json              # 韩剧台词（208 条）
│   ├── topik.json              # TOPIK 真题句（214 条）
│   └── news.json               # 韩联社新闻（运行时生成，不在 git 里；每日 cron 更新）
│
├── scripts/                    # 离线 / 运维脚本（不在请求链路上）
│   ├── fetch_news.py           # 韩联社 RSS → news.json
│   ├── import_docs.py          # Word 文档 → lyrics / drama / topik.json
│   ├── clean_materials.py      # 一次性清洗 data/*.json
│   ├── prewarm_tts.py          # 预热朗读音频缓存
│   └── import_report.txt       # 导入报告（脚本生成物）
│
├── tests/
│   └── test_app.py             # 路由 / 成绩 / 素材纯度 / TTS / 前端契约
│
├── deploy/                     # 线上配置存档副本（详见 DEPLOY.md）
│   ├── ahah.service            # systemd 服务
│   └── gunicorn.conf.py        # gunicorn 配置
│
├── instance/                   # 运行时数据（gitignore，删了自动重建）
│   ├── data.db                 # SQLite：users / user_progress / records
│   ├── secret_key              # Flask session 密钥（首次运行自动生成）
│   └── tts_cache/              # 朗读音频缓存（首次合成时创建）
│
├── README.md                   # 使用说明（本文件）
├── DEPLOY.md                   # 部署与故障排查手册
├── CLAUDE.md / AGENTS.md       # AI 编码助手项目指引
└── LICENSE                     # MIT
```

咖啡师对话使用 `/api/chat/stream` 流式返回正文，减少等待整段回复的时间；回复气泡可按中文/韩语分别调用服务端 TTS，并在最多两个并行请求中预热后续语音片段。语音在韩语从句边界短暂停顿、句末稍作停顿，短连接语尾块会先合并再合成；中韩切换不额外插入停顿。练习句朗读优先使用浏览器的高质量韩语音色，整句一次读完。请求链路：`templates/ah-ah.html` → `app.py` 的路由 → `src/`（AI 生成 / 字符归一化 / 朗读）→ `data/` 素材库与 `instance/` 本地数据。

## 🛠 技术栈

| 层级 | 技术 |
|------|------|
| 后端 | Python / Flask |
| 数据库 | SQLite |
| AI | DeepSeek API (OpenAI 兼容) |
| 语音合成 | edge-tts（`ko-KR-SunHiNeural`，服务端朗读兜底） |
| 前端 | 原生 HTML + CSS + JS (SPA) |

## 📝 License

MIT © 2026 ludan-xie
