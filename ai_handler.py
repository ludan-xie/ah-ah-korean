import json
import os
import random
from openai import OpenAI
from dotenv import load_dotenv

# 1. 加载环境变量 (确保本地文件夹中有 .env 文件且包含 API KEY)
load_dotenv()

# 2. 初始化 DeepSeek 客户端
api_key = os.getenv("DEEPSEEK_API_KEY")
client = OpenAI(
    api_key=api_key,
    base_url="https://api.deepseek.com"
)

# 3. 本地保底数据库 (当 API 无法连接或余额不足时，根据题材随机返回)
# 这一部分也展示了项目对“题材”的预设分类
LOCAL_FALLBACK_DATA = {
    "lyrics": [
        {"content": "보고 싶다 이렇게 말하니까 더 보고 싶다", "translation": "说出想你，反而更想你。", "intensity": 3.0}
    ],
    "coffee": [
        {"content": "아이스 아메리카노 한 잔 주세요.", "translation": "请给我一杯冰美式。", "intensity": 2.0}
    ],
    "news": [
        {"content": "최근 인공지능 기술이 급격히 발전하고 있습니다.", "translation": "最近人工智能技术正在飞速发展。", "intensity": 4.5}
    ],
    "daily": [
        {"content": "오늘 날씨가 정말 좋네요.", "translation": "今天天气真好。", "intensity": 1.5}
    ]
}

def get_korean_typing_content(difficulty="medium", topic="daily", length="short"):
    """
    根据用户选择的题材、长度、难度生成韩语练习语句。
    :param difficulty: 难度等级 (easy: 1.0-2.0, medium: 2.1-3.5, hard: 3.6-5.0)
    :param topic: 题材选择 (lyrics: 歌词, drama: 韩剧台词, coffee: 咖啡文化, news: 时事新闻, daily: 日常生活)
    :param length: 长度控制 (short: 15字以内短句, long: 30字以上长句)
    """
    
    # 构建精准的 Prompt 系统提示词
    system_prompt = (
        "你是一名专业的韩语老师。请根据用户要求的【难度】、【题材】和【长度】提供3个不同的韩语练习句子。\n"
        "要求：\n"
        "1. 严格匹配难度系数(intensity)：easy(1.0-2.0), medium(2.1-3.5), hard(3.6-5.0)。\n"
        "2. 严格匹配长度：short(短句), long(包含从句或多个分句的长句)。\n"
        "3. 题材必须符合用户选择：如'lyrics'必须是真实感或风格化的歌词。\n"
        "4. 必须返回纯 JSON 格式，不得包含任何额外说明文字。\n"
        "JSON 格式范例：{\"sentences\": [{\"content\": \"...\", \"translation\": \"...\", \"intensity\": 2.5}]}"
    )
    
    user_prompt = f"请生成难度为: {difficulty}, 题材为: {topic}, 长度为: {length} 的韩语素材。"
    
    try:
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={'type': 'json_object'}
        )
        return json.loads(response.choices[0].message.content)
    except Exception as e:
        print(f"API 调用受限，已自动切换至本地保底数据。错误详情: {e}")
        # 降级逻辑：尝试匹配题材，匹配不到则返回日常题材
        fallback_list = LOCAL_FALLBACK_DATA.get(topic, LOCAL_FALLBACK_DATA["daily"])
        return {"sentences": fallback_list}

def analyze_typing_error(target_text, user_input):
    """
    智能语法纠错分析：对比原文和用户输入，识别韩语特有错误。
    """
    if target_text == user_input:
        return {"is_correct": True, "error_type": "None", "explanation": "完美匹配，韩语水平很棒！"}

    system_prompt = (
        "你是一名资深的韩语教授。请对比【原文】和【用户输入】，精准指出错误并给出中文解释。\n"
        "特别注意韩语特有的：助词错误(은/는 vs 이/가)、语尾敬语错误、连音化导致的拼写错误。\n"
        "请返回 JSON 格式，包含字段：is_correct(false), error_type(错误类型), suggestion(正确写法), explanation(中文解释)。"
    )
    
    user_prompt = f"原文：{target_text}\n用户输入：{user_input}"
    
    try:
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={'type': 'json_object'}
        )
        return json.loads(response.choices[0].message.content)
    except Exception as e:
        return {
            "is_correct": False, 
            "error_type": "分析失败", 
            "explanation": "暂时无法进行 AI 深度分析，请手动检查拼写。"
        }

if __name__ == "__main__":
    # --- 开发者自测逻辑 ---
    print("=== [测试1] 自定义题材生成 (歌词/长句/中等难度) ===")
    test_data = get_korean_typing_content(difficulty="medium", topic="lyrics", length="long")
    print(json.dumps(test_data, indent=4, ensure_ascii=False))

    print("\n=== [测试2] 智能语法纠错分析 (模拟助词错误) ===")
    # 原文使用 저는 (添意助词)，输入错用 저가 (主格助词)
    correct_text = "저는 한국어를 공부합니다."
    wrong_input = "저가 한국어를 공부합니다."
    
    err_result = analyze_typing_error(correct_text, wrong_input)
    print(f"检测到错误: {err_result.get('error_type')}")
    print(f"专家解释: {err_result.get('explanation')}")