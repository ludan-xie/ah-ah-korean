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
