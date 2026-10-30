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
"""

import re
import unicodedata


def count_content_chars(text):
    """统计素材有效字符数，忽略空白字符和 Unicode 标点。"""
    return sum(
        1 for char in text
        if not char.isspace() and not unicodedata.category(char).startswith('P')
    )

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
