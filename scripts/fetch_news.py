# -*- coding: utf-8 -*-
"""
新闻素材自动摘取：从韩联社官方 RSS 拉取韩语新闻，写入 data/news.json。

用法: python scripts/fetch_news.py
- 拉取分类: 政治/经济/社会/世界/文化（韩联社公开 RSS，非商业用途合规）
- **两种素材形态**（同一篇文章可同时产出两条，靠 length 字段区分）：
    - `short` 短标题：RSS 里的标题，有效字符 5-50（前端显示为「短标题」）
    - `long`  长段落：进文章页取正文，拼成有效字符 80-120 的完整句群（前端显示为「长段」）
  RSS 的 description 只是被截断的摘要（45-58 字，常以 "..." 收尾），凑不出 80-120
  字的完整句子，所以长段必须解析文章页正文。这不是标题改写，是原文摘录。
- 难度 easy/medium/hard 仍由 AI 离线判定（标题与段落同一套 prompt，都不改写原文）
- 各分类分别**轮流混排**：短标题每类 20 条、长段每类 20 条，合计 200
- 文本归一化：· … ∼ 汉字缩写等键盘打不出的字符转成可输入形式（src/text_normalize.py）
- 幂等：按 (link, length) 去重，重跑不重复；旧库里的长段直接复用，不重复抓页面
部署: 服务器 crontab 每天凌晨执行（见 DEPLOY.md 约定）。
"""
import html
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, deque
from email.utils import parsedate_to_datetime

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEWS_PATH = os.path.join(BASE, 'data', 'news.json')
MAX_ITEMS = 200
TIMEOUT = 20
CLASSIFY_BATCH = 30   # 一次送多少条素材给模型打难度标签
CLASSIFY_RETRY = 3    # 同一批连续失败几次才降级（30 条 -> 5 条 -> 剔除）

SHORT_PER_CAT = 20    # 每个分类保留多少条短标题
LONG_PER_CAT = 20     # 每个分类保留多少条长段落
TITLE_MIN, TITLE_MAX = 5, 50      # 短标题的有效字符区间（标题几乎都远小于 50）
PARA_MIN, PARA_MAX = 80, 120      # 长段的有效字符区间
PARA_FETCH_MAX = 45   # 每类最多抓多少个文章页（实测约 7 成能凑出合格段落，含重试余量）
PARA_DELAY = 0.25     # 抓文章页的间隔，礼节性限速

RSS_FEEDS = [
    ('politics', 'https://www.yna.co.kr/rss/politics.xml'),
    ('economy', 'https://www.yna.co.kr/rss/economy.xml'),
    ('society', 'https://www.yna.co.kr/rss/society.xml'),
    ('international', 'https://www.yna.co.kr/rss/international.xml'),
    ('culture', 'https://www.yna.co.kr/rss/culture.xml'),
]

# 字符归一化：把键盘打不出的字符（· … ∼ 汉字缩写等）转成可输入形式
sys.path.insert(0, BASE)
from src.text_normalize import clean_content, has_untypeable, count_content_chars  # noqa: E402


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
    n = count_content_chars(t)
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
    """拉取单个 RSS，返回 [(title, link, date), ...]。失败返回 []。

    这里**不再**过滤标题合法性：标题超长/带无价值前缀的文章，其正文段落仍可能是
    很好的长段素材。合法性判断交给短标题那一侧（`is_valid_title`），两路互不影响。
    """
    raw = None
    for attempt in range(2):
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 ah-ah-korean-material-fetch/1.0'})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                raw = resp.read().decode('utf-8', errors='replace')
            break
        except Exception as e:
            if attempt == 1:
                print(f'[抓取失败] {url}: {e}')
            else:
                time.sleep(1.5)
    if raw is None:
        return []
    items = []
    try:
        root = ET.fromstring(raw)
        for item in root.iter('item'):
            title = clean_title(item.findtext('title') or '')
            link = (item.findtext('link') or '').strip()
            date = (item.findtext('pubDate') or '').strip()
            if title and link:
                items.append((title, link, date))
    except ET.ParseError as e:
        print(f'[解析失败] {url}: {e}')
    return items


# ---- 长段落：解析文章页正文 -------------------------------------------------
STORY_RE = re.compile(r'<article[^>]*id="articleWrap"[^>]*>(.*?)</article>', re.S)
P_RE = re.compile(r'<p[^>]*>(.*?)</p>', re.S)
# 图片说明、侧栏推荐、脚本样式：都不是正文。图注在 <figcaption> 里，
# 且末尾常跟「2026.11.2 홍길동@yna.co.kr」，靠文本特征过滤会漏，必须整块剔掉。
DROP_BLOCKS_RE = re.compile(r'<(figure|figcaption|aside|script|style)\b[^>]*>.*?</\1>', re.S)
# 署名前缀：「(전남광주=연합뉴스) 정다움 기자 = 」——去掉但保留其后的正文。
# 先去掉括号里的发稿地，再去掉「XXX 기자 = 」，两种形态在正文里都出现过
# （(서울=연합뉴스) 后面不一定跟「기자 =」）。
BYLINE_RE = re.compile(r'^\([^)]{0,40}연합뉴스\)\s*')
CREDIT_RE = re.compile(r'^[\w가-힣\s]{0,20}(?:기자|특파원)\s*=\s*')
# 正文尾部/噪声行：版权声明、记者邮箱、图片来源、「更多新闻」导流文案
NOISE_PATTERNS = (
    re.compile(r'무단\s*전재|재배포|재판매|AI\s*학습|송고|©|제보는|구글\s*검색'),
    re.compile(r'@'),                          # 正文段落不含邮箱，图注几乎都带
    re.compile(r'^\[[^\]]{0,60}\]$'),          # [한국폴리텍대학 제공] 这类图片说明
    re.compile(r'제\s*공\s*[,\]]'),            # 「…제공, 재판매 및 DB 금지」
    re.compile(r'^[◇▲■□◆]'),                  # 小标题，不是句子
    re.compile(r'\{\{'),                       # 未渲染的模板占位符
)


def _clean_para(s):
    """段落清洗：去标签/实体、压空白、去署名、归一化键盘打不出的字符。"""
    t = html.unescape(re.sub(r'<[^>]+>', '', s or ''))
    t = re.sub(r'\s+', ' ', t.replace('\u3000', ' ')).strip()
    if not t:
        return ''
    t = CREDIT_RE.sub('', BYLINE_RE.sub('', t))
    return clean_content(t)


def _cut_at(text, budget):
    """截到「有效字符不超过 budget」，优先落在句末，实在不行退到词边界。

    句末只认 `[.!?]` 后跟空白或结尾的位置，避免把 `1.5%`、`U.S.` 里的点当句号。
    """
    count = 0
    limit = 0
    for i, ch in enumerate(text):
        if not ch.isspace() and not unicodedata.category(ch).startswith('P'):
            count += 1
        if count > budget:
            break
        limit = i + 1
    head = text[:limit]
    for m in reversed(list(re.finditer(r'[.!?](?=\s|$)', head))):
        cand = head[:m.end()].strip()
        if count_content_chars(cand) >= 10:
            return cand
    # 没有句界就退到逗号/空格，并去掉尾部的「, 」。韩联社单句常 60-75 字，
    # 区间只有 80-120，硬等句号会大面积凑不出长度。
    for sep in (', ', ' '):
        idx = head.rfind(sep)
        if idx > 0:
            cand = head[:idx].rstrip(' ,.').strip()
            if count_content_chars(cand) >= 10:
                return cand
    return ''


def build_paragraph(paragraphs):
    """把正文段落拼成有效字符在 [PARA_MIN, PARA_MAX] 的句群；凑不出来返回 None。

    三级策略，越靠前质量越好：
    1. 单独一段就落在区间内——句子完整，直接用；
    2. 连续几段累加不超上限——段落边界天然完整；
    3. 累加到 80 字后从下一段截到句末（或词边界）补齐。
    韩联社单句常有 60-75 字，两句相加就破 120，只靠整段/整句会大面积凑不满。
    """
    paras = [p for p in paragraphs if count_content_chars(p) >= 15]
    for p in paras:
        if PARA_MIN <= count_content_chars(p) <= PARA_MAX:
            return p

    acc, total = [], 0
    for p in paras:
        n = count_content_chars(p)
        if n > PARA_MAX:               # 超长单段：截到区间内，不行就看下一段
            cut = _cut_at(p, PARA_MAX)
            if PARA_MIN <= count_content_chars(cut) <= PARA_MAX:
                return cut
            continue
        if total + n <= PARA_MAX:
            acc.append(p)
            total += n
            if total >= PARA_MIN:
                return ' '.join(acc)
            continue
        cut = _cut_at(p, PARA_MAX - total)
        if cut:
            cand = ' '.join(acc + [cut])
            if PARA_MIN <= count_content_chars(cand) <= PARA_MAX:
                return cand
        break
    return None


def fetch_paragraph(link):
    """抓文章页，返回 80-120 有效字符的正文句群；失败返回 None。"""
    req = urllib.request.Request(link, headers={
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) ah-ah-korean-material-fetch/1.0',
        'Accept-Language': 'ko-KR,ko;q=0.9',
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            page = resp.read().decode('utf-8', errors='replace')
    except Exception:
        return None
    m = STORY_RE.search(page)
    if not m:
        return None
    # 先整块剔掉 figure/figcaption/aside，图注和「相关新闻」不会混进正文
    body = DROP_BLOCKS_RE.sub(' ', m.group(1))
    paragraphs = []
    for raw in P_RE.findall(body):
        t = _clean_para(raw)
        if not t or any(p.search(t) for p in NOISE_PATTERNS):
            continue
        if not re.search(r'[가-힣]', t):
            continue
        paragraphs.append(t)
    text = build_paragraph(paragraphs)
    if not text:
        return None
    # 归一化后仍含打不出的字符（生僻汉字/箭头等）就放弃，不做二次替换
    if has_untypeable(text):
        return None
    return text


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
            '你是韩语新闻的翻译。将下列韩语新闻素材逐条翻译成通顺简洁的中文——'
            '可能是新闻标题，也可能是新闻正文段落，都按原文完整翻译，不要增删信息。'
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


def classify_missing(merged):
    """只给韩联社原始标题离线标注难度；不改写标题内容。

    返回 `(ok, unresolved)`：
      - `ok=False` 表示 AI 整体不可用（缺 key / 模块加载失败），调用方应保留旧库不写；
      - `unresolved` 是**个别分不出来**的条目，调用方负责剔除后照常写库。
    空 `unresolved` 表示全部成功。

    为什么改成多级降级：原实现任何一批出错就 `return False` 让整轮不写库，
    而一批 30 条里只要模型少返一个标签、多带一个空格，这一天就算白跑
    （线上实测第 6 批「分类数量或标签无效」，整轮作废、news.json 好几天没动）。
    现在整批失败先重试，仍不行就拆成 5 条一组重试，最后还分不出来的单独剔除，
    不再让一两条坏数据拖垮当天的全部素材。
    """
    missing = [it for it in merged if it.get('difficulty_source') != 'ai']
    if not missing:
        return True, []
    try:
        sys.path.insert(0, BASE)
        from src import ai_handler
    except Exception as e:
        print(f'[难度分类] 无法加载 AI 模块: {e}')
        return False, []
    if ai_handler.client is None:
        print('[难度分类] 无 DEEPSEEK_API_KEY，跳过更新')
        return False, []

    def classify_batch(batch):
        """单次分类调用；返回与 batch 等长的标签。校验不过就抛异常。"""
        prompt = (
            '你是韩语教育专家，只判断每条韩联社新闻素材（新闻标题或新闻正文段落）'
            '对韩语学习者的语言难度，不得改写原文。'
            'easy 适合初级学习者：常见词汇、直接语序、简单表达；'
            'medium 适合中级：一般新闻词汇、常见复合结构；'
            'hard 适合高级：专业或抽象词汇、复杂压缩表达或较难语法。'
            '注意段落素材按整体句式与词汇判断，不要因为它比标题长就默认更难。'
            '只返回 JSON：{"difficulties":["easy|medium|hard", ...]}，数量和顺序必须与输入完全一致。\n'
            + json.dumps([it['content'] for it in batch], ensure_ascii=False)
        )
        response = ai_handler.client.chat.completions.create(
            model=ai_handler.MODEL,
            messages=[{"role": "user", "content": prompt}],
            response_format={'type': 'json_object'},
            temperature=0,
            extra_body=ai_handler.NO_THINKING,
        )
        content = (response.choices[0].message.content or '').strip()
        if not content:
            raise ValueError('空响应')
        # 归一化：模型偶尔会返回 "Medium" / " medium"，先统一再校验
        values = [str(v).strip().lower() for v in json.loads(content).get('difficulties', [])]
        if len(values) != len(batch):
            raise ValueError(f'数量不符 {len(values)} vs {len(batch)}')
        invalid = sorted({v for v in values if v not in ('easy', 'medium', 'hard')})
        if invalid:
            raise ValueError(f'标签非法 {invalid[:3]}')
        return values

    def classify_chunk(chunk):
        """带重试地给一小批打标签；连续失败返回 None。"""
        last = ''
        for attempt in range(CLASSIFY_RETRY):
            try:
                return classify_batch(chunk)
            except Exception as e:
                last = e
                if attempt < CLASSIFY_RETRY - 1:
                    time.sleep(0.4 * (attempt + 1))
        print(f'[难度分类] {len(chunk)} 条连续 {CLASSIFY_RETRY} 次失败: {last}')
        return None

    def apply(items, values):
        for item, difficulty in zip(items, values):
            item['difficulty'] = difficulty
            item['difficulty_source'] = 'ai'

    unresolved = []
    for i in range(0, len(missing), CLASSIFY_BATCH):
        batch = missing[i:i + CLASSIFY_BATCH]
        values = classify_chunk(batch)
        if values is not None:
            apply(batch, values)
            continue
        # 整批失败 -> 拆成小批，一两条脏数据不该连坐整批
        print(f'[难度分类] 第 {i // CLASSIFY_BATCH + 1} 批整批失败，降级为 5 条一组重试')
        for j in range(0, len(batch), 5):
            chunk = batch[j:j + 5]
            values = classify_chunk(chunk)
            if values is None:
                unresolved.extend(chunk)
            else:
                apply(chunk, values)
    return True, unresolved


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


def length_kind(text):
    """按有效字符数判定素材形态：short=短标题(5-50) / long=长段(80-120) / None=不合格。"""
    n = count_content_chars(text or '')
    if TITLE_MIN <= n <= TITLE_MAX:
        return 'short'
    if PARA_MIN <= n <= PARA_MAX:
        return 'long'
    return None


def make_item(content, cat, link, date_raw, kind):
    return {
        'content': content,
        'translation': '',
        'difficulty': '',   # 后续离线 AI 分类，正文保持韩联社原文
        'length': kind,
        'source': f'韩联社·{cat}',
        'link': link,
        'date': format_date(date_raw),
    }


def main():
    fetched_by_cat = {}
    for cat, url in RSS_FEEDS:
        items = fetch_feed(url)
        print(f'[分类 {cat}] 抓到 {len(items)} 条')
        fetched_by_cat[cat] = items
    fetched_total = sum(len(v) for v in fetched_by_cat.values())

    # 读旧库（可能不存在）
    old = []
    if os.path.exists(NEWS_PATH):
        try:
            with open(NEWS_PATH, encoding='utf-8') as f:
                old = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f'[警告] 旧 news.json 读取失败（按空库处理）: {e}')

    # 旧库按 (link, 形态) 建索引：同一篇文章的段落已经抓过，就不再请求页面
    old_by_pair = {}
    for it in old:
        kind = length_kind(it.get('content'))
        if kind and it.get('link'):
            old_by_pair.setdefault((it['link'], kind), it)

    def get_or_make(content, cat, link, date_raw, kind):
        """旧库里已有同 (link, 形态) 且正文一致时直接复用——保住已标好的难度和译文。"""
        cached = old_by_pair.get((link, kind))
        if cached and cached.get('content') == content:
            item = dict(cached)
            item['date'] = format_date(date_raw) or cached.get('date', '')
            return item
        return make_item(content, cat, link, date_raw, kind)

    short_by_cat, long_by_cat = {}, {}
    seen_contents = set()     # 跨分类去重（同一条新闻可能同时出现在多个 RSS）
    page_fetches = 0
    for cat, items in fetched_by_cat.items():
        shorts, longs = [], []
        attempts = 0
        for title, link, date_raw in items:
            if len(shorts) < SHORT_PER_CAT and title not in seen_contents and is_valid_title(title):
                seen_contents.add(title)
                shorts.append(get_or_make(title, cat, link, date_raw, 'short'))

            if len(longs) < LONG_PER_CAT:
                cached = old_by_pair.get((link, 'long'))
                para = (cached or {}).get('content')
                if not (para and length_kind(para) == 'long'):
                    para = None
                    if attempts < PARA_FETCH_MAX:
                        attempts += 1
                        page_fetches += 1
                        para = fetch_paragraph(link)
                        time.sleep(PARA_DELAY)
                if para and para not in seen_contents:
                    seen_contents.add(para)
                    longs.append(get_or_make(para, cat, link, date_raw, 'long'))

            if len(shorts) >= SHORT_PER_CAT and len(longs) >= LONG_PER_CAT:
                break
        short_by_cat[cat] = shorts
        long_by_cat[cat] = longs
        print(f'[分类 {cat}] 短标题 {len(shorts)} 条, 长段 {len(longs)} 条（本轮抓文章页 {attempts} 次）')

    new_items = interleave_by_category(short_by_cat) + interleave_by_category(long_by_cat)

    # 旧库条目按 (link, 形态) 与归一化正文双重去重，避免和本轮新条目重复
    new_pairs = {(it.get('link'), it.get('length')) for it in new_items}
    old_kept = [it for it in old
                if (it.get('link'), length_kind(it.get('content'))) not in new_pairs]
    seen_norm = {clean_content(c) for c in seen_contents}
    merged = new_items + [it for it in old_kept
                          if clean_content(it.get('content') or '') not in seen_norm]

    # 统一按有效字符重算形态：旧库里 26-50 字的「长标题」会归为 short，仍可用；
    # 51-79 字既不满足标题上限也不满足段落下限，丢弃。
    kept = []
    for item in merged:
        kind = length_kind(item.get('content'))
        if not kind:
            continue
        item['length'] = kind
        kept.append(item)
    merged = kept
    # 保留最近 MAX_ITEMS 条（新在前，旧的按文件顺序截断）
    if len(merged) > MAX_ITEMS:
        merged = merged[:MAX_ITEMS]

    ok, unresolved = classify_missing(merged)
    if not ok:
        print('[难度分类] AI 不可用，保留现有 news.json；本次不写入')
        sys.exit(1)
    if unresolved:
        dropped = {it['content'] for it in unresolved}
        merged = [it for it in merged if it['content'] not in dropped]
        print(f'[难度分类] {len(unresolved)} 条无法分类，已从本轮候选剔除（其余素材照常入库）')
    if not merged:
        print('[难度分类] 没有任何可用素材，保留现有 news.json；本次不写入')
        # 非 0 退出：cron 里的 `&& sudo systemctl restart ahah` 就不会白重启一次
        sys.exit(1)

    # 批量翻译缺失的条目（幂等：已翻译的不再翻；失败留空下次自动补）
    translated = translate_missing(merged)

    os.makedirs(os.path.dirname(NEWS_PATH) or '.', exist_ok=True)
    with open(NEWS_PATH, 'w', encoding='utf-8') as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)

    short_n = sum(1 for it in merged if it['length'] == 'short')
    long_n = sum(1 for it in merged if it['length'] == 'long')
    cell_dist = Counter((it.get('difficulty'), it.get('length')) for it in merged)
    has_tr = sum(1 for it in merged if it.get('translation'))
    print(f'--- 完成: 新抓 {fetched_total} 条, 保留旧 {len(old_kept)} 条, 共 {len(merged)} 条 '
          f'(短标题 {short_n} / 长段 {long_n}), 抓文章页 {page_fetches} 次, '
          f'新翻译 {translated} 条, 已翻译 {has_tr}/{len(merged)} 条')
    for difficulty in ('easy', 'medium', 'hard'):
        for length in ('short', 'long'):
            count = cell_dist[(difficulty, length)]
            print(f'[素材格] {difficulty}/{length}: {count} 条' + ('（缺素材）' if not count else ''))
    # 分类分布：曾经因为截断 politics/economy 吃满配额，这里打出来便于确认修复生效
    dist = Counter((it.get('source') or '未知').replace('韩联社·', '') for it in merged)
    print('--- 分类分布: ' + '，'.join(f'{k} {v}' for k, v in dist.most_common()))


if __name__ == '__main__':
    main()
