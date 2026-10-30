# -*- coding: utf-8 -*-
"""
thinking 开关 A/B 测试：量化「关闭思考」对素材生成与纠错判定的影响。

用法:
    python scripts/ab_test_thinking.py                # 默认 3 轮/组合
    python scripts/ab_test_thinking.py --repeats 5
    python scripts/ab_test_thinking.py --skip-analyze

做法:
    不复制 prompt、不改业务代码 —— 把 ai_handler.client 替换成一个代理，
    只往 create() 里注入 extra_body={'thinking': {...}}，其余参数原样透传。
    因此测的就是线上真实走的 prompt、重试循环和 clean_content 归一化。

输出:
    控制台表格 + scripts/ab_thinking_result.json（原始明细）
"""
import argparse
import json
import os
import re
import sys
import time
from types import SimpleNamespace

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from src.ai_handler import client as REAL_CLIENT  # noqa: E402
from src import ai_handler  # noqa: E402
from src.text_normalize import has_untypeable  # noqa: E402

RESULT_PATH = os.path.join(BASE, 'scripts', 'ab_thinking_result.json')

# TOPIK 生成时明确禁止出现在正文里的词（来自 ai_handler 的 prompt）
TOPIK_BANNED = ['한국어', 'TOPIK', '공부', '시험', '외국어', '학습', '어학당', '문법', '단어']
FALLBACK_MARK = '(自动生成)'


class _Completions:
    def __init__(self, rec):
        self.rec = rec

    def create(self, **kwargs):
        rec = self.rec
        if rec.thinking == 'disabled':
            extra = dict(kwargs.get('extra_body') or {})
            extra['thinking'] = {'type': 'disabled'}
            kwargs['extra_body'] = extra
        started = time.time()
        resp = rec.real.chat.completions.create(**kwargs)
        elapsed = time.time() - started

        usage = getattr(resp, 'usage', None)
        prompt_tok = getattr(usage, 'prompt_tokens', 0) or 0
        comp_tok = getattr(usage, 'completion_tokens', 0) or 0
        reason_tok = 0
        details = getattr(usage, 'completion_tokens_details', None)
        if details is not None:
            reason_tok = getattr(details, 'reasoning_tokens', 0) or 0
        rec.calls.append({
            'model': kwargs.get('model'),
            'thinking': rec.thinking,
            'elapsed': round(elapsed, 2),
            'prompt_tokens': prompt_tok,
            'completion_tokens': comp_tok,
            'reasoning_tokens': reason_tok,
            'finish_reason': resp.choices[0].finish_reason,
        })
        print(f'    · call {len(rec.calls)}: {elapsed:5.2f}s  out={comp_tok:>4}tok '
              f'(推理 {reason_tok:>4})  finish={resp.choices[0].finish_reason}')
        return resp


class Recorder:
    """替换 ai_handler.client 的代理：记录每次真实调用，并按需注入 thinking 开关。"""

    def __init__(self, thinking):
        self.thinking = thinking
        self.calls = []
        self.real = REAL_CLIENT
        self.chat = SimpleNamespace(completions=_Completions(self))


def char_range(topic, length):
    """与 ai_handler.get_korean_typing_content 内的字数标准保持一致。"""
    if topic == 'topik':
        return (5, 45) if length == 'short' else (46, 200)
    return (5, 25) if length == 'short' else (25, 50)


def judge_generation(topic, length, result, calls):
    """判定一次生成结果的合规性。"""
    sentence = result['sentences'][0]
    content = sentence.get('content') or ''
    translation = sentence.get('translation') or ''
    lo, hi = char_range(topic, length)
    return {
        'chars': len(content),
        'in_range': lo <= len(content) <= hi,
        'has_english': bool(re.search(r'[a-zA-Z]', translation)),
        'untypeable': has_untypeable(content),
        'hit_banned': [w for w in TOPIK_BANNED if w in content] if topic == 'topik' else [],
        'fallback': translation == FALLBACK_MARK,
    }


def run_generation(thinking, repeats, topics, difficulties, lengths):
    rows = []
    for topic in topics:
        for difficulty in difficulties:
            for length in lengths:
                for i in range(repeats):
                    print(f'  [{thinking}] {topic}/{difficulty}/{length} #{i + 1}')
                    ai_handler.client = Recorder(thinking)
                    started = time.time()
                    try:
                        result = ai_handler.get_korean_typing_content(difficulty, topic, length)
                    except Exception as e:
                        print(f'    x 调用异常: {type(e).__name__}: {e}')
                        rows.append({'kind': 'gen', 'thinking': thinking, 'topic': topic,
                                     'difficulty': difficulty, 'length': length,
                                     'error': f'{type(e).__name__}: {e}', 'calls': []})
                        continue
                    wall = time.time() - started
                    calls = ai_handler.client.calls
                    verdict = judge_generation(topic, length, result, calls)
                    verdict.update({
                        'kind': 'gen', 'thinking': thinking, 'topic': topic,
                        'difficulty': difficulty, 'length': length,
                        'wall': round(wall, 2),
                        'content': result['sentences'][0].get('content'),
                        'translation': result['sentences'][0].get('translation'),
                        'calls': calls,
                    })
                    rows.append(verdict)
                    flag = 'OK ' if verdict['in_range'] and not verdict['has_english'] and not verdict['fallback'] else 'BAD'
                    print(f'    {flag} {verdict["chars"]}字 调用{len(calls)}次 总{wall:.1f}s')
    return rows


# 纠错用例：(原文, 用户输入, 是否应当判为正确)
ANALYZE_CASES = [
    ('저는 학생이에요.', '저는 학생이에요.', True),
    ('저는 학생이에요.', '저가 학생이에요.', False),          # 助词 은/는 vs 이/가
    ('밥을 먹었어요.', '밥을 먹었어', False),                # 敬语语尾缺失
    ('한국어를 공부해요.', '한국어를 공부해요。', True),      # 仅全角句号，属排版差异，不应报错
    ('꽃이 피었습니다.', '꼬치 피었습니다.', False),          # 拼写错误
]


def run_analyze(thinking, repeats):
    rows = []
    for target, user_input, expected in ANALYZE_CASES:
        for i in range(repeats):
            print(f'  [analyze/{thinking}] {target} vs {user_input} #{i + 1}')
            ai_handler.client = Recorder(thinking)
            started = time.time()
            try:
                result = ai_handler.analyze_typing_error(target, user_input)
            except Exception as e:
                rows.append({'kind': 'analyze', 'thinking': thinking, 'target': target,
                             'user_input': user_input, 'expected': expected,
                             'error': f'{type(e).__name__}: {e}', 'calls': []})
                continue
            wall = time.time() - started
            rows.append({
                'kind': 'analyze', 'thinking': thinking, 'target': target,
                'user_input': user_input, 'expected': expected,
                'got_correct': bool(result.get('is_correct')),
                'hit': bool(result.get('is_correct')) == expected,
                'error_type': result.get('error_type'),
                'explanation': (result.get('explanation') or '')[:120],
                'wall': round(wall, 2), 'calls': ai_handler.client.calls,
            })
            print(f'    {"HIT " if rows[-1]["hit"] else "MISS"} is_correct={result.get("is_correct")} '
                  f'type={result.get("error_type")} {wall:.1f}s')
    return rows


def summarize(rows):
    def arm(label, subset):
        calls = [c for r in subset for c in (r.get('calls') or [])]
        out = sum(c['completion_tokens'] for c in calls)
        reason = sum(c['reasoning_tokens'] for c in calls)
        prom = sum(c['prompt_tokens'] for c in calls)
        lat = sorted(c['elapsed'] for c in calls)
        p90 = lat[int(len(lat) * 0.9) - 1] if lat else 0
        return {
            'arm': label,
            'requests': len(subset),
            'api_calls': len(calls),
            'avg_calls': round(len(calls) / len(subset), 2) if subset else 0,
            'prompt_tok': prom, 'out_tok': out, 'reason_tok': reason,
            'avg_lat': round(sum(lat) / len(lat), 2) if lat else 0,
            'p90_lat': p90,
        }

    gen = [r for r in rows if r['kind'] == 'gen']
    ana = [r for r in rows if r['kind'] == 'analyze']
    stats = []
    for thinking in ('enabled', 'disabled'):
        sub = [r for r in gen if r['thinking'] == thinking]
        s = arm(thinking, sub)
        ok = [r for r in sub if r.get('in_range') and not r.get('has_english')
              and not r.get('fallback') and not r.get('error')]
        s.update({
            'pass_rate': f'{len(ok)}/{len(sub)}',
            'fallback_rate': f'{len([r for r in sub if r.get("fallback")])}/{len(sub)}',
            'english_rate': f'{len([r for r in sub if r.get("has_english")])}/{len(sub)}',
            'untypeable': len([r for r in sub if r.get('untypeable')]),
            'banned': len([r for r in sub if r.get('hit_banned')]),
        })
        stats.append(s)

    ana_stats = []
    for thinking in ('enabled', 'disabled'):
        sub = [r for r in ana if r['thinking'] == thinking]
        s = arm(thinking, sub)
        s['accuracy'] = f'{len([r for r in sub if r.get("hit")])}/{len(sub)}'
        ana_stats.append(s)
    return stats, ana_stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--topics', default='daily,coffee,topik')
    parser.add_argument('--difficulties', default='medium')
    parser.add_argument('--lengths', default='short,long')
    parser.add_argument('--skip-analyze', action='store_true')
    args = parser.parse_args()

    topics = [t.strip() for t in args.topics.split(',') if t.strip()]
    difficulties = [d.strip() for d in args.difficulties.split(',') if d.strip()]
    lengths = [l.strip() for l in args.lengths.split(',') if l.strip()]

    print('=' * 68)
    print(f'素材生成 A/B：topics={topics} diff={difficulties} len={lengths} repeats={args.repeats}')
    print('=' * 68)
    rows = []
    for thinking in ('enabled', 'disabled'):
        rows += run_generation(thinking, args.repeats, topics, difficulties, lengths)

    if not args.skip_analyze:
        print('=' * 68)
        print(f'纠错判定 A/B：{len(ANALYZE_CASES)} 个用例 × {args.repeats} 轮')
        print('=' * 68)
        for thinking in ('enabled', 'disabled'):
            rows += run_analyze(thinking, args.repeats)

    gen_stats, ana_stats = summarize(rows)

    print('\n' + '=' * 68)
    print('素材生成')
    print('=' * 68)
    for s in gen_stats:
        print(f'{s["arm"]:>9} | 合格 {s["pass_rate"]:>6} | 兜底 {s["fallback_rate"]:>6} | '
              f'含英文 {s["english_rate"]:>6} | 平均API调用 {s["avg_calls"]} | '
              f'out {s["out_tok"]}tok(推理 {s["reason_tok"]}) | 平均 {s["avg_lat"]}s / p90 {s["p90_lat"]}s')

    if not args.skip_analyze and ana_stats:
        print('\n' + '=' * 68)
        print('纠错判定')
        print('=' * 68)
        for s in ana_stats:
            print(f'{s["arm"]:>9} | 判定正确 {s["accuracy"]:>6} | '
                  f'out {s["out_tok"]}tok(推理 {s["reason_tok"]}) | 平均 {s["avg_lat"]}s')

    with open(RESULT_PATH, 'w', encoding='utf-8') as f:
        json.dump({'args': vars(args), 'gen_stats': gen_stats, 'analyze_stats': ana_stats,
                   'rows': rows}, f, ensure_ascii=False, indent=2)
    print(f'\n明细已写入 {RESULT_PATH}')


if __name__ == '__main__':
    main()
