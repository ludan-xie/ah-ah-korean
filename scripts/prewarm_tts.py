# -*- coding: utf-8 -*-
"""
预热朗读缓存：把 data/ 四库的全部素材合成 mp3 存入 instance/tts_cache/。

用法: python scripts/prewarm_tts.py
- 串行 + 每条新请求间隔 1 秒：微软接口对高频请求会限流（国内 IP 尤其敏感）
- 可随时 Ctrl+C 中断，重跑只补没合成过的（缓存天然幂等）
- 上线前跑一遍还能用真实数据量提前暴露 403 类连通性问题
"""
import json
import os
import re
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from src import tts  # noqa: E402
from src.text_normalize import clean_content  # noqa: E402

DATA_DIR = os.path.join(BASE, 'data')
FILES = ('lyrics.json', 'drama.json', 'topik.json', 'news.json')
SLEEP = 1.0


def collect_texts():
    texts, seen = [], set()
    for name in FILES:
        path = os.path.join(DATA_DIR, name)
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8') as f:
            for it in json.load(f):
                # 与素材生成及前端朗读的归一化一致，确保预热键能被实际请求命中。
                c = re.sub(r'\s+', ' ', clean_content(it.get('content') or '')).strip()
                if c and c not in seen and len(c) <= tts.MAX_TEXT_LEN:
                    seen.add(c)
                    texts.append(c)
    return texts


def main():
    if not tts.is_available():
        print('[预热] 未安装 edge-tts：先 pip install -r requirements.txt')
        return 1
    texts = collect_texts()
    print(f'[预热] 去重后共 {len(texts)} 条')
    ok = cached = fail = 0
    for i, text in enumerate(texts, 1):
        try:
            if tts.is_cached(text):
                cached += 1
            else:
                tts.get_audio_path(text)
                ok += 1
                time.sleep(SLEEP)  # 只给真正发出去的请求限速
        except Exception as e:
            fail += 1
            print(f'[{i}/{len(texts)}] 失败: {type(e).__name__}: {e}')
        if i % 25 == 0 or i == len(texts):
            print(f'[预热] 进度 {i}/{len(texts)}  新合成 {ok}  已有缓存 {cached}  失败 {fail}')
    print(f'[预热] 完成：新合成 {ok}，已有缓存 {cached}，失败 {fail}')
    return 0 if fail == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
