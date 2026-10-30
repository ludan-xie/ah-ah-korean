# -*- coding: utf-8 -*-
"""
新闻素材自动摘取：从韩联社官方 RSS 拉取韩语新闻标题，写入 data/news.json。

用法: python scripts/fetch_news.py
- 拉取分类: 政治/经济/社会/世界/文化（韩联社公开 RSS，非商业用途合规）
- 只取标题，按长度自动分 短(5-25) / 长(25-50)，难度统一 medium（浅/深走 AI 生成兜底）
- 各分类**轮流混排**后再截断到 200 条，保证每类各占约 40 条（原实现按顺序拼接，
  politics+economy 就把配额吃满，其余三类永远进不来）
- 标题归一化：· … ∼ 汉字缩写等键盘打不出的字符转成可输入形式（src/text_normalize.py）
- 幂等：按链接去重，重跑不重复；保留最近 200 条，超出淘汰旧条目
部署: 服务器 crontab 每天凌晨执行（见 DEPLOY.md 约定）。
"""
import html
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, deque
from email.utils import parsedate_to_datetime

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

# 字符归一化：把键盘打不出的字符（· … ∼ 汉字缩写等）转成可输入形式
sys.path.insert(0, BASE)
from src.text_normalize import clean_content, has_untypeable  # noqa: E402


def clean_title(s):
    """清洗标题：去 HTML 标签/实体、首尾空白、压缩连续空格、归一化打不出的字符。"""
    s = html.unescape(s or '')
    s = re.sub(r'<[^>]+>', '', s)
    s = re.sub(r'\s+', ' ', s.replace('　', ' ')).strip()
    # 去掉标题中常见的媒体标注后缀/前缀（如 【속보】 保持，纯装饰符丢弃）
    s = re.sub(r'^[\s\-—・·]+', '', s)
    s = re.sub(r'[\s\-—・·]+$', '', s)
    # 归一化必须在去首尾 · 之后：否则尾部 · 先变成 ", "，上面的正则就匹配不到了
    return clean_content(s)


# 无打字价值的标题前缀（人事公告/纯视频/行情表等）
BANNED_PREFIX = ('[인사]', '[영상]', '[사진]', '[게시판]', '[쇼츠]',
                 '[특징주]', '[외환]', '[테크스냅]')
# 非常规标题：汇率/报价表、日程表这类「表格碎片」，不是句子，练了也没意义
BANNED_PATTERN = re.compile(
    r'^(?:외국환시세|주요\s*유가|고시\s*가격|\[오늘의\s*국회일정\])'
    r'|기준가\s*기준|\[연합뉴스\s*이\s*시각\s*헤드라인\]'
)


def is_valid_title(t):
    """过滤极端标题：太短/太长/纯数字符号/缺韩文字母/无价值前缀。"""
    if not t:
        return False
    n = len(t)
    if not (5 <= n <= 50):
        return False
    if not re.search(r'[가-힣]', t):  # 必须含韩文
        return False
    if has_untypeable(t):  # 归一化后仍有打不出的符号（箭头/希腊字母等），放弃该条
        return False
    if re.fullmatch(r'[\d\s\-—・·.]+', t):
        return False
    if t.startswith(BANNED_PREFIX):
        return False
    if BANNED_PATTERN.search(t):  # 汇率表/日程表/标题汇总，不是可练的句子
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


def format_date(pubdate):
    """RSS pubDate（Fri, 28 Aug 2026 13:00:00 +0900）-> YYYY-MM-DD；失败返回空。"""
    try:
        return parsedate_to_datetime(pubdate).strftime('%Y-%m-%d')
    except Exception:
        return ''


def translate_missing(merged):
    """对 translation 为空的条目批量翻译（幂等：已翻译的跳过；失败留空下次自动补翻）。

    模型统一取 ai_handler.MODEL，不再写死 "deepseek-chat"（那个 ID 官方已公告停用，
    目前靠兼容期路由续命，一旦彻底下线翻译会静默失败）。翻译是机械任务，关思考。
    """
    missing = [it for it in merged if not it.get('translation') and it.get('content')]
    if not missing:
        return 0
    try:
        sys.path.insert(0, BASE)
        from src import ai_handler
    except Exception as e:
        print(f'[翻译] 无法加载 AI 模块: {e}')
        return 0
    client = ai_handler.client
    if client is None:
        print('[翻译] 无 DEEPSEEK_API_KEY，跳过翻译')
        return 0

    total = 0
    for i in range(0, len(missing), 20):
        batch = missing[i:i + 20]
        titles = [it['content'] for it in batch]
        prompt = (
            '你是韩语新闻标题的翻译。将下列韩语新闻标题逐条翻译成通顺简洁的中文。'
            '返回 JSON 对象：{"translations": ["翻译1", "翻译2", ...]}，顺序与输入一一对应。\n'
            + json.dumps(titles, ensure_ascii=False)
        )
        for attempt in range(2):
            try:
                resp = client.chat.completions.create(
                    model=ai_handler.MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={'type': 'json_object'},
                    temperature=0.3,
                    extra_body=ai_handler.NO_THINKING,  # 逐条翻译用不上思维链
                )
                content = (resp.choices[0].message.content or '').strip()
                if not content:
                    raise ValueError('空响应')
                translations = json.loads(content).get('translations', [])
                if len(translations) != len(batch):
                    raise ValueError(f'数量不符 {len(translations)} vs {len(batch)}')
                for it, tr in zip(batch, translations):
                    if tr and isinstance(tr, str):
                        it['translation'] = tr.strip()
                        total += 1
                break
            except Exception as e:
                if attempt == 1:
                    print(f'[翻译] 批次 {i // 20 + 1} 失败: {e}')
        time.sleep(0.5)  # 限速，避免触发频率限制
    return total


def interleave_by_category(buckets):
    """按分类轮流各取一条，返回混排后的列表。

    为什么必须混排：原来是把各分类按 RSS_FEEDS 顺序拼成一个大列表，最后才截断到
    MAX_ITEMS=200。结果 politics 抓到 110 条、economy 90 条正好吃满配额，
    society / international / culture 三个分类**永远进不了库**（库里一条社会新闻都没有）。
    改成轮流取之后，截断出来的 200 条里每个分类大约各占 40 条。
    """
    queues = {cat: deque(items) for cat, items in buckets.items()}
    out = []
    while any(queues.values()):
        for q in queues.values():
            if q:
                out.append(q.popleft())
    return out


def main():
    fetched_by_cat = {}
    for cat, url in RSS_FEEDS:
        items = fetch_feed(url)
        print(f'[分类 {cat}] 抓到 {len(items)} 条')
        fetched_by_cat[cat] = [(title, link, date, cat) for title, link, date in items]
    fetched_total = sum(len(v) for v in fetched_by_cat.values())

    # 读旧库（可能不存在）
    old = []
    if os.path.exists(NEWS_PATH):
        try:
            with open(NEWS_PATH, encoding='utf-8') as f:
                old = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f'[警告] 旧 news.json 读取失败（按空库处理）: {e}')

    # 按 link 去重：新抓的优先（幂等：重跑不重复）
    seen_links = {link for items in fetched_by_cat.values() for _, link, _, _ in items}
    old_kept = [it for it in old if it.get('link') not in seen_links]

    # 组装新条目（按 content 再去重，跨分类重复的标题只保留一条）
    new_items = []
    seen_contents = set()
    for content, link, date_raw, cat in interleave_by_category(fetched_by_cat):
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
            'date': format_date(date_raw),
        })

    # 旧库条目按同口径归一化后再比对：清洗与抓取上线时间错开时不产生"干净双胞胎"
    seen_norm = {clean_content(c) for c in seen_contents}
    merged = new_items + [it for it in old_kept
                          if clean_content(it.get('content') or '') not in seen_norm]
    # 保留最近 MAX_ITEMS 条（新在前，旧的按文件顺序截断）
    if len(merged) > MAX_ITEMS:
        merged = merged[:MAX_ITEMS]

    # 批量翻译缺失的条目（幂等：已翻译的不再翻；失败留空下次自动补）
    translated = translate_missing(merged)

    os.makedirs(os.path.dirname(NEWS_PATH) or '.', exist_ok=True)
    with open(NEWS_PATH, 'w', encoding='utf-8') as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)

    short_n = sum(1 for it in merged if it['length'] == 'short')
    long_n = sum(1 for it in merged if it['length'] == 'long')
    has_tr = sum(1 for it in merged if it.get('translation'))
    print(f'--- 完成: 新抓 {fetched_total} 条, 保留旧 {len(old_kept)} 条, 共 {len(merged)} 条 '
          f'(短 {short_n} / 长 {long_n}), 新翻译 {translated} 条, 已翻译 {has_tr}/{len(merged)} 条')
    # 分类分布：曾经因为截断 politics/economy 吃满配额，这里打出来便于确认修复生效
    dist = Counter((it.get('source') or '未知').replace('韩联社·', '') for it in merged)
    print('--- 分类分布: ' + '，'.join(f'{k} {v}' for k, v in dist.most_common()))


if __name__ == '__main__':
    main()
