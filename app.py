import os
import sqlite3
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

@app.route("/")
def index():
    return send_from_directory(BASE_DIR, "ah-ah.html")

@app.route("/<path:path>")
def static_files(path):
    return send_from_directory(BASE_DIR, path)

# 尝试导入同学C写好的AI处理脚本
try:
    import ai_handler
except ImportError:
    print("⚠️ 警告: 未找到 ai_handler.py 文件。部分AI功能将无法运行，但服务器仍可启动。")

# 1. 初始化 Flask 应用
app = Flask(__name__)
# 开启跨域资源共享 (CORS)。因为前端(Live Server)和后端(Flask)端口不同，必须开启这个，B同学的代码才能连上你。
CORS(app)

# 2. 初始化 SQLite 数据库 (建立“记忆仓库”)
def init_db():
    # 连接到数据库文件 (如果没有则会自动创建 data.db)
    conn = sqlite3.connect('data.db')
    cursor = conn.cursor()
    # 创建一张名为 records 的表，用来存打字成绩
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
    print("✅ 数据库初始化完成: data.db 准备就绪")

# 3. 路由设计 (Routing) - 告诉 Flask 收到什么请求时执行什么代码

# 【第一步建议测试路线】 Hello World 页面
# @app.route('/', methods=['GET'])
# def hello_world():
    #return jsonify({"message": "Hello World! 后端服务器运行正常！"})

# 【接口1：保存成绩】 Sprint 1 核心目标：接收B同学发来的JSON数据并存入数据库
@app.route('/api/save', methods=['POST'])
def save_record():
    # 获取前端发来的 JSON 数据
    data = request.json
    
    # 本周 KPI: 在控制台打印前端发来的数据
    print("====== 收到前端发来的打字记录 ======")
    print(data)
    print("====================================")

    # 提取数据
    wpm = data.get('wpm', 0)
    accuracy = data.get('accuracy', 0)
    time_spent = data.get('time_spent', "00:00")

    # 存入数据库
    try:
        conn = sqlite3.connect('data.db')
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO records (wpm, accuracy, time_spent) VALUES (?, ?, ?)",
            (wpm, accuracy, time_spent)
        )
        conn.commit()
        conn.close()
        return jsonify({"status": "success", "message": "成绩已成功存入数据库！"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

# 【接口2：生成素材】 对接前端的“开始特调”按钮，调用C同学的代码
@app.route('/api/generate', methods=['POST'])
def generate_text():
    data = request.json
    topic = data.get('topic', 'daily')
    difficulty = data.get('difficulty', 'medium')
    length = data.get('length', 'short')
    
    try:
        # 调用 C 同学的 AI 函数
        result = ai_handler.get_korean_typing_content(difficulty, topic, length)
        return jsonify(result)
    except Exception as e:
        print(f"生成文本时出错: {e}")
        return jsonify({"error": "AI生成失败"}), 500

# 【接口3：AI纠错分析】 对接前端打字结束后的深度评价
@app.route('/api/analyze', methods=['POST'])
def analyze_error():
    data = request.json
    target = data.get('target', '')
    user_input = data.get('user_input', '')
    
    try:
        # 调用 C 同学的 AI 函数
        result = ai_handler.analyze_typing_error(target, user_input)
        return jsonify(result)
    except Exception as e:
        print(f"分析错误时出错: {e}")
        return jsonify({"error": "分析失败"}), 500
    
# 必须有这个路由，浏览器才能看到数据
@app.route('/api/history', methods=['GET'])
def get_history():
    try:
        conn = sqlite3.connect('data.db')
        conn.row_factory = sqlite3.Row # 这行很重要，决定了能不能显示成 JSON
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM records ORDER BY created_at DESC")
        rows = cursor.fetchall()
        data_list = [dict(row) for row in rows] # 转换成列表
        conn.close()
        return jsonify(data_list)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 4. 启动服务器
if __name__ == '__main__':
    # 每次启动时确保数据库存在
    init_db()
    # 运行在 5000 端口，开启 debug 模式方便修改代码后自动重启
    print("🚀 Flask 服务器正在启动... 请确保前端请求的地址是 http://127.0.0.1:5000")
    app.run(debug=True, port=5000)