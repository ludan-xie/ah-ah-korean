# -*- coding: utf-8 -*-
"""
新闻素材自动摘取：从韩联社官方 RSS 拉取韩语新闻标题，写入 data/news.json。

用法: python scripts/fetch_news.py
- 拉取分类: 政治/经济/社会/世界/文化（韩联社公开 RSS，非商业用途合规）
- 只取标题，按长度自动分 短(5-25) / 长(25-50)，难度统一 medium（浅/深走 AI 生成兜底）
- 幂等：按链接去重，重跑不重复；保留最近 200 条，超出淘汰旧条目
部署: 服务器 crontab 每天凌晨执行（见 DEPLOY.md 约定）。
"""
import html
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEWS_PATH = os.path.join(BASE, 'data', 'news.json')
MAX_ITEMS = 200
TIMEOUT = 20

RSS_FEEDS = [
    ('politics', 'https://www.yna.co.kr/rss/politics.xml'),
    ('economy', 'https://www.yna.co.kr/rss/economy.xml'),
    ('society', 'https://www.yna.co.kr/rss/society.xml'),
    ('international', 'https://www.yna.co.kr/rss/international.xml'),
    ('culture', 'https://www.yna.co.kr/rss/culture.xml'),
]


def clean_title(s):
    """清洗标题：去 HTML 标签/实体、首尾空白、压缩连续空格。"""
    s = html.unescape(s or '')
    s = re.sub(r'<[^>]+>', '', s)
    s = re.sub(r'\s+', ' ', s.replace('　', ' ')).strip()
    # 去掉标题中常见的媒体标注后缀/前缀（如 【속보】 保持，纯装饰符丢弃）
    s = re.sub(r'^[\s\-—・·]+', '', s)
    s = re.sub(r'[\s\-—・·]+$', '', s)
    return s


# 无打字价值的标题前缀（人事公告/纯视频等）
BANNED_PREFIX = ('[인사]', '[영상]', '[사진]')


def is_valid_title(t):
    """过滤极端标题：太短/太长/纯数字符号/缺韩文字母/无价值前缀。"""
    if not t:
        return False
    n = len(t)
    if not (5 <= n <= 50):
        return False
    if not re.search(r'[가-힣]', t):  # 必须含韩文
        return False
    if re.fullmatch(r'[\d\s\-—・·.]+', t):
        return False
    if t.startswith(BANNED_PREFIX):
        return False
    return True


def fetch_feed(url):
    """拉取单个 RSS，返回 [(title, link, date), ...]。失败返回 []。"""
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 ah-ah-korean-material-fetch/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
    except Exception as e:
        print(f'[抓取失败] {url}: {e}')
        return []
    items = []
    try:
        root = ET.fromstring(raw)
        for item in root.iter('item'):
            title = clean_title(item.findtext('title') or '')
            link = (item.findtext('link') or '').strip()
            date = (item.findtext('pubDate') or '').strip()
            if is_valid_title(title) and link:
                items.append((title, link, date))
    except ET.ParseError as e:
        print(f'[解析失败] {url}: {e}')
    return items


def main():
    fetched = []  # (content, link, date, category)
    for cat, url in RSS_FEEDS:
        items = fetch_feed(url)
        print(f'[分类 {cat}] 抓到 {len(items)} 条')
        for title, link, date in items:
            fetched.append((title, link, date, cat))

    # 读旧库（可能不存在）
    old = []
    if os.path.exists(NEWS_PATH):
        try:
            with open(NEWS_PATH, encoding='utf-8') as f:
                old = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f'[警告] 旧 news.json 读取失败（按空库处理）: {e}')

    # 按 link 去重：新抓的优先（幂等：重跑不重复）
    seen_links = {link for _, link, _, _ in fetched}
    old_kept = [it for it in old if it.get('link') not in seen_links]

    # 组装新条目（按 content 再去重，跨分类重复的标题只保留一条）
    new_items = []
    seen_contents = set()
    for content, link, date, cat in fetched:
        if content in seen_contents:
            continue
        seen_contents.add(content)
        length = 'short' if len(content) <= 25 else 'long'
        new_items.append({
            'content': content,
            'translation': '',
            'difficulty': 'medium',
            'length': length,
            'source': f'韩联社·{cat}',
            'link': link,
            'date': date,
        })

    merged = new_items + [it for it in old_kept if it.get('content') not in seen_contents]
    # 保留最近 MAX_ITEMS 条（新在前，旧的按文件顺序截断）
    if len(merged) > MAX_ITEMS:
        merged = merged[:MAX_ITEMS]

    os.makedirs(os.path.dirname(NEWS_PATH), exist_ok=True)
    with open(NEWS_PATH, 'w', encoding='utf-8') as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)

    short_n = sum(1 for it in merged if it['length'] == 'short')
    long_n = sum(1 for it in merged if it['length'] == 'long')
    print(f'--- 完成: 新抓 {len(fetched)} 条, 保留旧 {len(old_kept)} 条, 共 {len(merged)} 条 '
          f'(短 {short_n} / 长 {long_n}), 已写入 {NEWS_PATH}')


if __name__ == '__main__':
    main()
