# Slide Outline

## Meta
- Topic: 中山大学大创「AI 驱动的韩语打字学习新体验：网站 아아 的设计开发与推广运营」立项答辩
- Scenario: 面向国际翻译学院评审老师的立项答辩，8–10 分钟，报告厅投影
- Content Source: provided（立项申报书 终版.docx + README.md + product CSS tokens + bg-coffee.jpg）
- Style: 沿用产品自身视觉体系 — 鼠尾草绿 #7A9D8B / 奶油白 #FDF8F4 / 咖啡棕 #4A3728 / 陶土橘 #E07A5F，手绘冰美式插画作封面图，圆角卡片 + 键帽图形作母题
- Slide Count: 15（本轮交付前 5 页试做）
- Generated At: 2026-11-01T22:05:00+08:00

## Source Materials
- 立项申报书：项目基本情况、研究目的、研究内容、国内外现状、创新点、技术路线、进度安排、已有基础、经费预算
- README.md：实现现状（Flask + SQLite + DeepSeek + edge-tts、819 条本地素材库、部署手册、测试）
- static/css/style.css：产品设计令牌（绿/奶油/棕/陶土橘、14px 圆角、三级阴影）
- static/images/bg-coffee.jpg：手绘冰美式 + 键盘插画，作为封面主视觉

## Slide-by-Slide Outline
1. **Slide 1 — Cover** — 把韩语打字练成每天的冰美式 | L02 | Image: yes（bg-coffee.jpg）| Chart: no
2. **Slide 2 — KeyStatement（深色）** — 听说读写译都有工具，唯独「打字」没有 | L04 | Image: no | Chart: no
3. **Slide 3 — 3Pillars** — 不是不想练，是三件事挡住了 | L07 | Image: no | Chart: no
4. **Slide 4 — Compare Matrix** — 韩国本土工具很强，但不是为中文母语者做的 | L08 | Image: no | Chart: yes（能力矩阵）
5. **Slide 5 — Concept + Product Mock** — 打开是一间咖啡店，坐下就能练 | L05 | Image: no（界面用矢量重绘）| Chart: no
6. **Slide 6 — 文化赋能** — 「아아」如何变成产品功能（浓度=难度 / 特调=每日任务 / 咖啡杯=成就） | L07
7. **Slide 7 — 技术架构** — 三层架构 + AI 失败时的兜底链路 | L13
8. **Slide 8 — AI 三个能力** — 素材生成 / 咖啡师对话 / 打字纠错 + 关思考延迟 6.7s→1.6s | L07
9. **Slide 9 — 内容体系与语言质量** — 819 条素材、人工审核、字符归一化 | L19
10. **Slide 10 — 进度对照** — 计划 vs 实际，核心产品已交付 | L17
11. **Slide 11 — 运营推广** — 小红书 + 公众号双轨、人格化形象 | L05
12. **Slide 12 — 创新点** — 三点收敛 | L07
13. **Slide 13 — 下一步与成果** — 结题交付物 + 5 个 KPI | L19
14. **Slide 14 — 团队与经费** — 语言侧×技术侧咬合、4000 元执行 | L15
15. **Slide 15 — Closing** — 一句话收束 | L20

## Visual Rhythm Notes
- Dark accent slides at positions: 2（浓缩咖啡色深底），15（收尾）
- Chart-bearing slides at positions: 4（能力矩阵）, 10（进度对照）
- Slides are viewed on large screens, often from a distance. Small text is unreadable. Every text element must be sized generously and fill its container space rather than floating in emptiness.
- Slides should feel visually rich and layered, not like text pasted on rectangles. Decorative elements add polish, and SVG charts communicate data far more effectively than text or numbers alone.

## 本稿设计约定（试做 5 页）
- 画布：1920×1080，安全边距 100px，页脚统一放页码与「아아 · 立项答辩」
- 字号：主标题 56–88 / 小标题 40–48 / 正文 28–32 / 标注 ≥22
- 母题：键帽（圆角方块）、冰块、咖啡杯轮廓、手写感细线
- 品牌语：「아아」一律不翻译；韩文素材示例保留原样
