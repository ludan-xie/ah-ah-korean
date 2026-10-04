# -*- coding: utf-8 -*-
"""
文本库导入脚本：从三个 Word 文档解析素材，合并去重后写入 data/*.json。

用法: python scripts/import_docs.py
输入: 歌词打字练习素材库.docx / 韩剧台词打字练习分级文库.docx / TOPIK阅读真题200句.docx（项目根目录）
输出: data/lyrics.json / data/drama.json / data/topik.json + scripts/import_report.txt
"""
import json
import os
import re
import sys

from docx import Document

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE, 'data')
REPORT_LINES = []

# 正文归一化：在 clean() 的空格清洗之上，再把键盘打不出的字符（· … ∼ 汉字等）
# 转成可输入形式。只能用于 content —— translation/source 里有中文汉字，
# 过了映射会把"中国"变成"중国"。
sys.path.insert(0, BASE)
from src.text_normalize import clean_content  # noqa: E402

# ---------- 韩文出处 -> 中文翻译映射（歌词） ----------
SONG_CN = {
    'Cheer Up': 'Cheer Up',
    '가사발췌': '歌词节选',
    '거짓말': '谎言',
    '기타가요가사': '其他歌曲歌词',
    '꽃길': '花路',
    '다시 만난 세계': '再次重逢的世界',
    '러브다이브': 'LOVE DIVE',
    '러시안룰렛': '俄罗斯轮盘',
    '밤편지': '夜信',
    '봄날': '春日',
    '불꽃': '火花',
    '비밀정원': '秘密花园',
    '시적가사': '诗意歌词',
    '아파': '痛',
    '예쁘다': '漂亮',
    '이브 프시케': '伊芙·普赛克',
    '좋은날': '好日子',
}
ARTIST_CN = {
    'TWICE': 'TWICE',
    '기타가요곡': '其他歌曲',
    '빅뱅': 'BIGBANG',
    '소녀시대': '少女时代',
    '아이브': 'IVE',
    '레드벨벳': 'Red Velvet',
    '아이유': 'IU',
    '방탄소년단': 'BTS',
    '(여자)아이들': '(G)I-DLE',
    '오마이걸': 'OH MY GIRL',
    '투애니원': '2NE1',
    '세븐틴': 'SEVENTEEN',
    '르세라핌': 'LE SSERAFIM',
}


def clean(s):
    """克制清洗：去首尾空白、连续空格缩成一个、全角空格转半角。不改动内容。"""
    if s is None:
        return ''
    return re.sub(r'\s+', ' ', s.replace('　', ' ')).strip()


def report(msg):
    print(msg)
    REPORT_LINES.append(msg)


NUM_RE = re.compile(r'^\d+[.．、]\s*')


def parse_lyrics(path):
    """歌词：`序号. 韩语歌词｜中文翻译｜歌名‑歌手`"""
    doc = Document(path)
    items = []
    cur = None
    for p in doc.paragraphs:
        p = p.text.strip()
        if not p:
            continue
        m_title = re.match(r'^(浅烘|中烘|深烘)[·‑]?(短|长)', p)
        if m_title:
            cur = (m_title.group(1), m_title.group(2))
            continue
        m_num = re.match(r'^\d+[.．、]\s*', p)
        if not m_num:
            report(f'[歌词] 跳过无法识别的段落: {p[:40]}')
            continue
        parts = p.split('｜')
        if len(parts) < 3:
            report(f'[歌词] 分段不足: {p[:60]}')
            continue
        if not cur:
            report(f'[歌词] 缺少分组标题: {p[:40]}')
            continue
        content = clean_content(NUM_RE.sub('', parts[0]))
        translation = clean(parts[1])
        source = clean(parts[2])

        # 出处：拆 歌名-歌手，翻译成中文
        m = re.split(r'[‑\-—]', source, maxsplit=1)
        song = m[0].strip() if m else source
        artist = m[1].strip() if len(m) > 1 else ''
        song_cn = SONG_CN.get(song, '')
        artist_norm = re.match(r'^(.+?)[（(]', artist).group(1).strip() if re.match(r'^(.+?)[（(]', artist) else artist
        artist_cn = ARTIST_CN.get(artist_norm, '')
        cn_parts = []
        if song_cn:
            cn_parts.append(song_cn)
        if artist_cn:
            cn_parts.append(artist_cn)
        source_full = ' - '.join(x for x in [song, artist] if x)
        source_cn = ' · '.join(x for x in [song_cn, artist_cn] if x) if cn_parts else ''
        # source 字段：韩文原名（中文翻译）
        if source_cn:
            source_val = f'{source_full}（{source_cn}）'
        else:
            source_val = source_full
            report(f'[歌词] 出处缺中文翻译（待校对）: {source_full}')
        # 出处只存 source 字段，前端 meta-line 显示，不拼进翻译文本
        items.append({
            'content': content,
            'translation': translation,
            'difficulty': {'浅烘': 'easy', '中烘': 'medium', '深烘': 'hard'}[cur[0]],
            'length': 'short' if cur[1] == '短' else 'long',
            'source': source_val,
        })
    return items


def parse_drama(path):
    """台词：`序号. 韩语台词｜中文翻译【剧名】`，个别带 `-角色名` 标注"""
    doc = Document(path)
    items = []
    cur = None
    for p in doc.paragraphs:
        p = p.text.strip()
        if not p:
            continue
        m_title = re.match(r'^(浅烘|中烘|深烘)[·‑]?(短|长)', p)
        if m_title:
            cur = (m_title.group(1), m_title.group(2))
            continue
        m_num = re.match(r'^\d+[.．、]\s*', p)
        if not m_num:
            report(f'[台词] 跳过无法识别的段落: {p[:40]}')
            continue
        parts = p.split('｜')
        if len(parts) < 2:
            report(f'[台词] 分段不足: {p[:60]}')
            continue
        if not cur:
            report(f'[台词] 缺少分组标题: {p[:40]}')
            continue
        content = clean_content(NUM_RE.sub('', parts[0]))
        trans_raw = clean(parts[1])

        # 出处【剧名】与角色标注 `-角色名`
        m_src = re.search(r'【([^】]+)】', trans_raw)
        source = m_src.group(1).strip() if m_src else ''
        translation = clean(re.sub(r'【[^】]+】', '', trans_raw)) if m_src else trans_raw
        m_char = re.search(r'[‑\-—]([가-힣A-Za-z]+)$', content)
        if m_char:
            char_ko = m_char.group(1)
            content = clean_content(re.sub(r'[‑\-—]' + char_ko + r'$', '', content))
            translation = re.sub(r'[—\-－]+任率$', '', translation) if char_ko == '임솔' else translation
            source = f'{source} · {char_ko}(任率)' if char_ko == '임솔' else f'{source} · {char_ko}'
        # 出处只存 source 字段，前端 meta-line 显示，不拼进翻译文本
        items.append({
            'content': content,
            'translation': translation,
            'difficulty': {'浅烘': 'easy', '中烘': 'medium', '深烘': 'hard'}[cur[0]],
            'length': 'short' if cur[1] == '短' else 'long',
            'source': source,
        })
    return items


def parse_topik(path):
    """TOPIK：`序号｜真题出处(35회 1번)｜韩语原句｜中文翻译`，分组标题 `浅烘‑短（易｜≤45字符）`"""
    doc = Document(path)
    items = []
    cur = None
    for p in doc.paragraphs:
        p = p.text.strip()
        if not p:
            continue
        m_title = re.match(r'^(浅烘|中烘|深烘)[·‑]?(短|长)', p)
        if m_title:
            cur = (m_title.group(1), m_title.group(2))
            continue
        parts = p.split('｜')
        if len(parts) < 4:
            report(f'[TOPIK] 分段不足: {p[:60]}')
            continue
        if not cur:
            report(f'[TOPIK] 缺少分组标题: {p[:40]}')
            continue
        origin = clean(parts[1])
        content = clean_content(parts[2])
        translation = clean(parts[3])
        # 出处：35회 1번 -> 第35届真题第1题；35회 39보기 -> 第35届真题第39题选项（存中文，前端直接显示）
        m_round = re.match(r'^(\d+)회\s*(\d+)번?$', origin)
        m_bogi = re.match(r'^(\d+)회\s*(\d+)보기$', origin)
        if m_round:
            origin_cn = f'第{m_round.group(1)}届真题第{m_round.group(2)}题'
        elif m_bogi:
            origin_cn = f'第{m_bogi.group(1)}届真题第{m_bogi.group(2)}题选项'
        else:
            origin_cn = origin
            report(f'[TOPIK] 出处格式未识别（待校对）: {origin}')
        # 出处只存 source 字段（中文），前端 meta-line 显示，不拼进翻译文本
        items.append({
            'content': content,
            'translation': translation,
            'difficulty': {'浅烘': 'easy', '中烘': 'medium', '深烘': 'hard'}[cur[0]],
            'length': 'short' if cur[1] == '短' else 'long',
            'source': origin_cn,
        })
    return items


def merge_with_old(old_path, new_items, name):
    """新旧合并（幂等）：文档条目全保留，旧库只保留文档未覆盖的独有条目。
    无论运行多少次结果一致，可重复执行（文档更新后重跑即可）。"""
    old = []
    if os.path.exists(old_path):
        with open(old_path, encoding='utf-8') as f:
            old = json.load(f)
    new_contents = {it['content'] for it in new_items}
    old_extra = []
    for it in old:
        if it['content'] in new_contents:
            continue
        it = dict(it)
        it.setdefault('source', '')  # 旧库条目无 source，统一补空
        old_extra.append(it)
    merged = new_items + old_extra
    report(f'[{name}] 文档 {len(new_items)} 条 + 旧库独有 {len(old_extra)} 条 -> 共 {len(merged)} 条'
           f'（旧库 {len(old)} 条中被文档覆盖 {len(old) - len(old_extra)} 条）')
    return merged


def write_json(path, items):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def main():
    lyrics = parse_lyrics(os.path.join(BASE, '歌词打字练习素材库.docx'))
    drama = parse_drama(os.path.join(BASE, '韩剧台词打字练习分级文库.docx'))
    topik = parse_topik(os.path.join(BASE, 'TOPIK阅读真题200句.docx'))

    report(f'--- 解析结果 ---')
    report(f'歌词: {len(lyrics)} 条 | 台词: {len(drama)} 条 | TOPIK: {len(topik)} 条')

    for name, items, fn in [('歌词', lyrics, 'lyrics.json'), ('台词', drama, 'drama.json'), ('TOPIK', topik, 'topik.json')]:
        merged = merge_with_old(os.path.join(DATA_DIR, fn), items, name)
        write_json(os.path.join(DATA_DIR, fn), merged)
        # 分组统计
        from collections import Counter
        c = Counter((it['difficulty'], it['length']) for it in merged)
        report(f'  分组: ' + ' | '.join(f'{d}/{l}={n}' for (d, l), n in sorted(c.items())))
        # 长度分布
        lens = [len(it['content']) for it in merged]
        report(f'  长度: min={min(lens)} max={max(lens)} 平均={sum(lens)//len(lens)}')

    report(f'--- 完成，报告输出至 scripts/import_report.txt ---')
    with open(os.path.join(BASE, 'scripts', 'import_report.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(REPORT_LINES))


if __name__ == '__main__':
    main()
