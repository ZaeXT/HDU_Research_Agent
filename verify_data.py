import json
from pymilvus import connections, Collection
from openai import OpenAI

# ================= 配置 =================
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la"  # 你的 Key
BASE_URL = "https://api.gptgod.online/v1"

# 1. 连接与加载
connections.connect("default", host="localhost", port="19530")
collection = Collection("school_knowledge_full")
collection.load()

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

def search_milvus(query_text):
    # --- 修复点 1：强制指定 1536 维度 ---
    try:
        resp = client.embeddings.create(
            input=query_text, 
            model="text-embedding-3-large",
            dimensions=1536  # <--- 必须加这个！否则向量空间对不上
        )
        query_vec = resp.data[0].embedding
    except Exception as e:
        print(f"Embedding 失败: {e}")
        return []

    # --- 修复点 2：增加 Top-K 到 10 ---
    # 既然文档很长，多拿一点片段，反正 GPT-4o 窗口很大
    search_params = {"metric_type": "COSINE", "params": {"ef": 128}}
    
    results = collection.search(
        data=[query_vec], 
        anns_field="embedding", 
        param=search_params, 
        limit=10,  # <--- 增加检索数量
        output_fields=["title", "content", "url"]
    )
    
    return results[0]

def chat(user_query):
    print(f"\n🔍 正在检索: {user_query} ...")
    hits = search_milvus(user_query)
    
    if not hits:
        print("⚠️ 未检索到任何数据")
        return "抱歉，知识库中没有相关信息。"

    # --- 调试打印：看看检索到了什么 ---
    print(f"✅ 检索到 {len(hits)} 条资料，相似度 Top 3:")
    for i, hit in enumerate(hits[:3]):
        print(f"   [{hit.distance:.4f}] {hit.entity.get('title')} - {hit.entity.get('content')[:20]}...")

    # 组装上下文
    context_str = ""
    for hit in hits:
        context_str += f"来源：《{hit.entity.get('title')}》\n内容：{hit.entity.get('content')}\n\n"

    system_prompt = """
    你是一个基于校内知识库的科研助手。
    请忽略你已有的通用知识，**仅根据下面的【参考资料】**回答问题。
    如果资料里有具体的规定（如字数、篇数、时间），请务必精确引用。
    """

    completion = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"【参考资料】\n{context_str}\n\n【用户问题】\n{user_query}"}
        ],
        temperature=0.1 # 降低创造性，强迫它读材料
    )
    
    return completion.choices[0].message.content

if __name__ == "__main__":
    # 问题越具体，检索越准
    # q = "硕士研究生开题报告有什么具体要求？比如文献数量？" 
    q = "请告诉硕士研究生开题报告相关的信息"
    print("\n" + "="*50)
    print("🤖 AI 回答:\n", chat(q))
