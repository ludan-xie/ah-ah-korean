# ☕ 아아 (Ah-Ah) — 韩语打字练习

一个咖啡主题的韩语打字练习 Web 应用。边喝咖啡边练韩语打字，享受轻松愉快的学习体验。

## ✨ 功能

- 🎯 **主题打字练习** — 支持日常对话、咖啡文化、K-Pop 歌词、韩剧台词等多种题材
- 🤖 **AI 驱动** — DeepSeek API 生成练习素材 & 智能纠错分析
- ☕ **AI 咖啡师** — 模拟韩国咖啡师对话，沉浸式练习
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

## 📁 项目结构

```
├── src/                   # 后端源码
│   ├── __init__.py
│   └── ai_handler.py      # DeepSeek API 封装
├── data/                  # 本地素材库
│   ├── lyrics.json        # K-Pop 歌词
│   └── drama.json         # 韩剧台词
├── static/                # 前端静态资源
│   ├── css/style.css
│   └── images/bg-coffee.jpg
├── templates/             # HTML 模板
│   └── ah-ah.html         # 前端 SPA
├── tests/                 # 测试
│   └── test_app.py
├── instance/              # 运行时数据（gitignore）
├── app.py                 # Flask 主程序
├── wsgi.py                # WSGI 入口
├── requirements.txt       # Python 依赖
├── CLAUDE.md              # Claude Code 项目指引
└── LICENSE                # MIT
```

## 🛠 技术栈

| 层级 | 技术 |
|------|------|
| 后端 | Python / Flask |
| 数据库 | SQLite |
| AI | DeepSeek API (OpenAI 兼容) |
| 前端 | 原生 HTML + CSS + JS (SPA) |

## 📝 License

MIT © 2026 ludan-xie
