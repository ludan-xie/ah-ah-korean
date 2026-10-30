# -*- coding: utf-8 -*-
"""
一次性清洗 data/ 下四个素材库的 content 字段（幂等，可重跑）。

把键盘打不出的字符（· … ∼ 汉字缩写、全角标点等）归一化为可直接输入的
等价形式，映射表见 src/text_normalize.py。

用法:
    python scripts/clean_materials.py          # 清洗并写回，打印报告
    python scripts/clean_materials.py --check  # 只检查不写回；发现脏字符退出码 1

只改 content：translation/source 里的 ·、… 是展示用途，不参与打字比对。
"""
import argparse
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from src.text_normalize import clean_content, has_untypeable, count_content_chars  # noqa: E402

DATA_DIR = os.path.join(BASE, 'data')
MATERIAL_FILES = ('lyrics.json', 'drama.json', 'topik.json', 'news.json')
SHORT_MAX = 25  # 长短分界，与 fetch_news.py 保持一致


def _count_dupe_contents(items):
    """返回出现重复的 content 种数（历史遗留重复 vs 清洗新产生要分开看）。"""
    seen = {}
    for it in items:
        c = it.get('content') or ''
        if c:
            seen[c] = seen.get(c, 0) + 1
    return sum(1 for n in seen.values() if n > 1)


def clean_file(path, recompute_length=False, write=True):
    """清洗单个文件，返回 (stats, examples)。examples 为 (清洗前, 清洗后) 前几条。"""
    with open(path, encoding='utf-8') as f:
        items = json.load(f)

    dirty_before = sum(1 for it in items if has_untypeable(it.get('content') or ''))
    dupes_before = _count_dupe_contents(items)

    examples = []
    residual = []
    not_idempotent = []
    flips = []
    changed = False
    for it in items:
        c = it.get('content') or ''
        if not c:
            continue
        new_c = clean_content(c)
        if new_c != c:
            changed = True
            if len(examples) < 3:
                examples.append((c, new_c))
            it['content'] = new_c
        if has_untypeable(new_c):
            residual.append(new_c)
        if clean_content(new_c) != new_c:
            not_idempotent.append(new_c)
        if recompute_length:
            new_len = 'short' if count_content_chars(new_c) <= SHORT_MAX else 'long'
            if it.get('length') != new_len:
                flips.append((new_c, it.get('length'), new_len))
                it['length'] = new_len
                changed = True

    dirty_after = sum(1 for it in items if has_untypeable(it.get('content') or ''))
    dupes_after = _count_dupe_contents(items)

    # 有残留/非幂等一律不写回，避免把半成品落盘
    if write and changed and not residual and not not_idempotent:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False, indent=2)

    stats = {
        'total': len(items),
        'dirty_before': dirty_before,
        'dirty_after': dirty_after,
        'residual': len(residual),
        'nonidem': len(not_idempotent),
        'dupes_before': dupes_before,
        'dupes_after': dupes_after,
        'dupes_created': dupes_after - dupes_before,
        'flips': flips,
    }
    return stats, examples


def main(argv=None):
    ap = argparse.ArgumentParser(description='清洗素材库 content 字段中键盘打不出的字符')
    ap.add_argument('--check', action='store_true', help='只检查不写回；发现脏字符退出码 1')
    ap.add_argument('files', nargs='*', help='素材文件名（默认 data/ 下全部四库）')
    args = ap.parse_args(argv)

    rc = 0
    for name in (args.files or MATERIAL_FILES):
        path = os.path.join(DATA_DIR, name)
        if not os.path.exists(path):
            print(f'[{name}] 不存在，跳过')
            continue
        stats, examples = clean_file(path, recompute_length=(name == 'news.json'),
                                     write=not args.check)
        if args.check:
            if stats['dirty_before']:
                rc = 1
            print(f"[{name}] 共 {stats['total']} 条，脏 {stats['dirty_before']} 条"
                  + (' ← 需要清洗' if stats['dirty_before'] else ''))
            continue
        print(f"[{name}] 共 {stats['total']} 条，脏 {stats['dirty_before']} → {stats['dirty_after']}，"
              f"残留 {stats['residual']}，重复 {stats['dupes_before']}→{stats['dupes_after']} 种"
              f"（新增 {stats['dupes_created']}），length 翻转 {len(stats['flips'])}")
        for old, new in examples:
            print(f'    例: {old[:48]} → {new[:48]}')
        for content, old_len, new_len in stats['flips']:
            print(f'    length: {old_len} → {new_len}  {content[:48]}')
        if stats['residual'] or stats['nonidem']:
            rc = 1
            print(f"    !! 残留 {stats['residual']} 条无法清洗（未写回），请检查映射表")
    return rc


if __name__ == '__main__':
    sys.exit(main())
