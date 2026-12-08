# -*- coding: utf-8 -*-
"""
素材文本归一化：把键盘打不出的字符转换成可直接输入的等价形式。

背景：素材库 content 字段里混入过 ·（中间点）、…（单字符省略号）、汉字缩写
（新闻标题）、∼、全角标点等 —— 韩语 두벌식 和英文键盘都没有这些键位，
逐字符比对时用户永远打不对。这里集中维护映射表：

- scripts/fetch_news.py       每日抓取的新闻标题
- scripts/import_docs.py      文档导入的正文
- src/ai_handler.py           AI 生成的素材
- scripts/clean_materials.py  一次性清洗 data/*.json（CLI）

注意：templates/ah-ah.html 里有一份等价的 JS 映射（normalizeTyping），
两边手工维护，改这里记得同步那边。

映射为单趟逐字符替换，且任何替换结果都不会再作为键出现（例如 '…' 替换成
三位 ASCII 句点，而 '.' 不是键）——保证 clean_content 幂等，可重复执行。
模块还提供 extract_prosodic_chunks()，供流式 TTS 识别句末与韩语从句连接语尾；
该函数不修改练习文本。
"""

import re
import unicodedata


def count_content_chars(text):
    """统计素材有效字符数，忽略空白字符和 Unicode 标点。"""
    return sum(
        1 for char in text
        if not char.isspace() and not unicodedata.category(char).startswith('P')
    )

# 中文（含扩展 A 与兼容区）。用转义写范围，避免编辑器/转换工具归一化字面量。
CJK_RE = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')


def has_cjk(text):
    """是否包含至少一个中文字符（自定义题材的输入校验用）。"""
    return bool(CJK_RE.search(text or ''))

# 单字符 → 等价可输入形式
MAP = {
    '…': '...',
    '·': ', ', '・': ', ', '•': ', ', '․': ', ', '‧': ', ',
    '∼': '~', '〜': '~', '～': '~',
    '‘': "'", '’': "'", '‚': "'", '‛': "'",
    '“': '"', '”': '"', '„': '"', '‟': '"',
    '　': ' ',
    '、': ',', '。': '.',
    '–': '-', '—': '-', '―': '-', '‒': '-', '‑': '-',
    '【': '[', '】': ']',
}

# 全角标点/字母/数字（U+FF01-U+FF5E）→ 对应半角
for _code in range(0xFF01, 0xFF5F):
    MAP[chr(_code)] = chr(_code - 0xFEE0)
del _code

# 新闻标题里的汉字缩写 → 韩文读音（韩国人念新闻就是读这些音）
# 汉字一律用转义写（李 U+674E 与兼容汉字区的李 U+F9E1 是两个不同字码，
# 字面量会被编辑器/转换工具静默归一化，转义不受影响）
HANJA_MAP = {
    '\u8207': '여',  # 與
    '\u91ce': '야',  # 野
    '\u9751': '청',  # 靑
    '\u97d3': '한',  # 韓
    '\u6734': '박',  # 朴
    '\u674e': '이',  # 李
    '\uf9e1': '이',  # 李（兼容汉字区，与 U+674E 是两个不同字码）
    '\u5c39': '윤',  # 尹
    '\u912d': '정',  # 鄭
    '\u7f8e': '미',  # 美
    '\u91d1': '김',  # 金
    '\u4e2d': '중',  # 中
    '\u524d': '전',  # 前
}
MAP.update(HANJA_MAP)

# 上下文相关的整串替换（先于单字符映射执行；ASCII 箭头/希腊字母没有通用等价键位）
SPECIAL_FIXES = {
    '9만명+α': '9만명 이상',
    '1~2%대↓': '1~2%대 하락',
    '8%→10%': '8%에서 10%로',
}

_WS_RE = re.compile(r'\s+')

# Sentence-final boundaries (IP) and common Korean connective endings (AP).
_SPEECH_BOUNDARY_RE = re.compile(
    r'(?P<ip>[.!?。！？…]+)|'
    r'(?P<ap>(?P<clause>[가-힣]*?(?:지만|아서|어서|해서|가서|와서|돼서|니까|는데|면서|으며|다가|거나|자마자|려고|도록|아도|어도|더라도|고))\s+)'
)


def extract_prosodic_chunks(text, final=False, min_chars=0):
    """Extract completed speech chunks and keep the unfinished tail for streaming TTS.

    Returns ``(chunks, remainder)``. Each chunk has ``text``, ``boundary``, and
    ``pause_ms`` keys. The pause is intentionally short because TTS voices already
    express punctuation prosody; it only bridges separately synthesized audio.

    ``min_chars`` 会先压住过短的连接语尾（AP）块，让它们和后续分句一起合成；
    否则半句话单独送 TTS 会被读成句末语调，听起来一顿一顿的。句末（IP）块
    不受限制；``final=True`` 时剩余未发出的文本会作为 ``end`` 块一并返回。
    """
    chunks = []
    start = 0
    for match in _SPEECH_BOUNDARY_RE.finditer(text):
        if match.group('ip'):
            end = match.end()
            boundary = 'ip'
            pause_ms = 240
        else:
            end = match.start('clause') + len(match.group('clause'))
            boundary = 'ap'
            pause_ms = 40
        chunk_text = text[start:end].strip()
        if chunk_text:
            # 短 AP 块先留在 remainder 里，和后面的分句合并；不要推进 start
            if boundary == 'ap' and min_chars and count_content_chars(chunk_text) < min_chars:
                continue
            chunks.append({
                'text': chunk_text,
                'boundary': boundary,
                'pause_ms': pause_ms,
            })
        start = match.end()

    remainder = text[start:]
    if final:
        tail = remainder.strip()
        if tail:
            chunks.append({'text': tail, 'boundary': 'end', 'pause_ms': 0})
        remainder = ''
    elif len(remainder) > 100:
        split_at = remainder.rfind(' ', 0, 100)
        if split_at < 20:
            split_at = 100
        chunk_text = remainder[:split_at].strip()
        if chunk_text:
            chunks.append({
                'text': chunk_text,
                'boundary': 'length',
                'pause_ms': 40,
            })
        remainder = remainder[split_at:]
    return chunks, remainder


def clean_content(s):
    """把素材正文归一化为键盘可直接输入的形式（幂等，返回新字符串）。"""
    if not s:
        return ''
    s = s.replace('　', ' ')
    for old, new in SPECIAL_FIXES.items():
        if old in s:
            s = s.replace(old, new)
    s = ''.join(MAP.get(ch, ch) for ch in s)
    # 映射可能引入空格（· → ", "），最后统一压缩空白并去首尾
    return _WS_RE.sub(' ', s).strip()


def _is_typeable(ch):
    c = ord(ch)
    return (
        0x20 <= c <= 0x7E          # ASCII 可打印字符
        or 0xAC00 <= c <= 0xD7A3   # 韩文音节 가-힣
        or 0x3131 <= c <= 0x3163   # 兼容字母 ㄱ-ㅎ / ㅏ-ㅣ
        or 0x1100 <= c <= 0x11FF   # 组合用字母（IME 内部形态）
    )


def has_untypeable(s):
    """素材正文里是否还有键盘打不出的字符。"""
    return any(not _is_typeable(ch) for ch in (s or ''))
