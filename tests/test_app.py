import os
import json
import re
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


@pytest.fixture
def auth_client(tmp_path, monkeypatch):
    """已登录的 client。

    /api/save、/api/history 这些接口挂了 @login_required，匿名 client 只会拿到 401；
    而注册要写 users / news_seen 表，所以必须把 DB_PATH 指到独立数据库，
    否则会污染真实的 instance/data.db。
    """
    import app as app_module
    monkeypatch.setattr(app_module, 'DB_PATH', str(tmp_path / 'auth.db'))
    app_module.init_db()
    app_module.app.config['TESTING'] = True
    c = app_module.app.test_client()
    r = c.post('/api/register', json={'username': 'tester', 'password': 'pw123456'})
    assert r.status_code == 200, r.get_json()
    return c


class TestBasicRoutes:
    def test_index(self, client):
        r = client.get('/')
        assert r.status_code == 200
        assert b'<!DOCTYPE html>' in r.data
        # 样式表必须带版本号，否则手机浏览器会继续用旧 CSS 缓存
        assert re.search(rb'/static/css/style\.css\?v=\d+', r.data)

    def test_static_file(self, client):
        r = client.get('/static/css/style.css')
        assert r.status_code == 200
        assert b'font-family' in r.data


class TestSaveAPI:
    def test_save_record(self, auth_client):
        r = auth_client.post('/api/save', json={
            'wpm': 200, 'accuracy': 95, 'time_spent': '01:30'
        })
        assert r.status_code == 200
        data = r.get_json()
        assert data['status'] == 'success'

        r2 = auth_client.get('/api/history')
        records = r2.get_json()
        assert len(records) == 1
        assert records[0]['wpm'] == 200

    def test_save_missing_data(self, auth_client):
        r = auth_client.post('/api/save', json={})
        assert r.status_code == 200
        data = r.get_json()
        assert data['status'] == 'success'

    def test_save_requires_login(self, client):
        """匿名调 /api/save 必须是 401，而不是静默写一条 user_id 为空的记录"""
        assert client.post('/api/save', json={'wpm': 1}).status_code == 401


class TestHistoryAPI:
    def test_history_empty(self, auth_client):
        r = auth_client.get('/api/history')
        assert r.status_code == 200
        assert r.get_json() == []

    def test_history_with_data(self, auth_client):
        auth_client.post('/api/save', json={'wpm': 100, 'accuracy': 80, 'time_spent': '00:30'})
        auth_client.post('/api/save', json={'wpm': 150, 'accuracy': 90, 'time_spent': '00:45'})
        r = auth_client.get('/api/history')
        records = r.get_json()
        assert len(records) == 2
        wpms = {r['wpm'] for r in records}
        assert wpms == {100, 150}

    def test_history_requires_login(self, client):
        assert client.get('/api/history').status_code == 401


class TestStreamingChatAPI:
    def test_stream_returns_incremental_sse(self, auth_client, monkeypatch):
        import app as app_module
        monkeypatch.setattr(app_module.ai_handler, 'client', object())
        monkeypatch.setattr(
            app_module.ai_handler, 'stream_chat_with_barista',
            lambda *args, **kwargs: iter(['첫 문장. ', '第二句。']))
        response = auth_client.post('/api/chat/stream', json={
            'message': '안녕하세요', 'history': []
        })
        assert response.status_code == 200
        assert response.mimetype == 'text/event-stream'
        body = response.get_data(as_text=True)
        assert '"type": "delta"' in body
        assert '"type": "speech"' in body
        assert '첫 문장. ' in body
        assert '第二句。' in body
        assert '"type":"done"' in body

    def test_stream_requires_login(self, client):
        response = client.post('/api/chat/stream', json={'message': 'hi'})
        assert response.status_code == 401

    def test_stream_rejects_malformed_history(self, auth_client):
        response = auth_client.post('/api/chat/stream', json={
            'message': '안녕하세요', 'history': ['bad history']
        })
        assert response.status_code == 400

    def test_stream_merges_short_connective_speech_chunks(self, auth_client, monkeypatch):
        """流式语音输出应把短连接语尾块合并，而不是每块单独合成"""
        import app as app_module
        monkeypatch.setattr(app_module.ai_handler, 'client', object())
        monkeypatch.setattr(
            app_module.ai_handler, 'stream_chat_with_barista',
            lambda *args, **kwargs: iter(['비가 와서 ', '우산이 없어요.']))
        response = auth_client.post('/api/chat/stream', json={
            'message': '안녕하세요', 'history': []
        })
        assert response.status_code == 200
        body = response.get_data(as_text=True)
        speech_lines = [line for line in body.splitlines() if '"type": "speech"' in line]
        assert len(speech_lines) == 1
        assert '비가 와서 우산이 없어요.' in speech_lines[0]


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

    def test_generate_ai_topic(self, auth_client, monkeypatch):
        from src import ai_handler
        mock_result = {
            'sentences': [{'content': '안녕하세요', 'translation': '你好', 'intensity': 3.0}]
        }
        monkeypatch.setattr(ai_handler, 'get_korean_typing_content',
                            lambda d, t, l, exclude=None: mock_result)
        r = auth_client.post('/api/generate', json={
            'topic': 'daily', 'difficulty': 'easy', 'length': 'short'
        })
        assert r.status_code == 200
        data = r.get_json()
        assert data['sentences'][0]['content'] == '안녕하세요'

    def test_generate_ai_topic_requires_login(self, client):
        """匿名用户只能练本地题材；AI 生成需要登录（app.py 的 2026-11 策略）"""
        r = client.post('/api/generate', json={
            'topic': 'daily', 'difficulty': 'easy', 'length': 'short'
        })
        assert r.status_code == 401
        assert r.get_json().get('login_required') is True


class TestAnalyzeAPI:
    def test_analyze(self, auth_client, monkeypatch):
        from src import ai_handler
        mock_result = {
            'is_correct': True, 'error_type': 'none',
            'suggestion': '', 'explanation': '完全正确'
        }
        monkeypatch.setattr(ai_handler, 'analyze_typing_error',
                            lambda t, u: mock_result)
        r = auth_client.post('/api/analyze', json={
            'target': '안녕', 'user_input': '안녕'
        })
        assert r.status_code == 200
        data = r.get_json()
        assert data['is_correct'] is True
        assert 'explanation' in data

    def test_analyze_requires_login(self, client):
        r = client.post('/api/analyze', json={'target': '안녕', 'user_input': '안녕'})
        assert r.status_code == 401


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

    def test_extracts_korean_prosodic_boundaries(self):
        from src.text_normalize import extract_prosodic_chunks
        chunks, remainder = extract_prosodic_chunks(
            '비가 와서 우산이 없어요. 비가 오지만 친구를 만났어요.', final=True)
        assert [chunk['text'] for chunk in chunks] == [
            '비가 와서', '우산이 없어요.', '비가 오지만', '친구를 만났어요.'
        ]
        assert [chunk['boundary'] for chunk in chunks] == ['ap', 'ip', 'ap', 'ip']
        assert [chunk['pause_ms'] for chunk in chunks] == [40, 240, 40, 240]
        assert remainder == ''

    def test_keeps_unfinished_stream_tail(self):
        from src.text_normalize import extract_prosodic_chunks
        chunks, remainder = extract_prosodic_chunks('비가 와서 우산')
        assert chunks == [{'text': '비가 와서', 'boundary': 'ap', 'pause_ms': 40}]
        assert remainder == '우산'

    def test_min_chars_merges_short_connective_chunks(self):
        """流式语音块：过短的连接语尾块与后续分句合并，避免半句读成句末语调"""
        from src.text_normalize import extract_prosodic_chunks
        chunks, remainder = extract_prosodic_chunks(
            '비가 와서 우산이 없어요. 비가 오지만 친구를 만났어요.',
            final=True, min_chars=24)
        assert [chunk['text'] for chunk in chunks] == [
            '비가 와서 우산이 없어요.', '비가 오지만 친구를 만났어요.'
        ]
        assert [chunk['boundary'] for chunk in chunks] == ['ip', 'ip']
        assert [chunk['pause_ms'] for chunk in chunks] == [240, 240]
        assert remainder == ''

    def test_min_chars_keeps_short_ap_in_remainder(self):
        from src.text_normalize import extract_prosodic_chunks
        chunks, remainder = extract_prosodic_chunks('비가 와서 우산', min_chars=24)
        assert chunks == []
        assert remainder == '비가 와서 우산'


class TestTtsAPI:
    """服务端 TTS 接口（不打真实微软接口：monkeypatch 合成与缓存目录）"""

    @pytest.fixture(autouse=True)
    def tts_env(self, tmp_path, monkeypatch):
        from src import tts
        monkeypatch.setattr(tts, 'CACHE_DIR', str(tmp_path / 'tts_cache'))
        self.calls = []
        self.voices = []

        def fake_synth(text, path, voice=tts.VOICE):
            self.calls.append(text)
            self.voices.append(voice)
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

    def test_chinese_voice_has_a_separate_cache(self, client):
        from src import tts
        if not tts.is_available():
            pytest.skip('本机未安装 edge-tts')
        zh = client.get('/api/tts', query_string={'text': '你好', 'lang': 'zh'})
        assert zh.status_code == 200
        assert self.voices[-1] == tts.LANG_VOICES['zh']
        assert client.get('/api/tts', query_string={'text': '你好', 'lang': 'zh'}).status_code == 200
        assert len(self.calls) == 1
        assert client.get('/api/tts', query_string={'text': '你好'}).status_code == 200
        assert len(self.calls) == 2
        assert self.voices[-1] == tts.LANG_VOICES['ko']

    def test_post_and_validation(self, client):
        from src import tts
        if not tts.is_available():
            pytest.skip('本机未安装 edge-tts')
        assert client.post('/api/tts', json={'text': '안녕'}).status_code == 200
        assert client.get('/api/tts?text=hello&lang=xx').status_code == 400
        assert client.get('/api/tts?text=').status_code == 400
        assert client.post('/api/tts', json={}).status_code == 400
        assert client.post('/api/tts', json={'text': ['not', 'text']}).status_code == 400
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

        def boom(text, path, voice=None):
            raise RuntimeError('boom')

        monkeypatch.setattr(tts, '_synthesize_to_file', boom)
        r = client.get('/api/tts', query_string={'text': '다른문장입니다'})
        assert r.status_code == 502


class TestNewsShortExhaustion:
    """新闻题材的「已练清单」：本地短句练完之前不重样，练完之后从同格子重抽

    为什么练完不交给 AI：新闻正文要求真实，AI 会编出不存在的韩联社新闻，
    所以 ai_handler 的 news 分支在本地库耗尽后是 random.choice 重抽，不调模型。
    背景：新闻库每个（难度+长度）格子只有个位数到几十条，random.choice 会连着刷出同一句，
    所以才有了这份已练清单。
    """

    LOCAL_SHORT = [
        {'content': '서울 시내 버스 노선이 다음 달부터 조정됩니다.',
         'translation': '首尔市内公交线路将从下月起调整。',
         'difficulty': 'medium', 'length': 'short'},
        {'content': '국립중앙박물관에서 특별전이 열립니다.',
         'translation': '国立中央博物馆举办特展。',
         'difficulty': 'medium', 'length': 'short'},
        {'content': '내일 서울에 비가 내리겠습니다.',
         'translation': '明天首尔将下雨。',
         'difficulty': 'medium', 'length': 'short'},
    ]

    @pytest.fixture(autouse=True)
    def local_news(self, monkeypatch):
        """固定本地新闻库，不依赖运行时生成的 data/news.json（gitignore）"""
        from src import ai_handler
        monkeypatch.setattr(ai_handler, 'REAL_NEWS', self.LOCAL_SHORT)

    def _local_short(self):
        return {it['content'] for it in self.LOCAL_SHORT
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

    def test_local_served_once_each_then_recycles(self, auth_client, monkeypatch):
        """本地短句各发一次；练完后重抽本地标题，绝不调 AI 编新闻

        这里必须用登录态 client：匿名访客的已练清单存在 session 里，上限只有 20 条
        （NEWS_SEEN_MAX，受 cookie 4KB 限制），覆盖不了整个格子；登录用户写
        news_seen 表、上限 200 条，才装得下库里全部 short 标题。
        """
        local = self._local_short()
        assert local, '本地新闻短句库为空，无法验证'
        ai_sentence = '오늘 서울은 맑고 기온이 스무 도까지 오릅니다.'
        self._ai_stub(monkeypatch, ai_sentence, '首尔今天晴朗，气温升至二十度。')

        got = []
        for _ in range(len(local)):
            r = auth_client.post('/api/generate', json={
                'topic': 'news', 'difficulty': 'medium', 'length': 'short'})
            assert r.status_code == 200
            got.append(r.get_json()['sentences'][0]['content'])
        assert len(set(got)) == len(local), f'本地短句被重复发出: {got}'
        assert set(got) == local, '应有且只有本地条目'

        # 第 N+1 次：本地已无未练条目 -> 从该格子重抽，而不是让 AI 现编一条新闻
        r = auth_client.post('/api/generate', json={
            'topic': 'news', 'difficulty': 'medium', 'length': 'short'})
        recycled = r.get_json()['sentences'][0]['content']
        assert recycled in local, f'练完后应重抽本地标题，实际返回: {recycled}'
        assert recycled != ai_sentence, '新闻正文不能由 AI 生成'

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
        all_local = {it['content'] for it in self.LOCAL_SHORT}
        c1 = env.app.test_client()
        assert c1.post('/api/register',
                       json={'username': 'u1', 'password': 'p1'}).status_code == 200
        got = [self._gen(c1) for _ in range(2)]           # 故意留一条没练
        assert len(set(got)) == 2, f'未练过的不该重样: {got}'
        assert set(got) <= all_local

        assert c1.post('/api/logout').status_code == 200

        # 全新 client = 另一台设备（或清过 cookie 的浏览器），重新登录
        c2 = env.app.test_client()
        assert c2.post('/api/login',
                       json={'username': 'u1', 'password': 'p1'}).status_code == 200
        third = self._gen(c2)
        assert third not in got, '已练清单没跨会话保留，重登后又发了练过的条目'
        assert third in all_local - set(got), '应发剩下那条没练过的'

        # 三条全练完 -> 从本地库重抽，不放行 AI 编新闻
        assert self._gen(c2) in all_local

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
    LOCAL = [
        {'content': '서울은 오늘 맑고 기온이 20도까지 오릅니다.',
         'translation': '首尔今天晴朗，气温最高升至20度。',
         'difficulty': 'medium', 'length': 'short'},
    ]

    def test_exhausted_local_news_recycles_without_ai(self, monkeypatch):
        """本地已练完时从同一格子重抽，不调 AI，也不会掉进「今天也喝杯咖啡」"""
        from src import ai_handler
        monkeypatch.setattr(ai_handler, 'REAL_NEWS', self.LOCAL)
        monkeypatch.setattr(ai_handler, 'client', None)
        exclude = {ai_handler.content_key(it['content']) for it in self.LOCAL}
        result = ai_handler.get_korean_typing_content(
            'medium', 'news', 'short', exclude=exclude)
        content = result['sentences'][0]['content']
        assert content == self.LOCAL[0]['content']
        assert '커피' not in content

    def test_empty_news_cell_returns_error(self, monkeypatch):
        """本地库没有该难度+长度的素材时返回错误（路由转 503），不现编新闻"""
        from src import ai_handler
        monkeypatch.setattr(ai_handler, 'REAL_NEWS', [])
        monkeypatch.setattr(ai_handler, 'client', None)
        result = ai_handler.get_korean_typing_content('medium', 'news', 'short')
        assert result.get('error')
        assert 'sentences' not in result
        assert '커피' not in json.dumps(result, ensure_ascii=False)

    def test_news_fallback_material_is_news_flavored(self):
        """兜底文案本身要像新闻：即使将来重新启用新闻兜底，也不能串成咖啡文案。"""
        from src import ai_handler
        for length in ('short', 'long'):
            content = ai_handler._fallback_material('news', length)['sentences'][0]['content']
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

    def test_voice_quality_and_whole_sentence_reading(self):
        """音色按质量排序；练习句整句朗读，不再按逗号切段"""
        html = self._html()
        assert 'function scoreKoreanVoice(voice)' in html
        assert 'KO_VOICE_AVOID' in html
        assert 'u.rate = 0.95;' in html
        assert 'const MAX_SEGMENT = 260;' in html
        assert 'if (raw.length <= MAX_SEGMENT) return [raw];' in html

    def test_typing_speech_uses_server_on_all_devices(self):
        html = self._html()
        flow = html.split('function speakText(text) {', 1)[1].split('function speakWith(', 1)[0]
        assert 'serverPlay(segment' in flow
        assert 'speakWith(' not in flow
        assert 'waitForVoices(' not in flow
        assert 'if (mySeq !== speakSeq) return;' in flow

    def test_chat_tts_strips_markdown_asterisks(self):
        html = self._html()
        assert 'function cleanChatSpeechText(text)' in html
        assert ".replace(/\\*+/g, '')" in html
        assert 'state.buffer += cleanChatSpeechText(text);' in html
        assert 'cleanChatSpeechText(reply);' in html
        assert 'chatHistory.push({role: \'assistant\', content: reply});' in html
        assert 'cleanChatSpeechText(reply)' in html

    def test_chat_tts_skips_punctuation_only_segments(self):
        html = self._html()
        assert "if (/[가-힣ㄱ-ㅎㅏ-ㅣA-Za-z0-9\\u3400-\\u9fff]/.test(text))" in html

    def test_chat_tts_prefetches_next_segment_during_playback(self):
        html = self._html()
        assert 'async function nextChatSpeechBlob(state)' in html
        assert 'pending = nextChatSpeechBlob(state).then(' in html
        assert 'await playChatAudio(result.value.blob, seq);' in html

    def test_chat_tts_prewarm_audio_before_playback(self):
        html = self._html()
        assert 'replySpeech.prewarm = true;' in html
        assert 'if (state.prewarm) prewarmChatSpeech(state);' in html
        assert 'async function prewarmChatSpeech(state)' in html
        assert 'while (batch.length < 2 && state.prewarmCursor < state.segments.length)' in html
        assert 'async function getChatAudio(state, index, seq, checkSequence)' in html
        assert 'getChatAudio(state, index, seq, true)' in html

    def test_chat_tts_retries_transient_errors_without_skipping_segment(self):
        html = self._html()
        assert 'for (let attempt = 0; attempt < 2; attempt++)' in html
        assert 'if (response.status < 500 || attempt === 1)' in html
        assert 'pending = fetchChatAudio(state.segments[index], seq, checkSequence);' in html
        assert 'state.fetchCursor = Math.max(state.fetchCursor, index + 1);' in html
        assert 'state.cursor = result.value.index + 1;' in html

    def test_chat_tts_has_restart_continue_and_pause_controls(self):
        html = self._html()
        assert "restartButton.textContent = '⏮ 从头朗读';" in html
        assert "continueButton.textContent = '▶ 继续朗读';" in html
        assert 'function pauseChatSpeech(state)' in html
        assert 'state.fetchCursor = state.cursor;' in html

    def test_tts_uses_normal_rate(self):
        from src import tts
        assert tts.RATE == '+0%'


class TestKeyboardHintContract:
    """键盘提示的契约护栏：必须从输入值反推，不能退回 composition 事件依赖"""

    def _html(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'templates', 'ah-ah.html')
        with open(path, encoding='utf-8') as f:
            return f.read()

    def test_hint_is_value_based_not_composition_event_based(self):
        html = self._html()
        assert 'function getTypingHint' in html
        assert 'function alignTypedKeys' in html
        # 旧的 composition 状态机被移除，防止半成品音节被误判为已提交、提示跳字
        assert 'typingCompositionStartLength' not in html
        assert 'getTypingProgress' not in html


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

    所有 AI 请求都必须复用配置的模型名，并明确思考模式。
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

    def test_stream_chat_disables_thinking_and_yields_deltas(self, monkeypatch):
        import types
        from src import ai_handler
        captured = []

        class _Completions:
            def create(self, **kwargs):
                captured.append(kwargs)
                return iter([
                    types.SimpleNamespace(choices=[types.SimpleNamespace(
                        delta=types.SimpleNamespace(content='첫 문장'))]),
                    types.SimpleNamespace(choices=[types.SimpleNamespace(
                        delta=types.SimpleNamespace(content=' 이어집니다'))]),
                ])

        stub = types.SimpleNamespace(chat=types.SimpleNamespace(completions=_Completions()))
        monkeypatch.setattr(ai_handler, 'client', stub)
        assert ''.join(ai_handler.stream_chat_with_barista('hi')) == '첫 문장 이어집니다'
        assert captured[0]['stream'] is True
        assert captured[0]['model'] == ai_handler.MODEL
        assert captured[0]['extra_body'] == ai_handler.NO_THINKING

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


class TestTranslationNeverLost:
    """生成结果必须「有正文就有译文」

    线上故障：句子正常显示，译文位置却是占位符 (自动生成)。根因是模型把一条素材
    拆成 2-3 个 sentences 对象，而校验/前端只读 sentences[0] —— 合计 41 字（合格）
    被判成首句 23 字（不合格），重试 5 次耗尽后把最后的正文配上写死的占位译文返回。
    """

    def _stub(self, monkeypatch, payloads, translate_payload=None):
        """payloads: 依次返回的响应，用完后重复最后一条。

        translate_payload: 兜底翻译请求（system 提示是「你是韩中翻译」）的响应，
        不传则照常走 payloads。返回 (ai_handler, 调用 kwargs 列表)。
        """
        import types
        from src import ai_handler

        calls = []

        class _Completions:
            def create(self, **kwargs):
                calls.append(kwargs)
                system = (kwargs.get('messages') or [{}])[0].get('content') or ''
                if translate_payload is not None and system.startswith('你是韩中翻译'):
                    payload = translate_payload
                else:
                    payload = payloads[min(len(calls) - 1, len(payloads) - 1)]
                choice = types.SimpleNamespace(
                    message=types.SimpleNamespace(content=payload), finish_reason='stop')
                return types.SimpleNamespace(choices=[choice])

        monkeypatch.setattr(ai_handler, 'client', types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=_Completions())))
        return ai_handler, calls

    def test_split_sentences_are_merged_not_rejected(self, monkeypatch):
        """两句各 10 字、合计 21 字（短句合格）→ 应当一次命中并整段返回，不该重试"""
        payload = json.dumps({'sentences': [
            {'content': '오늘 날씨가 참 좋네요.', 'translation': '今天天气真好。', 'intensity': 3.0},
            {'content': '산책하기 딱 좋은 날이에요.', 'translation': '正适合散步的日子。', 'intensity': 3.0},
        ]})
        h, calls = self._stub(monkeypatch, [payload])
        result = h.get_korean_typing_content('easy', 'daily', 'short')
        item = result['sentences'][0]
        assert len(calls) == 1, '合并后已满足字数，不应触发重试'
        assert item['content'] == '오늘 날씨가 참 좋네요. 산책하기 딱 좋은 날이에요.'
        assert item['translation'] == '今天天气真好。 正适合散步的日子。'

    def test_exhausted_retry_keeps_real_translation(self, monkeypatch):
        """5 次都太短 → 仍返回模型写的正文，译文必须是真译文而不是 (自动生成)"""
        payload = json.dumps({'sentences': [
            {'content': '짧아요.', 'translation': '很短。', 'intensity': 3.0}]})
        h, calls = self._stub(monkeypatch, [payload])
        item = h.get_korean_typing_content('easy', 'daily', 'short')['sentences'][0]
        assert len(calls) == 5
        assert item['translation'] == '很短。'
        assert '(自动生成)' not in item['translation']

    def test_missing_translation_is_repaired(self, monkeypatch):
        """模型漏掉 translation → 补一次纯翻译请求，绝不把占位符交给用户"""
        no_trans = json.dumps({'sentences': [{'content': '짧아요.', 'intensity': 3.0}]})
        repair = '这句子太短了。'
        h, calls = self._stub(monkeypatch, [no_trans], translate_payload=repair)
        item = h.get_korean_typing_content('easy', 'daily', 'short')['sentences'][0]
        assert item['content'] == '짧아요.'
        assert item['translation'] == repair
        assert '(自动生成)' not in item['translation']
        assert calls[-1]['temperature'] == 0.2, '最后那次应当是纯翻译请求'


class TestCustomSentenceAPI:
    """自定义题材：中文句子 → 韩语翻译接口"""

    def test_requires_login(self, client):
        r = client.post('/api/custom-sentence', json={'text': '今天天气很好'})
        assert r.status_code == 401

    @pytest.mark.parametrize('payload', [
        [],
        'text',
        {},
        {'text': 123},
        {'text': ['你好']},
        {'text': '   '},
        {'text': '好'},
        {'text': '今天' * 31},
        {'text': 'hello world'},
    ])
    def test_rejects_invalid_input(self, auth_client, payload):
        r = auth_client.post('/api/custom-sentence', json=payload)
        assert r.status_code == 400

    def test_success_collapses_whitespace(self, auth_client, monkeypatch):
        import app as app_module
        captured = {}

        def fake_translate(text):
            captured['text'] = text
            return {'korean': '오늘 날씨가 좋아요.', 'chinese': '今天天气很好。'}

        monkeypatch.setattr(app_module.ai_handler, 'client', object())
        monkeypatch.setattr(app_module.ai_handler, 'translate_custom_sentence', fake_translate)
        r = auth_client.post('/api/custom-sentence', json={'text': '  今天   天气  很好  '})
        assert r.status_code == 200
        assert captured['text'] == '今天 天气 很好'
        assert r.get_json() == {'korean': '오늘 날씨가 좋아요.', 'chinese': '今天天气很好。'}

    def test_503_when_client_missing(self, auth_client, monkeypatch):
        import app as app_module
        called = []
        monkeypatch.setattr(app_module.ai_handler, 'client', None)
        monkeypatch.setattr(app_module.ai_handler, 'translate_custom_sentence',
                            lambda text: called.append(text))
        r = auth_client.post('/api/custom-sentence', json={'text': '今天天气很好'})
        assert r.status_code == 503
        assert called == []

    def test_502_when_translation_returns_none(self, auth_client, monkeypatch):
        import app as app_module
        monkeypatch.setattr(app_module.ai_handler, 'client', object())
        monkeypatch.setattr(app_module.ai_handler, 'translate_custom_sentence', lambda text: None)
        r = auth_client.post('/api/custom-sentence', json={'text': '今天天气很好'})
        assert r.status_code == 502

    def test_502_does_not_leak_exception(self, auth_client, monkeypatch):
        import app as app_module

        def boom(text):
            raise RuntimeError('secret-boom')

        monkeypatch.setattr(app_module.ai_handler, 'client', object())
        monkeypatch.setattr(app_module.ai_handler, 'translate_custom_sentence', boom)
        r = auth_client.post('/api/custom-sentence', json={'text': '今天天气很好'})
        assert r.status_code == 502
        assert 'secret-boom' not in r.get_data(as_text=True)

    def test_generate_rejects_custom_topic(self, auth_client):
        r = auth_client.post('/api/generate', json={
            'topic': 'custom', 'difficulty': 'medium', 'length': 'short'
        })
        assert r.status_code == 400


class TestCustomSentenceTranslation:
    """translate_custom_sentence 的模型配置与输出校验"""

    def _stub(self, monkeypatch, payloads):
        import types
        from src import ai_handler

        calls = []

        class _Completions:
            def create(self, **kwargs):
                calls.append(kwargs)
                payload = payloads[min(len(calls) - 1, len(payloads) - 1)]
                choice = types.SimpleNamespace(
                    message=types.SimpleNamespace(content=payload), finish_reason='stop')
                return types.SimpleNamespace(choices=[choice])

        monkeypatch.setattr(ai_handler, 'client', types.SimpleNamespace(
            chat=types.SimpleNamespace(completions=_Completions())))
        return ai_handler, calls

    def test_cleans_korean_and_uses_model_config(self, monkeypatch):
        payload = json.dumps({
            'korean': '오늘은 靑·與 … 좋아요',
            'chinese': '今天青与…很好',
        })
        h, calls = self._stub(monkeypatch, [payload])
        result = h.translate_custom_sentence('今天很好')
        assert result['korean'] == '오늘은 청, 여 ... 좋아요'
        assert result['chinese'] == '今天青与…很好'
        assert calls[0]['model'] == h.MODEL
        assert calls[0]['extra_body'] == h.NO_THINKING
        assert calls[0]['response_format'] == {'type': 'json_object'}
        assert calls[0]['max_tokens'] == 500
        assert calls[0]['timeout'] == 20
        assert calls[0]['temperature'] == 0.4

    def test_retries_invalid_then_succeeds(self, monkeypatch):
        bad = json.dumps({'korean': '오늘 weather 좋아요', 'chinese': '今天天气好'})
        good = json.dumps({'korean': '오늘 날씨가 좋아요.', 'chinese': '今天天气很好。'})
        h, calls = self._stub(monkeypatch, [bad, good])
        result = h.translate_custom_sentence('今天天气很好')
        assert result['korean'] == '오늘 날씨가 좋아요.'
        assert len(calls) == 2
        assert calls[1]['temperature'] == 0.2
        assert '上次输出不合格' in calls[1]['messages'][1]['content']

    @pytest.mark.parametrize('payload', [
        'not json',
        json.dumps({'korean': 123, 'chinese': '中文'}),
        json.dumps({'korean': 'short', 'chinese': '中文'}),
        json.dumps({'korean': '안녕하세요 hello', 'chinese': '中文'}),
        json.dumps({'korean': '안녕하세요 世界', 'chinese': '中文'}),
        json.dumps({'korean': '가', 'chinese': '中文'}),
        json.dumps({'korean': '가' * 121, 'chinese': '中文'}),
        json.dumps({'korean': ['안녕'], 'chinese': '中文'}),
    ])
    def test_gives_up_after_two_invalid_attempts(self, monkeypatch, payload):
        h, calls = self._stub(monkeypatch, [payload])
        assert h.translate_custom_sentence('今天天气很好') is None
        assert len(calls) == 2

    def test_missing_chinese_falls_back_to_original(self, monkeypatch):
        payload = json.dumps({'korean': '오늘 날씨가 좋아요.'})
        h, _ = self._stub(monkeypatch, [payload])
        result = h.translate_custom_sentence('今天天气很好')
        assert result['chinese'] == '今天天气很好'

    def test_missing_client_returns_none(self, monkeypatch):
        from src import ai_handler
        monkeypatch.setattr(ai_handler, 'client', None)
        assert ai_handler.translate_custom_sentence('今天天气很好') is None

    def test_does_not_log_user_text(self, monkeypatch, capsys):
        payload = json.dumps({'korean': '오늘 날씨가 좋아요.', 'chinese': '今天天气很好。'})
        h, _ = self._stub(monkeypatch, [payload])
        h.translate_custom_sentence('秘密句子ABC')
        captured = capsys.readouterr()
        assert '秘密句子ABC' not in captured.out + captured.err


class TestCustomPracticeCup:
    """自定义练习计入每日 10 句咖啡杯，照片参考句仍不计入"""

    def _save_many(self, auth_client, topic):
        last = None
        for _ in range(10):
            last = auth_client.post('/api/save', json={
                'wpm': 100, 'accuracy': 100, 'time_spent': '00:20',
                'topic': topic, 'difficulty': 'medium', 'length': 'short',
                'content': '오늘 날씨가 좋아요.',
            })
        return last

    def test_custom_counts_toward_daily_cup(self, auth_client):
        last = self._save_many(auth_client, 'custom')
        assert last.status_code == 200
        assert last.get_json()['cup']['daily_count'] == 10

    def test_image_topic_does_not_count(self, auth_client):
        last = self._save_many(auth_client, 'image')
        assert last.status_code == 200
        assert last.get_json()['cup']['daily_count'] == 0


class TestCustomFrontendContract:
    def _html(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'templates', 'ah-ah.html')
        with open(path, encoding='utf-8') as f:
            return f.read()

    def test_custom_topic_wired(self):
        html = self._html()
        assert '<option value="custom">' in html
        assert '/api/custom-sentence' in html
        assert 'topic === CUSTOM_TOPIC' in html
        assert "custom: '自定义'" in html
        assert html.count('const m = {') == 1
