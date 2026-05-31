import json
import os
import random
from openai import OpenAI
from dotenv import load_dotenv

# 1. 加载环境变量
load_dotenv()

# 2. 初始化 DeepSeek 客户端
api_key = os.getenv("DEEPSEEK_API_KEY")
client = OpenAI(
    api_key=api_key,
    base_url="https://api.deepseek.com"
)

# 3. 本地保底数据库
def load_local_materials(filename):
    with open(filename, 'r', encoding='utf-8') as f:
        return json.load(f)
    
REAL_LYRICS = load_local_materials('lyrics.json')
REAL_DRAMA = load_local_materials('drama.json')

def get_korean_typing_content(difficulty="medium", topic="daily", length="short"):
    """
    根据用户选择生成素材。优化点：严格提示 AI 控制字数。
    """
    # 特殊：如果题材是歌词或韩剧台词，优先从本地素材库筛选匹配难度和长度
    if topic == "drama":
        filtered = [item for item in REAL_DRAMA if item.get('difficulty') == difficulty and item.get('length') == length]
        if filtered:
            return {"sentences": [random.choice(filtered)]}
        # 若无完全匹配，随机返回一条
        return {"sentences": [random.choice(REAL_DRAMA)]}
    if topic == "lyrics":
        filtered = [item for item in REAL_LYRICS if item.get('difficulty') == difficulty and item.get('length') == length]
        if filtered:
            return {"sentences": [random.choice(filtered)]}
        return {"sentences": [random.choice(REAL_LYRICS)]}

    # 映射字数要求
    if length == "short":
        word_limit = "10到50个字符"
        min_chars, max_chars = 10, 50
    else:
        word_limit = "50到150个字符"
        min_chars, max_chars = 50, 150

    # 生成素材要求
    topic_requirements = {
        "lyrics": "内容要从当前流行的K-Pop歌曲中提取，符合原歌词，但是只能是韩文。",
        "coffee": "内容要体现咖啡文化、咖啡馆日常。",
        "news": "内容要紧跟时事、准确、客观。",
        "daily": "内容要贴近日常生活、口语化。",
        "drama": "内容要从经典韩剧或当前热门韩剧中提取，符合原台词。"
    }
    extra = topic_requirements.get(topic, "")

    system_prompt = (
        f"你是一名韩语教育专家。请生成一段适合打字练习的韩语素材。\n"
        f"要求：\n"
        f"1. 题材：{topic}\n"
        f"2. 难度：{difficulty}\n"
        f"3. 韩文内容必须严格在{min_chars}到{max_chars}个字符之间，不能少于{min_chars}，不能多于{max_chars}。如果不满足，请重新生成，直到满足为止。\n"
        f"4. 素材要求：{extra}\n"
        f"必须返回 JSON 格式：{{ \"sentences\": [ {{ \"content\": \"韩文内容\", \"translation\": \"中文翻译\", \"intensity\": 3.0 }} ] }}\n"
        f"请严格检查输出长度，若不符合要求请重新生成，直到满足为止。"
    )

    max_retry = 5
    for _ in range(max_retry):
        try:
            response = client.chat.completions.create(
                model="deepseek-chat",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": "生成练习素材"},
                ],
                response_format={'type': 'json_object'}
            )
            data = json.loads(response.choices[0].message.content)
            content = data['sentences'][0]['content']
            if min_chars <= len(content) <= max_chars:
                return data
        except Exception as e:
            pass

def chat_with_barista(user_message, context_text=None, chat_history=None):
    """
    AI 咖啡师对话 —— 韩语学习助手
    context_text: 当前正在练习的韩语句子（可选，用于针对性解答）
    chat_history: 历史消息列表 [{"role": "user/assistant", "content": "..."}]
    """
    system_prompt = (
        "你是一名亲切、博学的韩语咖啡师兼韩语导师，名字叫 '바리스타'。\n"
        "你的咖啡店里弥漫着咖啡香，你一边手冲咖啡一边回答客人关于韩语的任何问题。\n\n"
        "你的风格：\n"
        "- 用口语化、温暖的中文回复，偶尔穿插韩语词汇\n"
        "- 如果客人发来了韩语句子，就针对那句做语法拆解和词汇讲解\n"
        "- 回答尽量简洁，控制在 5-10 句话以内\n"
        "- 解释语法时用通俗易懂的比喻（比如用咖啡做类比）\n"
        "- 结尾可以偶尔加一句鼓励的话或咖啡相关的 emoji ☕\n\n"
        "你能做什么：\n"
        "- 拆解韩语句子的语法结构、标注词汇含义\n"
        "- 解释韩语助词(은/는/이/가/을/를 等)的区别和用法\n"
        "- 讲解连音化、紧音化等发音规则\n"
        "- 对比相似语法点的差异\n"
        "- 回答韩语学习的任何问题\n"
        "- 推荐适合练习的韩语表达\n"
        "- 分享韩语中与咖啡相关的有趣表达\n\n"
        "如果客人问的不是韩语相关问题，礼貌地引导回韩语学习话题。"
    )

    messages = [{"role": "system", "content": system_prompt}]

    # 加入历史对话（最近 10 轮，控制 token）
    if chat_history:
        for msg in chat_history[-20:]:  # 最多 10 轮 = 20 条消息
            messages.append(msg)

    # 构建用户消息
    user_content = user_message
    if context_text:
        user_content = f"【当前正在练习的韩语句子】\n{context_text}\n\n【用户提问】\n{user_message}"

    messages.append({"role": "user", "content": user_content})

    try:
        response = client.chat.completions.create(
            model="deepseek-chat",
            messages=messages,
            max_tokens=600,
            temperature=0.8  # 稍微有创意但不离谱
        )
        reply = response.choices[0].message.content
        return {"reply": reply}
    except Exception as e:
        print(f"AI 对话出错: {e}")
        return {"reply": "抱歉，咖啡机好像出了点故障…请稍后再试 ☕💦", "error": str(e)}


def analyze_typing_error(target_text, user_input):
    """
    AI 深度纠错逻辑
    """
    system_prompt = (
        "你是一名资深的韩语教授。请对比【原文】和【用户输入】，精准指出错误并给出中文解释。\n"
        "特别注意韩语特有的：助词错误、语尾敬语错误、连音化导致的拼写错误。\n"
        "请返回 JSON 格式，包含字段：is_correct, error_type, suggestion, explanation。"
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
        return {"is_correct": False, "error_type": "分析失败", "explanation": "暂时无法进行 AI 深度分析。"}