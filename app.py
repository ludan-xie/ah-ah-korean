import os
import json
import sqlite3
import sys
from datetime import timedelta

# Windows 下 stdout 重定向（后台运行/日志文件）时默认 GBK，emoji 打印会崩溃，统一转 UTF-8
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
from flask import Flask, request, jsonify, send_from_directory, send_file, session
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'instance', 'data.db')
SECRET_KEY_PATH = os.path.join(BASE_DIR, 'instance', 'secret_key')


def _load_secret_key():
    """secret_key 必须跨重启保持稳定，否则服务器一重启所有用户登录态失效。
    优先使用环境变量 SECRET_KEY；否则从 instance/secret_key 文件读取；
    首次运行时自动生成并写入该文件。"""
    env_key = os.getenv("SECRET_KEY")
    if env_key:
        return env_key
    try:
        with open(SECRET_KEY_PATH, 'r', encoding='utf-8') as f:
            saved = f.read().strip()
            if saved:
                return saved
    except FileNotFoundError:
        pass
    key = os.urandom(24).hex()
    os.makedirs(os.path.dirname(SECRET_KEY_PATH), exist_ok=True)
    with open(SECRET_KEY_PATH, 'w', encoding='utf-8') as f:
        f.write(key)
    return key


app = Flask(__name__)
app.secret_key = _load_secret_key()
# 登录态保持 30 天（关闭浏览器后 cookie 依然有效）
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
CORS(app, supports_credentials=True)

@app.route("/")
def index():
    return send_from_directory(os.path.join(BASE_DIR, "templates"), "ah-ah.html")

@app.route("/<path:path>")
def static_files(path):
    return send_from_directory(os.path.join(BASE_DIR, "static"), path)

try:
    from src import ai_handler
except ImportError:
    print("⚠️ 警告: 未找到 ai_handler.py 文件。部分AI功能将无法运行，但服务器仍可启动。")

# 朗读兜底（服务端 TTS）：未装 edge-tts 时模块内部已兜底，不影响启动
from src import tts

def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_progress (
            user_id INTEGER PRIMARY KEY,
            best_accuracy INTEGER DEFAULT 0,
            best_speed_at_100 INTEGER DEFAULT 0,
            practice_days TEXT DEFAULT '[]',
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    # 为已有数据库迁移：如果旧表没有 best_speed_at_100 列则添加
    try:
        cursor.execute("ALTER TABLE user_progress ADD COLUMN best_speed_at_100 INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass  # 列已存在
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            wpm INTEGER,
            accuracy INTEGER,
            time_spent TEXT,
            topic TEXT DEFAULT 'daily',
            difficulty TEXT DEFAULT 'medium',
            length TEXT DEFAULT 'short',
            content TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    # 为已有数据库迁移
    for col, col_def in [('topic', "TEXT DEFAULT 'daily'"),
                          ('difficulty', "TEXT DEFAULT 'medium'"),
                          ('length', "TEXT DEFAULT 'short'"),
                          ('content', "TEXT DEFAULT ''")]:
        try:
            cursor.execute(f"ALTER TABLE records ADD COLUMN {col} {col_def}")
        except sqlite3.OperationalError:
            pass
    # 「新闻时事」已练清单（登录用户存库，关浏览器/换设备都不丢）
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS news_seen (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            content_key TEXT NOT NULL,
            seen_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (user_id, content_key),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_news_seen_user ON news_seen (user_id, id DESC)')
    conn.commit()
    conn.close()
    print("✅ 数据库初始化完成")

def login_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return jsonify({"error": "请先登录"}), 401
        return f(*args, **kwargs)
    return decorated


# ---- 「新闻时事」已练清单 ----
# 新闻库每个（难度+长度）格子只有几条到几十条，random.choice 会连着刷出同一句。
# 这里把已经发过的素材指纹记下来，ai_handler 匹配时跳过；
# 全部跳过完时，ai_handler 会从同一格子里重抽（新闻正文禁止 AI 生成，见 ai_handler.news 分支）。
# 存指纹而不是原文，是因为指纹短、且不落用户练了什么原文。
# 登录用户写 news_seen 表 —— 关浏览器、换设备、退出重登都不清零；
# 未登录访客没有身份可用，只能退化存 session（关浏览器即失效）。
NEWS_SEEN_KEY = 'news_seen'
NEWS_SEEN_MAX = 20         # 匿名访客：存 session，受 cookie 4KB 限制
NEWS_SEEN_DB_MAX = 200     # 登录用户：存数据库，足够覆盖整个本地新闻库


def _seen_keys(user_id=None):
    """取已练指纹清单：登录用户读库，匿名访客读 session。"""
    if user_id is None:
        return list(session.get(NEWS_SEEN_KEY) or [])
    try:
        conn = sqlite3.connect(DB_PATH)
        try:
            rows = conn.execute(
                "SELECT content_key FROM news_seen WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, NEWS_SEEN_DB_MAX)
            ).fetchall()
        finally:
            conn.close()
        return [row[0] for row in rows]
    except sqlite3.Error as e:
        # 读不到就当没练过（宁可重复一句，也不能让生成接口 500）
        print(f"读取已练清单失败: {e}")
        return []


def _store_seen(user_id, key):
    """写入一条已练指纹，并裁掉超出上限的旧记录。"""
    conn = sqlite3.connect(DB_PATH)
    try:
        # OR REPLACE：重复练到同一句时把它的 id 顶到最新，剪枝优先淘汰真正久远的
        conn.execute(
            "INSERT OR REPLACE INTO news_seen (user_id, content_key) VALUES (?, ?)",
            (user_id, key)
        )
        conn.execute(
            "DELETE FROM news_seen WHERE user_id = ? AND id NOT IN ("
            "  SELECT id FROM news_seen WHERE user_id = ? ORDER BY id DESC LIMIT ?)",
            (user_id, user_id, NEWS_SEEN_DB_MAX)
        )
        conn.commit()
    finally:
        conn.close()


def _remember_news(result):
    """把刚发出的新闻素材记进已练清单（去重）。"""
    sentences = (result or {}).get('sentences') or []
    content = (sentences[0].get('content') or '') if sentences else ''
    if not content:
        return
    key = ai_handler.content_key(content)
    user_id = session.get('user_id')
    if user_id is not None:
        try:
            _store_seen(user_id, key)
        except sqlite3.Error as e:
            # 记录失败不该让一次成功的生成变成 500
            print(f"写入已练清单失败: {e}")
        return
    seen = [k for k in (session.get(NEWS_SEEN_KEY) or []) if k != key]
    seen.append(key)
    session[NEWS_SEEN_KEY] = seen[-NEWS_SEEN_MAX:]


def _merge_session_news(user_id):
    """登录/注册时把匿名期间练过的清单并进账号，避免登录后又刷到同一句。"""
    keys = session.get(NEWS_SEEN_KEY) or []
    if not keys:
        return
    try:
        conn = sqlite3.connect(DB_PATH)
        try:
            conn.executemany(
                "INSERT OR IGNORE INTO news_seen (user_id, content_key) VALUES (?, ?)",
                [(user_id, k) for k in keys]
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error as e:
        print(f"合并匿名已练清单失败: {e}")
        return
    session.pop(NEWS_SEEN_KEY, None)

# ---- 注册 ----
@app.route('/api/register', methods=['POST'])
def register():
    data = request.json
    username = (data.get('username') or '').strip()
    password = (data.get('password') or '').strip()
    if not username or not password:
        return jsonify({"error": "用户名和密码不能为空"}), 400
    if len(username) > 20:
        return jsonify({"error": "用户名不超过20个字符"}), 400
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM users WHERE username = ?", (username,))
    if cursor.fetchone():
        conn.close()
        return jsonify({"error": "用户名已存在"}), 409
    pw_hash = generate_password_hash(password)
    cursor.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)", (username, pw_hash))
    user_id = cursor.lastrowid
    cursor.execute("INSERT INTO user_progress (user_id) VALUES (?)", (user_id,))
    conn.commit()
    conn.close()
    session['user_id'] = user_id
    session['username'] = username
    session.permanent = True
    _merge_session_news(user_id)   # 匿名期间练过的清单并进账号
    return jsonify({"status": "success", "username": username})

# ---- 登录 ----
@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    username = (data.get('username') or '').strip()
    password = (data.get('password') or '').strip()
    if not username or not password:
        return jsonify({"error": "用户名和密码不能为空"}), 400
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id, password_hash FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()
    if not row or not check_password_hash(row[1], password):
        return jsonify({"error": "用户名或密码错误"}), 401
    session['user_id'] = row[0]
    session['username'] = username
    session.permanent = True
    _merge_session_news(row[0])   # 匿名期间练过的清单并进账号
    return jsonify({"status": "success", "username": username})

# ---- 登出 ----
@app.route('/api/logout', methods=['POST'])
def logout():
    # 只清 cookie 里的登录态；登录用户的已练清单在 news_seen 表里，退出重登还在
    session.clear()
    return jsonify({"status": "success"})

# ---- 获取当前登录状态 ----
@app.route('/api/me', methods=['GET'])
def me():
    if 'user_id' in session:
        return jsonify({"logged_in": True, "username": session.get('username')})
    return jsonify({"logged_in": False})

# ---- 保存成绩 ----
@app.route('/api/save', methods=['POST'])
@login_required
def save_record():
    data = request.json
    wpm = data.get('wpm', 0)
    accuracy = data.get('accuracy', 0)
    time_spent = data.get('time_spent', "00:00")
    topic = data.get('topic', 'daily')
    difficulty = data.get('difficulty', 'medium')
    length = data.get('length', 'short')
    content = data.get('content', '')
    user_id = session['user_id']
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO records (user_id, wpm, accuracy, time_spent, topic, difficulty, length, content) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, wpm, accuracy, time_spent, topic, difficulty, length, content)
        )
        conn.commit()
        conn.close()
        return jsonify({"status": "success", "message": "成绩已保存"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ---- 生成素材 ----
@app.route('/api/generate', methods=['POST'])
def generate_text():
    data = request.json
    topic = data.get('topic', 'daily')
    difficulty = data.get('difficulty', 'medium')
    length = data.get('length', 'short')
    # 只有新闻题材带「已练清单」：其余题材每个格子的本地素材有 20-38 条，不需要
    seen = _seen_keys(session.get('user_id')) if topic == 'news' else None
    try:
        result = ai_handler.get_korean_typing_content(difficulty, topic, length, exclude=seen)
        if topic == 'news' and result and result.get('error'):
            return jsonify(result), 503
        if topic == 'news' and result is None:
            return jsonify({"error": "当前没有可用的韩联社新闻素材，请稍后重试。"}), 503
        if result is None:
            short_fallback = "커피 한 잔 하면서 즐겁게 연습해요."
            long_fallback = "아침에 커피 한 잔을 내려 마시면서 하루를 시작했습니다. 따뜻한 햇살이 좋았어요."
            content = long_fallback if length == "long" else short_fallback
            result = {"sentences": [{"content": content, "translation": "喝杯咖啡愉快地练习韩语吧！", "intensity": 2.0}]}
        if topic == 'news':
            _remember_news(result)
        return jsonify(result)
    except Exception as e:
        print(f"生成文本时出错: {e}")
        return jsonify({"error": "AI生成失败"}), 500

# ---- 朗读音频（服务端 TTS 兜底：微信等不支持 Web Speech API 的浏览器用）----
@app.route('/api/tts', methods=['GET', 'POST'])
def tts_audio():
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        text = (data.get('text') or '').strip()
    else:
        # GET 是前端主路径：<audio src="/api/tts?text=..."> 直接吃浏览器 HTTP 缓存
        text = (request.args.get('text') or '').strip()
    if not text:
        return jsonify({"error": "text 不能为空"}), 400
    if len(text) > tts.MAX_TEXT_LEN:
        return jsonify({"error": f"text 过长（上限 {tts.MAX_TEXT_LEN} 字）"}), 400
    if not tts.is_available():
        return jsonify({"error": "服务端朗读暂不可用"}), 503
    try:
        path = tts.get_audio_path(text)
    except tts.TtsError:
        return jsonify({"error": "语音合成失败，请稍后再试"}), 502
    resp = send_file(path, mimetype='audio/mpeg', conditional=True)
    resp.headers['Cache-Control'] = 'public, max-age=604800'  # 同一句重复朗读不再回服务器
    return resp

# ---- AI 对话 ----
@app.route('/api/chat', methods=['POST'])
def chat():
    data = request.json
    message = (data.get('message') or '').strip()
    context = (data.get('context') or '').strip()
    history = data.get('history') or []

    if not message:
        return jsonify({"error": "消息不能为空"}), 400
    if len(message) > 500:
        return jsonify({"error": "消息过长，请控制在500字以内"}), 400

    try:
        result = ai_handler.chat_with_barista(message, context_text=context or None, chat_history=history)
        return jsonify(result)
    except Exception as e:
        print(f"对话接口出错: {e}")
        return jsonify({"reply": "抱歉，咖啡师暂时不在，请稍后再试~", "error": str(e)}), 500

# ---- AI纠错 ----
@app.route('/api/analyze', methods=['POST'])
def analyze_error():
    data = request.json
    target = data.get('target', '')
    user_input = data.get('user_input', '')
    try:
        result = ai_handler.analyze_typing_error(target, user_input)
        return jsonify(result)
    except Exception as e:
        print(f"分析错误时出错: {e}")
        return jsonify({"error": "分析失败"}), 500

# ---- 历史记录 ----
@app.route('/api/history', methods=['GET'])
@login_required
def get_history():
    user_id = session['user_id']
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM records WHERE user_id = ? ORDER BY created_at DESC", (user_id,))
        rows = cursor.fetchall()
        conn.close()
        return jsonify([dict(row) for row in rows])
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ---- 删除记录 ----
@app.route('/api/history/<int:record_id>', methods=['DELETE'])
@login_required
def delete_record(record_id):
    user_id = session['user_id']
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("DELETE FROM records WHERE id = ? AND user_id = ?", (record_id, user_id))
        deleted = cursor.rowcount
        conn.commit()
        conn.close()
        if deleted:
            return jsonify({"status": "success", "message": "记录已删除"})
        return jsonify({"error": "记录不存在或无权删除"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ---- 获取进度 ----
@app.route('/api/progress', methods=['GET'])
@login_required
def get_progress():
    user_id = session['user_id']
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT best_accuracy, best_speed_at_100, practice_days FROM user_progress WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        conn.close()
        if row:
            return jsonify({"best_accuracy": row[0], "best_speed_at_100": row[1], "practice_days": json.loads(row[2])})
        return jsonify({"best_accuracy": 0, "best_speed_at_100": 0, "practice_days": []})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ---- 保存进度 ----
@app.route('/api/progress', methods=['POST'])
@login_required
def save_progress():
    user_id = session['user_id']
    data = request.json
    best_accuracy = data.get('best_accuracy', 0)
    best_speed_at_100 = data.get('best_speed_at_100', 0)
    practice_days = json.dumps(data.get('practice_days', []))
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO user_progress (user_id, best_accuracy, best_speed_at_100, practice_days) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET best_accuracy=excluded.best_accuracy, best_speed_at_100=excluded.best_speed_at_100, practice_days=excluded.practice_days",
            (user_id, best_accuracy, best_speed_at_100, practice_days)
        )
        conn.commit()
        conn.close()
        return jsonify({"status": "success"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 无论是直接运行还是 WSGI 导入，都自动初始化数据库
init_db()

if __name__ == '__main__':
    print("🚀 Flask 服务器正在启动... http://127.0.0.1:5000")
    app.run(debug=True, port=5000)
