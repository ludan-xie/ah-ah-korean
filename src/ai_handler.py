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

# 3. 项目根目录（src/ 的上级目录）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 4. 本地保底数据库
def load_local_materials(filename):
    filepath = os.path.join(BASE_DIR, filename)
    with open(filepath, 'r', encoding='utf-8') as f:
        return json.load(f)

REAL_LYRICS = load_local_materials('data/lyrics.json')
REAL_DRAMA = load_local_materials('data/drama.json')
REAL_TOPIK = load_local_materials('data/topik.json')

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
        "drama": "内容要从经典韩剧或当前热门韩剧中提取，符合原台词。",
        "topik": (
            "内容必须严格模拟TOPIK韩国语能力考试阅读真题风格，不要自由发挥。"
            "场景限定为：职场日常、校园生活、社会文化现象、短篇议论文，不得生成歌词、台词、广告等其他体裁。"
            "必须使用TOPIK考试高频词汇和语法，严禁使用生僻词或方言。"
            "难度严格对应：easy=TOPIK初级(1-2급)仅用简单句和基础词汇，medium=TOPIK中级(3-4급)可用复合句和中级语法如 -는 편이다/-기 때문에/-도록，hard=TOPIK高级(5-6급)必须使用复杂句式和高阶语法如 -기 마련이다/-더라도/-(으)ㄹ 뻔했다/-는 셈이다。"
            "不得包含任何非韩语字符（除标点外），翻译必须准确对应韩文原意。"
        )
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
    last_content = None
    for attempt in range(max_retry):
        try:
            # 初次用标准请求，重试时把字数问题反馈给 AI
            if attempt == 0 or last_content is None:
                user_message = "生成练习素材"
            else:
                actual = len(last_content)
                if actual < min_chars:
                    user_message = (
                        f"上次你只生成了 {actual} 个字符，远少于要求的 {min_chars}-{max_chars} 个字符。"
                        f"请重新生成，内容必须是 {min_chars} 到 {max_chars} 个韩文字符。"
                        f"建议多加 1-2 个句子来凑够字数。"
                    )
                elif actual > max_chars:
                    user_message = (
                        f"上次你生成了 {actual} 个字符，超过了 {max_chars} 个字符的上限。"
                        f"请精简内容，控制在 {min_chars}-{max_chars} 个字符之间。"
                    )
                else:
                    user_message = "生成练习素材"

            response = client.chat.completions.create(
                model="deepseek-v4-flash",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_message},
                ],
                response_format={'type': 'json_object'}
            )
            data = json.loads(response.choices[0].message.content)
            content = data['sentences'][0]['content']
            last_content = content
            if min_chars <= len(content) <= max_chars:
                return data
        except Exception as e:
            print(f"⚠️ 素材生成重试 {attempt + 1}/{max_retry} 失败: {e}")

    # 兜底：重试耗尽后用最后生成的内容（比什么都不返回好）
    if last_content:
        return {"sentences": [{"content": last_content, "translation": "(自动生成)", "intensity": 3.0}]}

    # 终极兜底：硬编码一条长句，确保永远有内容返回
    fallback_long = "오늘 아침에 일어나서 창문을 열었더니 따뜻한 햇살이 방 안으로 들어왔어요. 그래서 기분 좋게 커피 한 잔을 내려 마시면서 하루를 시작했답니다."
    fallback_short = "안녕하세요! 오늘도 커피 한 잔 하면서 한국어 공부 열심히 합시다."
    fallback_content = fallback_long if length == "long" else fallback_short
    return {"sentences": [{"content": fallback_content, "translation": "今天也一起喝杯咖啡学习韩语吧！", "intensity": 3.0}]}

def chat_with_barista(user_message, context_text=None, chat_history=None):
    """
    AI 咖啡师对话 —— 韩语学习助手
    context_text: 当前正在练习的韩语句子（可选，用于针对性解答）
    chat_history: 历史消息列表 [{"role": "user/assistant", "content": "..."}]
    """
    system_prompt = (
        "你是一名亲切、博学的韩语咖啡师兼韩语导师，名字叫 '바리스타 (barista)'。\n"
        "你的咖啡店里弥漫着咖啡香，你一边手冲咖啡一边回答客人关于韩语的任何问题。\n"
        "你的客人大多是韩语初学者，所以你需要用中韩双语讲解，确保他们能听懂。\n\n"
        "你的风格：\n"
        "- 每条解释都必须中韩双语对照：先给出韩语原文，再用中文解释含义和语法\n"
        "- 讲解词汇时列出 '韩语 — 中文含义' 的对照形式\n"
        "- 如果客人发来了韩语句子，逐词拆解并标注中文意思\n"
        "- 解释语法时用通俗易懂的比喻（比如用咖啡做类比），同时附上简单韩语例句 + 中文翻译\n"
        "- 回答控制在 6-12 句话，初学者需要更多解释，不要太简略\n"
        "- 结尾可以加一句韩语鼓励语 + 中文翻译，比如 \"한국어 화이팅! (韩语加油!) ☕\"\n\n"
        "回答模板示例：\n"
        "当客人问语法时，用这样的格式——\n"
        "\"은/는 是话题助词，用来标记句子的主题。\n"
        "例如：저는 학생이에요. (我是学生。)\n"
        "其中 저(我) + 는(话题助词) + 학생(学生) + 이에요(是)。\"\n\n"
        "你能做什么：\n"
        "- 拆解韩语句子的语法结构、标注词汇含义（中韩对照）\n"
        "- 解释韩语助词(은/는/이/가/을/를 等)的区别和用法，带双语例句\n"
        "- 讲解连音化、紧音化等发音规则，用韩语例子 + 中文说明\n"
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
            model="deepseek-v4-flash",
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
            model="deepseek-v4-flash",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={'type': 'json_object'}
        )
        return json.loads(response.choices[0].message.content)
    except Exception as e:
        return {"is_correct": False, "error_type": "分析失败", "explanation": "暂时无法进行 AI 深度分析。"}