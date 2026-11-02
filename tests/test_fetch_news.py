# -*- coding: utf-8 -*-
"""新闻抓取脚本的鲁棒性回归：分类失败不能整轮作废。

线上症状：30 条一批里模型少返一个标签就 raise，然后直接放弃整轮、不写库，
news.json 连续几天停在旧日期，而日志看起来「抓取都成功」。
现在改成 整批重试 -> 5 条一组 -> 单独剔除。
"""
import json
import types

from scripts import fetch_news
from src import ai_handler


def _it(i):
    return {'content': f'테스트 제목 {i}', 'translation': '',
            'difficulty': '', 'length': 'short', 'source': '韩联社·politics',
            'link': f'https://example.com/{i}', 'date': '2026-11-02'}


def _tags(n, tag='easy'):
    return json.dumps({'difficulties': [tag] * n})


def _stub(monkeypatch, payloads):
    """按顺序吐出预设 payload 的假客户端；payload 为 None 表示这次调用直接抛异常。"""
    seq = {'i': 0}

    class _Completions:
        def create(self, **kwargs):
            payload = payloads[seq['i']]
            seq['i'] += 1
            if payload is None:
                raise RuntimeError('api boom')
            msg = types.SimpleNamespace(content=payload)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

    monkeypatch.setattr(ai_handler, 'client', types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=_Completions())))
    # 重试会 sleep，测试里别真等
    monkeypatch.setattr(fetch_news.time, 'sleep', lambda *_: None)
    return seq


def test_short_count_is_retried(monkeypatch):
    """模型少返一个标签：重试一次就能成功，不该整轮作废"""
    items = [_it(i) for i in range(6)]
    _stub(monkeypatch, [_tags(5), _tags(6)])
    ok, unresolved = fetch_news.classify_missing(items)
    assert ok is True
    assert unresolved == []
    assert all(it['difficulty'] == 'easy' and it['difficulty_source'] == 'ai'
               for it in items)


def test_dirty_labels_are_normalized(monkeypatch):
    """模型返回 ' Easy ' / 'MEDIUM' 这种脏标签，归一化后应放行"""
    items = [_it(i) for i in range(3)]
    payload = json.dumps({'difficulties': [' Easy ', 'MEDIUM', 'hard']})
    _stub(monkeypatch, [payload])
    ok, unresolved = fetch_news.classify_missing(items)
    assert ok is True and unresolved == []
    assert [it['difficulty'] for it in items] == ['easy', 'medium', 'hard']


def test_batch_failure_downgrades_to_small_chunks(monkeypatch):
    """整批连续失败 -> 拆成 5 条一组重试，好数据不被脏数据连坐"""
    items = [_it(i) for i in range(7)]
    # 整批 3 次失败(数量不符) -> 前 5 条成功 -> 后 2 条成功
    _stub(monkeypatch, [_tags(1), _tags(1), _tags(1), _tags(5), _tags(2)])
    ok, unresolved = fetch_news.classify_missing(items)
    assert ok is True
    assert unresolved == []
    assert all(it['difficulty_source'] == 'ai' for it in items)


def test_persistent_failure_only_drops_those_items(monkeypatch):
    """始终分不出来的条目交给调用方剔除，ok 仍为 True（别的批次照常入库）"""
    items = [_it(i) for i in range(6)]
    _stub(monkeypatch, [None] * 40)
    ok, unresolved = fetch_news.classify_missing(items)
    assert ok is True, '个别批次失败不该被当成 AI 整体不可用'
    assert len(unresolved) == 6
    assert all(it.get('difficulty_source') != 'ai' for it in items)


def test_no_api_key_reports_unavailable(monkeypatch):
    """没有 key 时整轮不可用，调用方应保留旧库而不是写一份缺料的新库"""
    monkeypatch.setattr(ai_handler, 'client', None)
    ok, unresolved = fetch_news.classify_missing([_it(0)])
    assert ok is False
    assert unresolved == []


# ---- 短标题 / 长段两种素材形态 ------------------------------------------------

def _n(text):
    return fetch_news.count_content_chars(text)


def test_length_kind_boundaries():
    """short = 标题 5-50，long = 段落 80-120，中间 51-79 两种都不是"""
    assert fetch_news.length_kind('가' * 30) == 'short'
    assert fetch_news.length_kind('가' * 50) == 'short'
    assert fetch_news.length_kind('가' * 51) is None
    assert fetch_news.length_kind('가' * 79) is None
    assert fetch_news.length_kind('가' * 80) == 'long'
    assert fetch_news.length_kind('가' * 120) == 'long'
    assert fetch_news.length_kind('가' * 121) is None
    assert fetch_news.length_kind('') is None


def test_build_paragraph_uses_single_paragraph_in_range():
    """单段本身就落在 80-120：直接用，不做任何截断"""
    p = '가' * 100 + '.'
    assert _n(p) == 100
    assert fetch_news.build_paragraph([p]) == p


def test_build_paragraph_accumulates_adjacent_paragraphs():
    p1, p2 = '가' * 45 + '.', '나' * 45 + '.'
    out = fetch_news.build_paragraph([p1, p2])
    assert out == p1 + ' ' + p2
    assert 80 <= _n(out) <= 120


def test_build_paragraph_cuts_overflow_at_sentence_end():
    """两句都超 60 字、相加必破 120 时，应从下一段截到句末补齐"""
    p1 = '가' * 70 + '.'
    p2 = '나' * 30 + '. ' + '다' * 40 + '.'
    out = fetch_news.build_paragraph([p1, p2])
    assert out is not None
    assert 80 <= _n(out) <= 120
    assert out.startswith(p1), '应保留前面完整的段'
    assert out.endswith('.'), '截断要落在句末，不能停在半句'


def test_build_paragraph_rejects_short_material():
    """凑不到 80 字宁可丢弃，也不返回一段半截素材"""
    assert fetch_news.build_paragraph(['가' * 30 + '.']) is None
    assert fetch_news.build_paragraph([]) is None


class _FakeResp:
    def __init__(self, text):
        self._text = text

    def read(self):
        return self._text.encode('utf-8')

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_fetch_paragraph_strips_caption_byline_and_copyright(monkeypatch):
    """图注/署名/版权行不能混进段落素材"""
    body = ''.join([
        '<figure><figcaption><p class="txt-desc">사진 설명입니다. 2026.11.2 a@yna.co.kr</p>',
        '</figcaption></figure>',
        '<p>(서울=연합뉴스) 홍길동 기자 = ' + '가' * 88 + '.</p>',
        '<p>제보는 카카오톡 okjebo &lt;저작권자(c) 연합뉴스, 무단 전재-재배포&gt;</p>',
    ])
    page = f'<html><body><article id="articleWrap">{body}</article></body></html>'
    monkeypatch.setattr(fetch_news.urllib.request, 'urlopen',
                        lambda *a, **k: _FakeResp(page))

    out = fetch_news.fetch_paragraph('https://example.com/1')
    assert out is not None
    assert '사진 설명' not in out and '@yna' not in out, '图注/邮箱应被剔除'
    assert '연합뉴스' not in out, '发稿地署名应被剔除'
    assert '기자 =' not in out, '记者署名应被剔除'
    assert '저작권' not in out
    assert 80 <= _n(out) <= 120
