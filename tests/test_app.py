import os
import json
import sqlite3
import pytest

TEST_DB = 'test_data.db'

from app import app


@pytest.fixture(autouse=True)
def manage_db(monkeypatch):
    """每个测试用临时数据库，测试后清理"""
    conn = sqlite3.connect(TEST_DB)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            wpm INTEGER,
            accuracy INTEGER,
            time_spent TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    conn.close()

    orig_connect = sqlite3.connect

    def _connect(db_name, *args, **kwargs):
        if db_name == 'instance/data.db':
            db_name = TEST_DB
        return orig_connect(db_name, *args, **kwargs)

    monkeypatch.setattr(sqlite3, 'connect', _connect)
    yield
    if os.path.exists(TEST_DB):
        os.remove(TEST_DB)


@pytest.fixture
def client():
    app.config['TESTING'] = True
    return app.test_client()


class TestBasicRoutes:
    def test_index(self, client):
        r = client.get('/')
        assert r.status_code == 200
        assert b'<!DOCTYPE html>' in r.data

    def test_static_file(self, client):
        r = client.get('/static/css/style.css')
        assert r.status_code == 200
        assert b'font-family' in r.data


class TestSaveAPI:
    def test_save_record(self, client):
        r = client.post('/api/save', json={
            'wpm': 200, 'accuracy': 95, 'time_spent': '01:30'
        })
        assert r.status_code == 200
        data = r.get_json()
        assert data['status'] == 'success'

        r2 = client.get('/api/history')
        records = r2.get_json()
        assert len(records) == 1
        assert records[0]['wpm'] == 200

    def test_save_missing_data(self, client):
        r = client.post('/api/save', json={})
        assert r.status_code == 200
        data = r.get_json()
        assert data['status'] == 'success'


class TestHistoryAPI:
    def test_history_empty(self, client):
        r = client.get('/api/history')
        assert r.status_code == 200
        assert r.get_json() == []

    def test_history_with_data(self, client):
        client.post('/api/save', json={'wpm': 100, 'accuracy': 80, 'time_spent': '00:30'})
        client.post('/api/save', json={'wpm': 150, 'accuracy': 90, 'time_spent': '00:45'})
        r = client.get('/api/history')
        records = r.get_json()
        assert len(records) == 2
        wpms = {r['wpm'] for r in records}
        assert wpms == {100, 150}


class TestGenerateAPI:
    def test_generate_lyrics(self, client):
        r = client.post('/api/generate', json={
            'topic': 'lyrics', 'difficulty': 'easy', 'length': 'short'
        })
        assert r.status_code == 200
        data = r.get_json()
        assert 'sentences' in data
        assert len(data['sentences']) > 0
        assert 'content' in data['sentences'][0]

    def test_generate_drama(self, client):
        r = client.post('/api/generate', json={
            'topic': 'drama', 'difficulty': 'medium', 'length': 'short'
        })
        assert r.status_code == 200
        data = r.get_json()
        assert 'sentences' in data

    def test_generate_ai_topic(self, client, monkeypatch):
        from src import ai_handler
        mock_result = {
            'sentences': [{'content': '안녕하세요', 'translation': '你好', 'intensity': 3.0}]
        }
        monkeypatch.setattr(ai_handler, 'get_korean_typing_content',
                            lambda d, t, l: mock_result)
        r = client.post('/api/generate', json={
            'topic': 'daily', 'difficulty': 'easy', 'length': 'short'
        })
        assert r.status_code == 200
        data = r.get_json()
        assert data['sentences'][0]['content'] == '안녕하세요'


class TestAnalyzeAPI:
    def test_analyze(self, client, monkeypatch):
        from src import ai_handler
        mock_result = {
            'is_correct': True, 'error_type': 'none',
            'suggestion': '', 'explanation': '完全正确'
        }
        monkeypatch.setattr(ai_handler, 'analyze_typing_error',
                            lambda t, u: mock_result)
        r = client.post('/api/analyze', json={
            'target': '안녕', 'user_input': '안녕'
        })
        assert r.status_code == 200
        data = r.get_json()
        assert data['is_correct'] is True
        assert 'explanation' in data


class TestMaterialPurity:
    """素材 content 不能含键盘打不出的字符（映射表见 src/text_normalize.py）。
    任何环节回归（新导入/新抓取/AI 生成）都会在这里被拦住。"""

    def test_no_untypeable_chars(self):
        from src import ai_handler
        from src.text_normalize import has_untypeable
        libs = {
            'lyrics': ai_handler.REAL_LYRICS,
            'drama': ai_handler.REAL_DRAMA,
            'topik': ai_handler.REAL_TOPIK,
            'news': ai_handler.REAL_NEWS,
        }
        for name, items in libs.items():
            if not items:
                continue  # 服务器上 news.json 可能尚未生成，按空库跳过
            bad = [it.get('content') for it in items if has_untypeable(it.get('content') or '')]
            assert not bad, f'{name} 含打不出的字符: {bad[:3]}'

    def test_js_map_in_sync(self):
        """前端 TYPING_MAP 与后端 MAP 是两份手工维护的映射，必须一致"""
        import re
        from src.text_normalize import MAP
        path = os.path.join(os.path.dirname(__file__), '..', 'templates', 'ah-ah.html')
        with open(path, encoding='utf-8') as f:
            html = f.read()
        start = html.index('const m = {')
        block = html[start:html.index('};', start)]
        js_keys = set(re.findall(r"'((?:[^'\\]|\\.)+)':", block))
        for c in range(0xFF01, 0xFF5F):  # 前端用循环补的全角区
            js_keys.add(chr(c))
        assert js_keys == set(MAP), (
            f'仅前端有: {sorted(js_keys - set(MAP))}；仅后端有: {sorted(set(MAP) - js_keys)}')


class TestTtsAPI:
    """服务端 TTS 接口（不打真实微软接口：monkeypatch 合成与缓存目录）"""

    @pytest.fixture(autouse=True)
    def tts_env(self, tmp_path, monkeypatch):
        from src import tts
        monkeypatch.setattr(tts, 'CACHE_DIR', str(tmp_path / 'tts_cache'))
        self.calls = []

        def fake_synth(text, path):
            self.calls.append(text)
            with open(path, 'wb') as f:
                f.write(b'ID3' + b'\x00' * 500)

        monkeypatch.setattr(tts, '_synthesize_to_file', fake_synth)

    def test_get_returns_mp3_and_caches(self, client):
        from src import tts
        if not tts.is_available():
            pytest.skip('本机未安装 edge-tts')
        r = client.get('/api/tts', query_string={'text': '안녕하세요'})
        assert r.status_code == 200
        assert r.mimetype == 'audio/mpeg'
        assert r.data.startswith(b'ID3')
        assert r.headers['Cache-Control'].startswith('public')
        # 第二次必须命中磁盘缓存，不再合成（防重复合成的回归）
        r2 = client.get('/api/tts', query_string={'text': '안녕하세요'})
        assert r2.status_code == 200
        assert r2.data == r.data
        assert len(self.calls) == 1

    def test_post_and_validation(self, client):
        from src import tts
        if not tts.is_available():
            pytest.skip('本机未安装 edge-tts')
        assert client.post('/api/tts', json={'text': '안녕'}).status_code == 200
        assert client.get('/api/tts?text=').status_code == 400
        assert client.post('/api/tts', json={}).status_code == 400
        too_long = '가' * (tts.MAX_TEXT_LEN + 1)
        assert client.post('/api/tts', json={'text': too_long}).status_code == 400

    def test_503_when_dependency_missing(self, client, monkeypatch):
        from src import tts
        monkeypatch.setattr(tts, 'edge_tts', None)
        r = client.get('/api/tts', query_string={'text': '안녕'})
        assert r.status_code == 503

    def test_502_on_synthesis_error(self, client, monkeypatch):
        from src import tts
        if not tts.is_available():
            pytest.skip('本机未安装 edge-tts')

        def boom(text, path):
            raise RuntimeError('boom')

        monkeypatch.setattr(tts, '_synthesize_to_file', boom)
        r = client.get('/api/tts', query_string={'text': '다른문장입니다'})
        assert r.status_code == 502


class TestSpeakFrontendContract:
    """朗读前端的契约护栏（无 node 环境，靠文本断言防回归）"""

    def _html(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'templates', 'ah-ah.html')
        with open(path, encoding='utf-8') as f:
            return f.read()

    def test_map_marker_unique_and_ordered(self):
        html = self._html()
        # test_js_map_in_sync 按第一个 'const m = {' 定位，TYPING_MAP 必须仍是第一个
        assert html.count('const m = {') == 1
        assert html.index('const TYPING_MAP =') < html.index('const m = {')

    def test_speak_wiring(self):
        html = self._html()
        assert 'onclick="speakCurrentText()"' in html
        assert '/api/tts' in html
        # 手势同步段解锁 + 微信"属性在但功能不在"的加固判断，防重构掉这两个关键点
        assert 'primeAudio()' in html
        assert "typeof window.speechSynthesis.speak === 'function'" in html


class TestAIGeneratedContentCleaned:
    def test_dirty_ai_output_is_cleaned(self, monkeypatch):
        """AI 返回带 · … 汉字缩写的内容时，服务端清洗后再校验/返回"""
        import types
        from src import ai_handler
        dirty = '오늘은 靑·與 … 좋아요'
        clean = '오늘은 청, 여 ... 좋아요'

        class _Msg:
            content = json.dumps({'sentences': [{
                'content': dirty, 'translation': '今天青与…很好', 'intensity': 3.0}]})

        class _Resp:
            choices = [types.SimpleNamespace(message=_Msg())]

        class _Completions:
            def create(self, **kwargs):
                return _Resp()

        stub = types.SimpleNamespace(chat=types.SimpleNamespace(completions=_Completions()))
        monkeypatch.setattr(ai_handler, 'client', stub)
        result = ai_handler.get_korean_typing_content('easy', 'daily', 'short')
        assert result['sentences'][0]['content'] == clean


class TestAIModelConfig:
    """模型名与思考模式的护栏

    改动前三个函数各自硬编码 'deepseek-v4-flash' / 'deepseek-chat'：
    前者已退役、后者已停用，官方收回后三个功能会同时静默降级。
    """

    def _stub(self, monkeypatch, payload, captured):
        import types
        from src import ai_handler

        class _Completions:
            def create(self, **kwargs):
                captured.append(kwargs)
                choice = types.SimpleNamespace(
                    message=types.SimpleNamespace(content=payload),
                    finish_reason='stop')
                return types.SimpleNamespace(choices=[choice])

        stub = types.SimpleNamespace(chat=types.SimpleNamespace(completions=_Completions()))
        monkeypatch.setattr(ai_handler, 'client', stub)
        return ai_handler

    def test_generate_uses_configured_model_without_thinking(self, monkeypatch):
        captured = []
        payload = json.dumps({'sentences': [{
            'content': '오늘 뭐 먹었어요', 'translation': '今天吃了什么', 'intensity': 3.0}]})
        h = self._stub(monkeypatch, payload, captured)
        h.get_korean_typing_content('easy', 'daily', 'short')
        assert captured[0]['model'] == h.MODEL
        assert captured[0]['extra_body'] == {'thinking': {'type': 'disabled'}}

    def test_chat_keeps_thinking(self, monkeypatch):
        captured = []
        h = self._stub(monkeypatch, '안녕하세요', captured)
        assert h.chat_with_barista('hi')['reply'] == '안녕하세요'
        assert captured[-1]['model'] == h.MODEL
        assert captured[-1]['extra_body'] == {'thinking': {'type': 'enabled'}}

    def test_analyze_punct_only_short_circuits(self, monkeypatch):
        captured = []
        h = self._stub(monkeypatch, json.dumps(
            {'is_correct': False, 'error_type': '标点错误', 'explanation': 'x'}), captured)
        # 纯半角/全角差异：确定性判定，不调 API
        r = h.analyze_typing_error('한국어를 공부해요.', '한국어를 공부해요。')
        assert r['is_correct'] is True
        assert captured == []
        # 分写错误必须照旧送模型判错（去掉标点时不能连空格一起抹平）
        r2 = h.analyze_typing_error('오늘 뭐 먹었어요', '오늘뭐먹었어요')
        assert captured[0]['extra_body'] == {'thinking': {'type': 'disabled'}}
        assert r2['is_correct'] is False

    def test_missing_key_degrades_without_crash(self, monkeypatch):
        from src import ai_handler
        monkeypatch.setattr(ai_handler, 'client', None)
        # 没有 Key 也不能抛异常，三级降级各自有输出
        assert ai_handler.get_korean_typing_content('medium', 'daily', 'short')['sentences'][0]['content']
        assert ai_handler.analyze_typing_error('저는 학생이에요.', '저가 학생이에요.')['is_correct'] is False
        assert ai_handler.chat_with_barista('hi')['error']

