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
                            lambda d, t, l, exclude=None: mock_result)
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


class TestNewsShortExhaustion:
    """新闻题材的「已练清单」：本地短句练完之前不重样，练完之后由 AI 补一句

    背景：新闻库每个（难度+长度）格子只有个位数到几十条，random.choice 会连着刷出同一句；
    而新增的过滤规则上线后 medium+short 只剩 5 条，重复感更明显。
    """

    def _local_short(self):
        from src import ai_handler
        return {it['content'] for it in ai_handler.REAL_NEWS
                if it.get('difficulty') == 'medium' and it.get('length') == 'short'}

    def _ai_stub(self, monkeypatch, content, translation):
        import types
        from src import ai_handler
        payload = json.dumps({'sentences': [
            {'content': content, 'translation': translation, 'intensity': 3.0}]})

        class _Completions:
            def create(self, **kwargs):
                choice = types.SimpleNamespace(
                    message=types.SimpleNamespace(content=payload),
                    finish_reason='stop')
                return types.SimpleNamespace(choices=[choice])

        monkeypatch.setattr(ai_handler, 'client',
                            types.SimpleNamespace(chat=types.SimpleNamespace(completions=_Completions())))
        return ai_handler

    def test_local_served_once_each_then_ai(self, client, monkeypatch):
        local = self._local_short()
        assert local, '本地新闻短句库为空，无法验证'
        ai_sentence = '오늘 서울은 맑고 기온이 스무 도까지 오릅니다.'
        self._ai_stub(monkeypatch, ai_sentence, '首尔今天晴朗，气温升至二十度。')

        got = []
        for _ in range(len(local)):
            r = client.post('/api/generate', json={
                'topic': 'news', 'difficulty': 'medium', 'length': 'short'})
            assert r.status_code == 200
            got.append(r.get_json()['sentences'][0]['content'])
        assert len(set(got)) == len(local), f'本地短句被重复发出: {got}'
        assert set(got) == local, '应有且只有本地条目'

        # 第 N+1 次：本地已无未练条目 -> 落到 AI 生成
        r = client.post('/api/generate', json={
            'topic': 'news', 'difficulty': 'medium', 'length': 'short'})
        assert r.get_json()['sentences'][0]['content'] == ai_sentence

    def test_session_stores_fingerprints_not_text(self, client):
        """session 存的是 16 位指纹：原样存 20 条韩语标题会把 4KB cookie 顶爆"""
        r = client.post('/api/generate', json={
            'topic': 'news', 'difficulty': 'medium', 'length': 'short'})
        content = r.get_json()['sentences'][0]['content']
        with client.session_transaction() as sess:
            seen = sess.get('news_seen') or []
        assert len(seen) == 1
        assert len(seen[0]) == 16 and all(c in '0123456789abcdef' for c in seen[0])
        assert content not in seen

    def test_other_topics_do_not_record(self, client):
        client.post('/api/generate', json={
            'topic': 'lyrics', 'difficulty': 'easy', 'length': 'short'})
        with client.session_transaction() as sess:
            assert not sess.get('news_seen')


class TestNewsSeenPersistence:
    """已练清单的持久化：登录用户写库，关浏览器 / 换设备 / 退出重登都不清零

    匿名访客没有身份可用，只能退化成 session 里的短期清单（关浏览器即失效）；
    登录那一刻会把匿名期间的清单并入账号。
    """

    LOCAL_SHORT = [
        {'content': '내일 서울에 비가 내리겠습니다.', 'translation': '明天首尔将下雨。',
         'difficulty': 'medium', 'length': 'short'},
        {'content': '지하철 2호선 운행이 조정됩니다.', 'translation': '地铁2号线运行调整。',
         'difficulty': 'medium', 'length': 'short'},
        {'content': '국립중앙박물관에서 특별전이 열립니다.', 'translation': '国立中央博物馆举办特展。',
         'difficulty': 'medium', 'length': 'short'},
    ]
    AI_SENTENCE = '오늘 서울은 맑고 기온이 스무 도까지 오릅니다.'

    @pytest.fixture
    def env(self, tmp_path, monkeypatch):
        import types
        import app as app_module
        from src import ai_handler

        # 独立数据库：避免 register/_store_seen 写进真实的 instance/data.db
        monkeypatch.setattr(app_module, 'DB_PATH', str(tmp_path / 'iso.db'))
        app_module.init_db()
        monkeypatch.setattr(ai_handler, 'REAL_NEWS', self.LOCAL_SHORT)

        payload = json.dumps({'sentences': [
            {'content': self.AI_SENTENCE, 'translation': '首尔今天晴朗，气温升至二十度。', 'intensity': 3.0}]})

        class _Completions:
            def create(self, **kwargs):
                choice = types.SimpleNamespace(
                    message=types.SimpleNamespace(content=payload), finish_reason='stop')
                return types.SimpleNamespace(choices=[choice])

        monkeypatch.setattr(ai_handler, 'client', types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=_Completions())))
        return app_module

    def _gen(self, client):
        r = client.post('/api/generate', json={
            'topic': 'news', 'difficulty': 'medium', 'length': 'short'})
        assert r.status_code == 200
        return r.get_json()['sentences'][0]['content']

    def _rows(self, env):
        conn = sqlite3.connect(env.DB_PATH)
        try:
            return conn.execute(
                "SELECT u.username, n.content_key FROM news_seen n "
                "JOIN users u ON u.id = n.user_id ORDER BY n.id").fetchall()
        finally:
            conn.close()

    def test_survives_new_device_and_logout(self, env):
        c1 = env.app.test_client()
        assert c1.post('/api/register',
                       json={'username': 'u1', 'password': 'p1'}).status_code == 200
        got = [self._gen(c1) for _ in range(3)]
        assert set(got) == {it['content'] for it in self.LOCAL_SHORT}
        assert self._gen(c1) == self.AI_SENTENCE          # 本地练完 -> AI 补一句

        assert c1.post('/api/logout').status_code == 200

        # 全新 client = 另一台设备（或清过 cookie 的浏览器），重新登录
        c2 = env.app.test_client()
        assert c2.post('/api/login',
                       json={'username': 'u1', 'password': 'p1'}).status_code == 200
        assert self._gen(c2) == self.AI_SENTENCE, '已练清单没跨会话保留，又发了一次本地条目'

    def test_logged_in_list_lives_in_db_not_cookie(self, env):
        """登录用户不往 session 里塞指纹：cookie 不会因练得多而膨胀"""
        c = env.app.test_client()
        c.post('/api/register', json={'username': 'u2', 'password': 'p1'})
        self._gen(c)
        with c.session_transaction() as sess:
            assert not sess.get('news_seen')
        assert len(self._rows(env)) == 1

    def test_anonymous_list_merged_on_login(self, env):
        c = env.app.test_client()
        first = self._gen(c)                              # 匿名练一条
        with c.session_transaction() as sess:
            assert len(sess.get('news_seen') or []) == 1

        c.post('/api/register', json={'username': 'u3', 'password': 'p1'})
        with c.session_transaction() as sess:
            assert not sess.get('news_seen'), '并库后应清掉 session 里的临时清单'

        rest = [self._gen(c) for _ in range(2)]
        assert set(rest) == {it['content'] for it in self.LOCAL_SHORT} - {first}

    def test_prunes_beyond_cap(self, env, monkeypatch):
        monkeypatch.setattr(env, 'NEWS_SEEN_DB_MAX', 2)
        c = env.app.test_client()
        c.post('/api/register', json={'username': 'u4', 'password': 'p1'})
        conn = sqlite3.connect(env.DB_PATH)
        user_id = conn.execute(
            "SELECT id FROM users WHERE username = 'u4'").fetchone()[0]
        conn.close()

        for key in ('a', 'b', 'c'):
            env._store_seen(user_id, key)
        assert env._seen_keys(user_id) == ['c', 'b']     # 新增的在前，旧的被裁掉


class TestNewsFallback:
    def test_news_fallback_is_news_flavored(self, monkeypatch):
        """AI 不可用且本地已练完时，不能掉进「今天也喝杯咖啡」的咖啡文案"""
        from src import ai_handler
        monkeypatch.setattr(ai_handler, 'client', None)
        exclude = {ai_handler.content_key(it['content']) for it in ai_handler.REAL_NEWS}
        result = ai_handler.get_korean_typing_content(
            'medium', 'news', 'short', exclude=exclude)
        content = result['sentences'][0]['content']
        assert content
        assert '커피' not in content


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

