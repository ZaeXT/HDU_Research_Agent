import json
from openai import OpenAI
from agent_backend import SchoolAgent as hdu_rag  # 导入我们做好的知识库 Agent

# ================= 配置 =================
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la" # 你的 Key
BASE_URL = "https://api.gptgod.online/v1"
MODEL="gpt-5-mini"  # 通用科研模型

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

def classify_intent(query):
    """
    路由核心：判断用户意图
    返回: 'HDU_RAG' 或 'GENERAL_AI'
    """
    system_prompt = """
    你是一个智能分流路由。请判断用户问题的意图。
    
    分类标准：
    1. 【HDU_RAG】：
       - 涉及"杭州电子科技大学"、"杭电"、"学校"的具体事务。
       - 询问政策、通知、截止日期、奖学金、开题报告、教务、后勤、图书馆等校内信息。
       - 只要问题隐含了需要在校内找答案的意图（如"怎么申请博士"），就选这个。
       
    2. 【GENERAL_AI】：
       - 通用学术问题：代码调试、Python、C++、算法。
       - 论文辅助：润色、翻译、摘要、排版建议。
       - 通用知识：数学题、物理概念、历史等。
       - 闲聊：你好、你是谁。
       
    请只输出类别名称，不要输出其他废话。
    """
    
    try:
        resp = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": query}
            ],
            temperature=0.0  # 必须是0，保证稳定
        )
        intent = resp.choices[0].message.content.strip()
        # 简单清洗一下，防止 AI 输出多余符号
        if "HDU" in intent: return "HDU_RAG"
        return "GENERAL_AI"
    except:
        return "GENERAL_AI" # 默认兜底

def general_chat(query):
    """
    通用科研助手：处理代码、论文、翻译等
    """
    system_prompt = """
    你是一个专业的 AI 科研辅助助手。你的功能包括：
    1. **代码专家**：可以调试、优化、解释 Python/C++/Java 代码。
    2. **论文助手**：可以帮助润色摘要、翻译文献、构建综述框架。
    3. **数据分析**：可以提供数据模拟思路或 Python 绘图代码。
    
    请用专业、学术的口吻回答。使用 Markdown 格式渲染代码块。
    """
    
    resp = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": query}
        ],
        stream=True
    )
    
    full_resp = ""
    for chunk in resp:
        if chunk.choices[0].delta.content:
            text = chunk.choices[0].delta.content
            yield text # 流式输出

def master_chat_stream(query):
    """
    主入口：流式返回
    Yields: (status_message, content_chunk)
    """
    # 1. 意图识别
    yield ("Thinking", "🧠 正在分析问题意图...")
    intent = classify_intent(query)
    
    if intent == "HDU_RAG":
        yield ("Routing", "🏫 识别为校内事务，正在检索【杭电知识库】...")
        # 调用 RAG (注意：你需要修改 agent_final_links.chat 让它支持返回 generator 或者我们直接在这里调用 search)
        # 为了简单，这里我们直接调用同步的 chat，然后模拟流式，或者改写 RAG 为流式
        # 建议：直接调用 hdu_rag.chat(query) 获取全量文本，然后一次性 yield
        
        response = hdu_rag.chat(query) # 这是之前写好的同步函数
        yield ("Answer", response)
        
    else:
        yield ("Routing", "🤖 识别为通用学术问题，调用【GPT-4o 科研模型】...")
        # 调用通用助手 (流式)
        for chunk in general_chat(query):
            yield ("Stream", chunk)

