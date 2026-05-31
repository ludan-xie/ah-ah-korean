import os
import json
import sqlite3
from flask import Flask, request, jsonify, send_from_directory, session
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", os.urandom(24).hex())
CORS(app, supports_credentials=True)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

@app.route("/")
def index():
    return send_from_directory(BASE_DIR, "ah-ah.html")

@app.route("/<path:path>")
def static_files(path):
    return send_from_directory(BASE_DIR, path)

try:
    import ai_handler
except ImportError:
    print("⚠️ 警告: 未找到 ai_handler.py 文件。部分AI功能将无法运行，但服务器仍可启动。")

def init_db():
    conn = sqlite3.connect('data.db')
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
            practice_days TEXT DEFAULT '[]',
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            wpm INTEGER,
            accuracy INTEGER,
            time_spent TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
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
    conn = sqlite3.connect('data.db')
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
    return jsonify({"status": "success", "username": username})

# ---- 登录 ----
@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    username = (data.get('username') or '').strip()
    password = (data.get('password') or '').strip()
    if not username or not password:
        return jsonify({"error": "用户名和密码不能为空"}), 400
    conn = sqlite3.connect('data.db')
    cursor = conn.cursor()
    cursor.execute("SELECT id, password_hash FROM users WHERE username = ?", (username,))
    row = cursor.fetchone()
    conn.close()
    if not row or not check_password_hash(row[1], password):
        return jsonify({"error": "用户名或密码错误"}), 401
    session['user_id'] = row[0]
    session['username'] = username
    return jsonify({"status": "success", "username": username})

# ---- 登出 ----
@app.route('/api/logout', methods=['POST'])
def logout():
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
    user_id = session['user_id']
    try:
        conn = sqlite3.connect('data.db')
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO records (user_id, wpm, accuracy, time_spent) VALUES (?, ?, ?, ?)",
            (user_id, wpm, accuracy, time_spent)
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
    try:
        result = ai_handler.get_korean_typing_content(difficulty, topic, length)
        return jsonify(result)
    except Exception as e:
        print(f"生成文本时出错: {e}")
        return jsonify({"error": "AI生成失败"}), 500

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
        conn = sqlite3.connect('data.db')
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM records WHERE user_id = ? ORDER BY created_at DESC", (user_id,))
        rows = cursor.fetchall()
        conn.close()
        return jsonify([dict(row) for row in rows])
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ---- 获取进度 ----
@app.route('/api/progress', methods=['GET'])
@login_required
def get_progress():
    user_id = session['user_id']
    try:
        conn = sqlite3.connect('data.db')
        cursor = conn.cursor()
        cursor.execute("SELECT best_accuracy, practice_days FROM user_progress WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        conn.close()
        if row:
            return jsonify({"best_accuracy": row[0], "practice_days": json.loads(row[1])})
        return jsonify({"best_accuracy": 0, "practice_days": []})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# ---- 保存进度 ----
@app.route('/api/progress', methods=['POST'])
@login_required
def save_progress():
    user_id = session['user_id']
    data = request.json
    best_accuracy = data.get('best_accuracy', 0)
    practice_days = json.dumps(data.get('practice_days', []))
    try:
        conn = sqlite3.connect('data.db')
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO user_progress (user_id, best_accuracy, practice_days) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET best_accuracy=excluded.best_accuracy, practice_days=excluded.practice_days",
            (user_id, best_accuracy, practice_days)
        )
        conn.commit()
        conn.close()
        return jsonify({"status": "success"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    init_db()
    print("🚀 Flask 服务器正在启动... http://127.0.0.1:5000")
    app.run(debug=True, port=5000)
