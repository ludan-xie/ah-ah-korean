import json
import os
from openai import OpenAI
from dotenv import load_dotenv

# 加载当前目录下的 .env 文件
load_dotenv()

# 1. 初始化客户端
# 使用 os.getenv 安全地从环境变量中读取 API Key
# 这样即使你分享代码，只要不分享 .env 文件，你的 Key 就是安全的
api_key = os.getenv("DEEPSEEK_API_KEY")

client = OpenAI(
    api_key=api_key,
    base_url="https://api.deepseek.com"
)

def get_korean_typing_content(difficulty="medium"):
    """
    根据难度从 AI 获取韩语打字素材
    difficulty: "easy" (短句), "medium" (日常对话), "hard" (文学或专业术语)
    """
    
    if not api_key:
        print("错误：未找到 API Key。请检查 .env 文件设置。")
        return None

    # 2. 编写针对项目的 System Prompt (系统指令)
    # 这里的设定直接关系到立项书里的“咖啡浓度”概念
    system_prompt = (
        #Role
        "你是一名专业的韩语老师，风格像亲切的咖啡师。"
        
        #Task
        "你的任务是为韩语打字网站“아아”提供练习素材。"

        # Constraints
        "请根据要求的难度，提供3个韩语句子。要求：\n"
        "1. 严格以 JSON 格式输出，不要有任何多余的解释文字。"
        "2. 必须包含韩文原文和中文翻译。\n"
        "3. 必须给出每个句子的‘浓度’（即难度分数，1.0-5.0）。\n"
        "4. 根据用户要求的浓度（Easy/Medium/Hard）调整句子长度和语法复杂度。"
        "5. 融入韩国咖啡文化、影视台词或日常韩语。"    
    )
    
    user_prompt = f"请提供 3 个难度为 {difficulty} 的韩语练习句子。"

    try:
        # 3. 调用 API
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={'type': 'json_object'}, # 强制返回 JSON 格式
            stream=False
        )
        
        # 4. 解析结果
        result_text = response.choices[0].message.content
        return json.loads(result_text)

    except Exception as e:
        print(f"调用失败: {e}")
        return None

# --- 测试代码 ---
if __name__ == "__main__":
    print("正在连接 DeepSeek 获取‘今日特调’内容...")
    data = get_korean_typing_content("medium")
    if data:
        print("获取成功！格式如下：")
        print(json.dumps(data, indent=4, ensure_ascii=False))