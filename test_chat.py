import os
import time
import datetime
from pymilvus import connections, Collection
from openai import OpenAI

# ================= 配置区 =================
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la"  # 替换你的 Key
BASE_URL = "https://api.gptgod.online/v1"
COLLECTION_NAME = "school_knowledge_lite"

# 1. 连接 Milvus
try:
    connections.connect("default", host="localhost", port="19530")
    collection = Collection(COLLECTION_NAME)
    collection.load()
    print("✅ 知识库加载成功！")
except Exception as e:
    print(f"❌ 连接失败: {e}")
    exit()

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

# 2. 读取本地文件工具
def read_local_file(rel_path, max_chars=6000):
    candidates = [
        rel_path,
        f"hdu_kb/{rel_path}",
        rel_path.replace("hdu_kb/", ""),
        os.path.normpath(rel_path)
    ]
    target_path = None
    for p in candidates:
        if os.path.exists(p):
            target_path = p
            break
            
    if not target_path: return None

    try:
        with open(target_path, 'r', encoding='utf-8') as f:
            content = f.read()
            if len(content) > max_chars:
                return content[:max_chars] + "\n...(后文截断)..."
            return content
    except:
        return None

# 3. 完整的检索函数
def search(query, top_k=3):
    print(f"🔍 检索中: {query} ...")
    
    # --- A. 获取向量 (使用 text-embedding-3-small) ---
    try:
        resp = client.embeddings.create(
            input=query, 
            model="text-embedding-3-small" 
        )
        vec = resp.data[0].embedding
    except Exception as e:
        print(f"Embedding Error: {e}")
        return ""

    # --- B. Milvus 搜索 (定义 hits) ---
    results = collection.search(
        data=[vec], 
        anns_field="embedding", 
        param={"metric_type": "COSINE", "params": {"ef": 64}}, 
        limit=top_k, 
        output_fields=["title", "source_path", "url", "metadata_json"]
    )
    
    hits = results[0] # <--- 这里定义了 hits
    
    # --- C. 组装上下文 ---
    context_parts = []
    for i, hit in enumerate(hits):
        info = hit.entity
        path = info.get('source_path')
        title = info.get('title')
        
        # 优先从 metadata 里拿 URL
        meta = info.get('metadata_json') or {}
        url = meta.get('url') or info.get('url') or "无链接"
        
        # 格式化时间标签
        tags = []
        if meta.get('is_expired'): tags.append("已过期")
        if meta.get('deadline'): tags.append(f"截止:{meta.get('deadline')}")
        tag_str = f"({', '.join(tags)})" if tags else ""

        # 读取文件
        file_content = read_local_file(path)
        
        if file_content:
            part = f"""
【资料ID】：[{i+1}]
【标题】：{title} {tag_str}
【链接】：{url}
【正文片段】：
{file_content}
"""
            context_parts.append(part)
    
    return "\n".join(context_parts)

# 4. 对话函数
def chat(user_query):
    current_time_str = datetime.datetime.now().strftime("%Y年%m月%d日")

    # 稍微多找一点资料，增加准确性
    context_str = search(user_query, top_k=4)
    
    if not context_str:
        return "抱歉，知识库中没有找到相关文档。"

    system_prompt = f"""
    你是一个严谨的学术科研助手。当前时间：{current_time_str}。
    
    你的核心任务是根据【参考资料】回答用户问题。
    
    🔥 **引用与链接要求（必须遵守）**：
    1. **回答问题**：使用中文，直接回答用户的问题。
    2. **文末列表**：回答结束后，**必须**单独列出一个 "📚 参考来源" 章节。
    3. **格式规范**：在 "参考来源" 中，必须使用 Markdown 链接格式：`- [标题](URL)`。
       - 如果资料中有 URL，必须生成可点击的链接。
       - 如果资料中 URL 为"无链接"，则只写标题。
    
    其他规则：
    - 如果资料已过期，必须在开头提示。
    """
    
    user_prompt = f"""
    请阅读以下资料，并回答问题："{user_query}"

    ============= 参考资料列表 =============
    {context_str}
    ======================================

    开始回答：
    """

    print(f"🤖 思考中...")
    
    try:
        completion = client.chat.completions.create(
            model="gpt-5-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            stream=True,
            temperature=0.2
        )
        
        print("\n=== AI 回答 ===")
        full_resp = ""
        for chunk in completion:
            if chunk.choices[0].delta.content:
                t = chunk.choices[0].delta.content
                print(t, end="", flush=True)
                full_resp += t
        print("\n")
        return full_resp

    except Exception as e:
        return f"Error: {e}"

if __name__ == "__main__":
    chat("杭电有几个教学楼？")
