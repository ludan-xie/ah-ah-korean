import os
import json
import random
import re
import sqlite3
import sys
from datetime import timedelta

# Windows 下 stdout 重定向（后台运行/日志文件）时默认 GBK，emoji 打印会崩溃，统一转 UTF-8
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
from flask import Flask, Response, request, jsonify, send_from_directory, send_file, session, render_template, make_response
from flask_cors import CORS
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
from src.text_normalize import extract_prosodic_chunks, has_cjk

load_dotenv()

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
IMAGE_MAX_UPLOAD_BYTES = int(os.getenv('IMAGE_MAX_UPLOAD_BYTES', str(5 * 1024 * 1024)))
app.config['MAX_CONTENT_LENGTH'] = IMAGE_MAX_UPLOAD_BYTES + 1024 * 1024
# 登录态保持 30 天（关闭浏览器后 cookie 依然有效）
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
CORS(app, supports_credentials=True)

@app.errorhandler(413)
def image_too_large(_error):
    return jsonify({'error': '图片过大，请选择 5MB 以内的照片'}), 413

CSS_PATH = os.path.join(BASE_DIR, "static", "css", "style.css")


def _asset_version():
    """样式表版本号取文件 mtime：每次改 CSS 都会得到新 URL，
    避免手机浏览器「HTML 已更新、CSS 仍用旧缓存」导致新元素没有样式。"""
    try:
        return int(os.path.getmtime(CSS_PATH))
    except OSError:
        return 0


@app.route("/")
def index():
    response = make_response(render_template("ah-ah.html", asset_version=_asset_version()))
    response.headers['Cache-Control'] = 'no-cache'
    return response

@app.route("/<path:path>")
def static_files(path):
    return send_from_directory(os.path.join(BASE_DIR, "static"), path)

try:
    from src import ai_handler
except ImportError:
    print("⚠️ 警告: 未找到 ai_handler.py 文件。部分AI功能将无法运行，但服务器仍可启动。")

try:
    from src import image_scoring
except ImportError:
    image_scoring = None
    print('⚠️ 警告: 图片评分模块不可用')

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
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS image_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            usage_date TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_image_usage_user_date ON image_usage (user_id, usage_date)')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS practice_cup_days (
            user_id INTEGER NOT NULL,
            practice_date TEXT NOT NULL,
            PRIMARY KEY (user_id, practice_date),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_practice_cup_days_user_date ON practice_cup_days (user_id, practice_date)')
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
        cup = _update_practice_cup(user_id)
        return jsonify({"status": "success", "message": "成绩已保存", "cup": cup})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# ---- 匿名用户可用的本地素材选择 ----
_ANONYMOUS_LOCAL_RANGES = {
    "topik": {
        "easy": {"short": (13, 21), "long": (22, 64)},
        "medium": {"short": (11, 23), "long": (24, 127)},
        "hard": {"short": (14, 24), "long": (25, 115)},
    },
    "lyrics": {
        "easy": {"short": (4, 16), "long": (17, 25)},
        "medium": {"short": (6, 20), "long": (26, 39)},
        "hard": {"short": (7, 26), "long": (41, 59)},
    },
    "drama": {
        "easy": {"short": (2, 14), "long": (15, 74)},
        "medium": {"short": (9, 24), "long": (25, 58)},
        "hard": {"short": (9, 40), "long": (41, 118)},
    },
}


def _anonymous_local_material(topic, difficulty, length, exclude=None):
    """Select local-only content for anonymous requests; never calls an AI provider."""
    source = {
        "lyrics": ai_handler.REAL_LYRICS,
        "drama": ai_handler.REAL_DRAMA,
        "topik": ai_handler.REAL_TOPIK,
        "news": ai_handler.REAL_NEWS,
    }.get(topic)
    if source is None:
        return None

    excluded = {str(key) for key in (exclude or ())}
    char_range = None
    if topic in _ANONYMOUS_LOCAL_RANGES:
        topic_ranges = _ANONYMOUS_LOCAL_RANGES[topic]
        char_range = topic_ranges.get(difficulty, topic_ranges["medium"]).get(length)

    def matches(item, skip_seen):
        content = item.get("content", "")
        return (
            item.get("difficulty") == difficulty
            and item.get("length") == length
            and (not skip_seen or ai_handler.content_key(content) not in excluded)
            and (char_range is None or char_range[0] <= ai_handler.count_content_chars(content) <= char_range[1])
        )

    filtered = [item for item in source if matches(item, skip_seen=True)]
    if not filtered and topic == "news":
        # 新闻只允许本地素材；匿名清单装满后可在同一格子重抽，但仍不调用 AI。
        filtered = [item for item in source if matches(item, skip_seen=False)]
    return {"sentences": [random.choice(filtered)]} if filtered else None


# ---- 生成素材 ----
@app.route('/api/generate', methods=['POST'])
def generate_text():
    data = request.json
    topic = data.get('topic', 'daily')
    difficulty = data.get('difficulty', 'medium')
    length = data.get('length', 'short')
    # 自定义题材必须走中文→韩语翻译接口，不能落到通用素材生成
    if topic == 'custom':
        return jsonify({"error": "自定义句子请使用翻译接口"}), 400
    logged_in = 'user_id' in session
    local_topics = {'lyrics', 'drama', 'topik', 'news'}

    if not logged_in:
        if topic not in local_topics:
            return jsonify({"error": "请先登录后使用 AI 生成素材。", "login_required": True}), 401
        seen = _seen_keys() if topic == 'news' else None
        result = _anonymous_local_material(topic, difficulty, length, exclude=seen)
        if result is None:
            if topic == 'news':
                return jsonify({"error": "当前没有可用的韩联社新闻素材，请稍后重试。"}), 503
            return jsonify({
                "error": "当前选项的本地素材暂时用完，请登录后继续使用 AI 生成。",
                "login_required": True,
            }), 401
        if topic == 'news':
            _remember_news(result)
        return jsonify(result)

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

# ---- 自定义题材：中文句子 → 韩语翻译 ----
CUSTOM_SENTENCE_MIN_INPUT = 2
CUSTOM_SENTENCE_MAX_INPUT = 60


@app.route('/api/custom-sentence', methods=['POST'])
@login_required
def custom_sentence():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "请求格式不正确"}), 400
    raw = data.get('text')
    if not isinstance(raw, str):
        return jsonify({"error": "请输入要练习的中文句子"}), 400
    text = re.sub(r'\s+', ' ', raw).strip()
    if not (CUSTOM_SENTENCE_MIN_INPUT <= len(text) <= CUSTOM_SENTENCE_MAX_INPUT):
        return jsonify({"error": "句子长度需在 2-60 个字符之间"}), 400
    if not has_cjk(text):
        return jsonify({"error": "请输入包含中文的句子"}), 400
    if ai_handler.client is None:
        return jsonify({"error": "自定义翻译暂时不可用，请稍后再试"}), 503
    try:
        result = ai_handler.translate_custom_sentence(text)
    except Exception as exc:
        # 不记录用户原文，也不把异常细节返回给前端
        print(f"自定义翻译接口失败: {type(exc).__name__}")
        return jsonify({"error": "翻译失败，请稍后重试"}), 502
    if not result or not result.get('korean'):
        return jsonify({"error": "翻译失败，请稍后重试"}), 502
    return jsonify({"korean": result['korean'],
                    "chinese": result.get('chinese') or text})

# ---- 照片拉花：用户上传照片并练习韩语描述 ----
IMAGE_DAILY_LIMIT = 4
IMAGE_PER_MINUTE_LIMIT = int(os.getenv('IMAGE_PER_MINUTE_LIMIT', '3'))
IMAGE_MIN_TEXT = 10
IMAGE_MAX_TEXT = 200
PHOTO_QUOTA_TIERS = ((7, 6), (10, 8), (15, 12), (21, 18), (30, 24))

def _today_cn():
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d')

def _update_practice_cup(user_id):
    """Count today's saved daily-topic rounds and persist each full-cup day once."""
    from datetime import date, timedelta
    today = _today_cn()
    conn = sqlite3.connect(DB_PATH)
    try:
        daily_count = conn.execute(
            "SELECT COUNT(*) FROM records WHERE user_id=? "
            "AND COALESCE(topic, 'daily') IN ('daily', 'coffee', 'lyrics', 'drama', 'news', 'topik', 'custom') "
            "AND date(created_at, '+8 hours')=?", (user_id, today)
        ).fetchone()[0]
        if daily_count >= 10:
            conn.execute('INSERT OR IGNORE INTO practice_cup_days (user_id, practice_date) VALUES (?, ?)',
                         (user_id, today))
            conn.commit()
        dates = [date.fromisoformat(row[0]) for row in conn.execute(
            'SELECT practice_date FROM practice_cup_days WHERE user_id=? ORDER BY practice_date',
            (user_id,)
        ).fetchall()]
    finally:
        conn.close()

    longest = run = 0
    previous = None
    for day in dates:
        run = run + 1 if previous and day - previous == timedelta(days=1) else 1
        longest = max(longest, run)
        previous = day

    current_streak = 0
    if dates and dates[-1] >= date.fromisoformat(today) - timedelta(days=1):
        current_streak = 1
        for idx in range(len(dates) - 1, 0, -1):
            if dates[idx] - dates[idx - 1] != timedelta(days=1):
                break
            current_streak += 1

    unlocked_limit = IMAGE_DAILY_LIMIT
    for days_required, limit in PHOTO_QUOTA_TIERS:
        if longest >= days_required:
            unlocked_limit = max(unlocked_limit, limit)
    next_milestone = next((days for days, _ in PHOTO_QUOTA_TIERS if longest < days), None)
    return {
        'daily_count': min(daily_count, 10),
        'daily_target': 10,
        'current_streak': current_streak,
        'longest_streak': longest,
        'image_limit': unlocked_limit,
        'next_milestone': next_milestone,
    }

def _image_quota(user_id):
    cup = _update_practice_cup(user_id)
    conn = sqlite3.connect(DB_PATH)
    try:
        used = conn.execute('SELECT COUNT(*) FROM image_usage WHERE user_id=? AND usage_date=?',
                            (user_id, _today_cn())).fetchone()[0]
        recent = conn.execute("SELECT COUNT(*) FROM image_usage WHERE user_id=? AND created_at >= datetime('now','-60 seconds')",
                              (user_id,)).fetchone()[0]
    finally:
        conn.close()
    return {'limit': cup['image_limit'], 'used': used,
            'remaining': max(0, cup['image_limit'] - used), 'recent': recent,
            'practice': cup}

def _record_image_usage(user_id):
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute('INSERT INTO image_usage (user_id, usage_date) VALUES (?, ?)', (user_id, _today_cn()))
        conn.commit()
    finally:
        conn.close()

def _public_image_quota(quota):
    public = {key: quota[key] for key in ('limit', 'used', 'remaining')}
    public.update(quota.get('practice') or {})
    return public

@app.route('/api/describe', methods=['POST'])
@login_required
def describe_image():
    if image_scoring is None:
        return jsonify({'error': '照片拉花暂时不可用'}), 503
    user_id = session['user_id']
    consent = (request.form.get('consent') or '').lower() in ('1', 'true', 'on', 'yes')
    if not consent:
        return jsonify({'error': '请先同意图片使用说明'}), 400
    upload = request.files.get('image')
    if upload is None:
        return jsonify({'error': '请选择一张图片'}), 400
    user_text = (request.form.get('user_text') or '').strip()
    if len(user_text) < IMAGE_MIN_TEXT:
        return jsonify({'error': f'请用韩语写至少 {IMAGE_MIN_TEXT} 个字符'}), 400
    if len(user_text) > IMAGE_MAX_TEXT:
        return jsonify({'error': f'描述请控制在 {IMAGE_MAX_TEXT} 个字符以内'}), 400
    if not re.search(r'[가-힣]', user_text):
        return jsonify({'error': '请用韩语描述图片'}), 400
    difficulty = (request.form.get('difficulty') or 'medium').strip()
    if difficulty not in ('easy', 'medium', 'hard'):
        difficulty = 'medium'
    try:
        quota = _image_quota(user_id)
    except sqlite3.Error as exc:
        print(f'照片拉花额度检查失败: {type(exc).__name__}')
        return jsonify({'error': '额度检查失败，请稍后再试'}), 503
    if quota['recent'] >= IMAGE_PER_MINUTE_LIMIT or quota['remaining'] <= 0:
        message = '操作太频繁，请稍后再试' if quota['recent'] >= IMAGE_PER_MINUTE_LIMIT else '今天的照片拉花次数已用完，明天再来吧 ☕'
        return jsonify({'error': message, 'quota': _public_image_quota(quota)}), 429
    image_data = upload.read(IMAGE_MAX_UPLOAD_BYTES + 1)
    if len(image_data) > IMAGE_MAX_UPLOAD_BYTES:
        return jsonify({'error': '图片过大，请选择 5MB 以内的照片'}), 413
    try:
        image_bytes, mime, meta = image_scoring.normalize_image(image_data)
        print(f'照片拉花: 图片校验完成 bytes={len(image_bytes)} size={meta["width"]}x{meta["height"]}')
        result = image_scoring.analyze_image_description(image_bytes, mime, user_text, difficulty)
    except image_scoring.ImageValidationError as exc:
        return jsonify({'error': str(exc)}), 400
    except image_scoring.UnsafeImage:
        return jsonify({'error': '这张图片暂时无法分析，请换一张生活照试试'}), 422
    except image_scoring.FeatureUnavailable as exc:
        print(f'照片拉花不可用: {type(exc).__name__}')
        return jsonify({'error': '照片拉花暂未配置完整，请稍后再试'}), 503
    except image_scoring.ImageScoringError as exc:
        print(f'照片拉花评分失败: {type(exc).__name__}')
        return jsonify({'error': '咖啡师没看清这张图，请稍后再试'}), 502
    try:
        _record_image_usage(user_id)
    except sqlite3.Error as exc:
        print(f'照片拉花额度写入失败: {type(exc).__name__}')
    try:
        result['quota'] = _public_image_quota(_image_quota(user_id))
    except sqlite3.Error:
        result['quota'] = {'limit': quota['limit'], 'used': quota['used'] + 1,
                           'remaining': max(0, quota['remaining'] - 1)}
    return jsonify(result)

# ---- 朗读音频（服务端 TTS 兜底：微信等不支持 Web Speech API 的浏览器用）----
@app.route('/api/tts', methods=['GET', 'POST'])
def tts_audio():
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        raw_text = data.get('text')
        lang = data.get('lang') or 'ko'
    else:
        # GET 是前端主路径：<audio src="/api/tts?text=..."> 直接吃浏览器 HTTP 缓存
        raw_text = request.args.get('text')
        lang = request.args.get('lang') or 'ko'
    text = raw_text.strip() if isinstance(raw_text, str) else ''
    if not text:
        return jsonify({"error": "text 不能为空"}), 400
    if not isinstance(lang, str):
        return jsonify({"error": "不支持的语音类型"}), 400
    voice = tts.LANG_VOICES.get(lang)
    if not voice:
        return jsonify({"error": "不支持的语音类型"}), 400
    if len(text) > tts.MAX_TEXT_LEN:
        return jsonify({"error": f"text 过长（上限 {tts.MAX_TEXT_LEN} 字）"}), 400
    if not tts.is_available():
        return jsonify({"error": "服务端朗读暂不可用"}), 503
    try:
        path = tts.get_audio_path(text, voice=voice)
    except tts.TtsError:
        return jsonify({"error": "语音合成失败，请稍后再试"}), 502
    resp = send_file(path, mimetype='audio/mpeg', conditional=True)
    resp.headers['Cache-Control'] = 'public, max-age=604800'  # 同一句重复朗读不再回服务器
    return resp

# ---- AI 对话 ----
CHAT_SPEECH_MIN_CHARS = 24  # 咖啡师语音块至少约 24 个有效字符再合成，避免半句读成句末语调


@app.route('/api/chat', methods=['POST'])
@login_required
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


@app.route('/api/chat/stream', methods=['POST'])
@login_required
def chat_stream():
    data = request.get_json(silent=True) or {}
    raw_message = data.get('message')
    raw_context = data.get('context') or ''
    history = data.get('history') or []

    if not isinstance(raw_message, str) or not isinstance(raw_context, str):
        return jsonify({"error": "消息格式不正确"}), 400
    if not isinstance(history, list) or any(
            not isinstance(item, dict)
            or item.get('role') not in ('user', 'assistant')
            or not isinstance(item.get('content'), str)
            for item in history):
        return jsonify({"error": "对话历史格式不正确"}), 400

    message = raw_message.strip()
    context = raw_context.strip()
    if not message:
        return jsonify({"error": "消息不能为空"}), 400
    if len(message) > 500:
        return jsonify({"error": "消息过长，请控制在500字以内"}), 400
    if ai_handler.client is None:
        return jsonify({"error": "AI 咖啡师未配置，请稍后再试"}), 503

    def generate():
        has_content = False
        speech_buffer = ''
        try:
            for text in ai_handler.stream_chat_with_barista(
                    message, context_text=context or None, chat_history=history):
                has_content = True
                speech_buffer += text
                yield 'data: ' + json.dumps(
                    {"type": "delta", "text": text}, ensure_ascii=False) + '\n\n'
                speech_chunks, speech_buffer = extract_prosodic_chunks(
                    speech_buffer, min_chars=CHAT_SPEECH_MIN_CHARS)
                for chunk in speech_chunks:
                    yield 'data: ' + json.dumps({
                        "type": "speech",
                        **chunk,
                    }, ensure_ascii=False) + '\n\n'
            if has_content:
                speech_chunks, speech_buffer = extract_prosodic_chunks(
                    speech_buffer, final=True, min_chars=CHAT_SPEECH_MIN_CHARS)
                for chunk in speech_chunks:
                    yield 'data: ' + json.dumps({
                        "type": "speech",
                        **chunk,
                    }, ensure_ascii=False) + '\n\n'
                yield 'data: {"type":"done"}\n\n'
            else:
                yield 'data: ' + json.dumps({
                    "type": "error",
                    "message": "咖啡师没有生成回复，请换个说法再试 ☕"
                }, ensure_ascii=False) + '\n\n'
        except Exception as exc:
            print(f"流式对话失败: {type(exc).__name__}")
            yield 'data: ' + json.dumps({
                "type": "error",
                "message": "咖啡师暂时不在线，请稍后再试 ☕"
            }, ensure_ascii=False) + '\n\n'

    response = Response(generate(), mimetype='text/event-stream')
    response.headers['Cache-Control'] = 'no-cache'
    response.headers['X-Accel-Buffering'] = 'no'
    return response


# ---- AI纠错 ----
@app.route('/api/analyze', methods=['POST'])
@login_required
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
        cursor.execute("SELECT *, datetime(created_at, '+8 hours') AS created_at_beijing "
                       "FROM records WHERE user_id = ? ORDER BY created_at DESC", (user_id,))
        rows = cursor.fetchall()
        conn.close()
        records = []
        for row in rows:
            record = dict(row)
            record['created_at'] = record.pop('created_at_beijing')
            records.append(record)
        return jsonify(records)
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
            return jsonify({"best_accuracy": row[0], "best_speed_at_100": row[1], "practice_days": json.loads(row[2]),
                            "cup": _update_practice_cup(user_id)})
        return jsonify({"best_accuracy": 0, "best_speed_at_100": 0, "practice_days": [],
                        "cup": _update_practice_cup(user_id)})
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
