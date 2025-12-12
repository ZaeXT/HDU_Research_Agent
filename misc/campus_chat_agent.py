import os
import json
import time
import datetime
from pymilvus import connections, Collection
from openai import OpenAI

# ================= 配置区 =================
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la" # 你的 Key
BASE_URL = "https://api.gptgod.online/v1"
COLLECTION_NAME = "school_knowledge_lite"
MAX_TURNS = 5  # 最大循环次数

# 连接 Milvus
try:
    connections.connect("default", host="localhost", port="19530")
    collection = Collection(COLLECTION_NAME)
    collection.load()
    print("✅ 知识库加载成功！")
except Exception as e:
    print(f"❌ 连接失败: {e}")
    exit()

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

# ================= 工具函数 =================

def read_local_file(rel_path, mode="full"): 
    """
    读取本地文件
    mode="summary": 取首尾，用于快速反思
    mode="full": 取全文（带截断），用于最终回答
    """
    if not rel_path: return None

    # 路径探测逻辑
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
            
        # 清洗多余换行
        content = content.replace("\n\n\n", "\n")
        
        if mode == "summary":
            # 取前 1000 字 + 后 500 字
            if len(content) > 1500:
                return content[:1000] + "\n\n... (中间内容已省略) ...\n\n" + content[-500:]
            return content
        else:
            # full 模式，但也得防爆，给个大限度比如 8000
            if len(content) > 8000:
                return content[:8000] + "\n...(超长截断)..."
            return content
    except:
        return None

def search_milvus(query, top_k=3):
    """执行底层搜索"""
    try:
        # ⚠️ 确保使用正确的 embedding 模型
        resp = client.embeddings.create(input=query, model="text-embedding-3-small")
        vec = resp.data[0].embedding
        
        results = collection.search(
            data=[vec], 
            anns_field="embedding", 
            param={"metric_type": "COSINE", "params": {"ef": 64}}, 
            limit=top_k, 
            output_fields=["title", "source_path", "url", "metadata_json"]
        )
        return results[0]
    except Exception as e:
        print(f"   ❌ 搜索报错: {e}")
        return []

# ================= 🧠 反思大脑 =================

def reflection_brain(user_query, current_knowledge_summary, history_queries):
    """判断资料是否足够，如果不足，生成新 Query"""
    system_prompt = """
    你是一个高智商的检索策略专家。
    你的任务是：阅读【已知资料摘要】，判断是否足以回答【用户原始问题】。
    
    规则：
    1. 如果资料已经包含答案，返回 sufficient=true。
    2. 如果资料缺失关键信息，返回 sufficient=false，并生成一个新的搜索关键词。
    3. 新关键词必须与【历史搜索词】不同。
    4. 如果你觉得已经搜无可搜，返回 sufficient=true。
    
    ⚠️ 重要提示：
    你看到的资料是【摘要版】。如果标题和摘要看起来非常相关（例如标题就是“2024奖学金细则”），请倾向于认为 sufficient=true。
    
    输出必须是 JSON 格式：
    {
        "sufficient": true/false,
        "reason": "思考过程",
        "next_query": "新的搜索词"
    }
    """
    
    user_prompt = f"""
    【用户原始问题】：{user_query}
    【历史搜索词】：{history_queries}
    【目前已收集的资料】：
    {current_knowledge_summary}
    
    请开始判断：
    """
    
    try:
        # 建议使用 gpt-5-mini 或 gpt-5-mini-mini，确保 JSON 格式稳定
        resp = client.chat.completions.create(
            model="gpt-5-mini", 
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            response_format={"type": "json_object"},
            temperature=0.2
        )
        return json.loads(resp.choices[0].message.content)
    except Exception as e:
        print(f"反思环节出错: {e}")
        return {"sufficient": True, "reason": "Error parsing", "next_query": ""}

# ================= 🔄 循环搜索主逻辑 =================

def search_loop(user_query):
    # 初始化状态
    collected_docs = []    # 存所有找到的文档对象
    seen_paths = set()     # 去重用
    history_queries = []   # 记录搜过的词
    
    current_query = user_query
    
    print(f"\n🚀 开始深度检索任务: {user_query}")
    print(f"   最大轮数: {MAX_TURNS}")
    
    for turn in range(1, MAX_TURNS + 1):
        print(f"\n🔄 [Round {turn}/{MAX_TURNS}] 正在搜索: {current_query}")
        history_queries.append(current_query)
        
        # 1. 执行搜索
        hits = search_milvus(current_query, top_k=3)
        
        # 2. 处理结果 & 去重
        new_docs_count = 0
        for hit in hits:
            info = hit.entity
            path = info.get('source_path')
            
            if path in seen_paths: continue # 已存在，跳过
            
            # 读取文件内容 (Full 模式用于判断存在性，但暂时不全存内存)
            # 这里调用修正后的函数
            content_full = read_local_file(path, mode="full")
            if not content_full: continue
            
            seen_paths.add(path)
            new_docs_count += 1
            
            # 读取摘要 (给反思大脑看)
            content_summary = read_local_file(path, mode="summary")
            
            collected_docs.append({
                "title": info.get('title'),
                "url": info.get('url'),
                "meta": info.get('metadata_json'),
                "path": path,
                "content": content_full,   # 给最终回答用
                "content_summary": content_summary, # 给反思用
                "score": hit.distance
            })
            print(f"   + 捕获资料: {info.get('title')}")
            
        if new_docs_count == 0:
            print("   ⚠️ 本轮未发现新资料。")
        
        # 3. 生成摘要给大脑看
        summary_text = ""
        for i, doc in enumerate(collected_docs):
            summary_text += f"[{i+1}] 标题：{doc['title']}\n    摘要：{doc['content_summary'][:200]}...\n\n"
        
        if not summary_text:
            summary_text = "(目前暂无资料)"

        # 4. 🧠 反思时刻
        if turn < MAX_TURNS:
            print("🧠 AI 正在评估信息完整性...")
            decision = reflection_brain(user_query, summary_text, history_queries)
            
            is_enough = decision.get("sufficient", True)
            reason = decision.get("reason", "")
            next_q = decision.get("next_query", "")
            
            print(f"   🤔 思考结果: {reason}")
            
            if is_enough:
                print("✅ 信息已足够，停止搜索。")
                break
            
            if not next_q or next_q in history_queries:
                print("🛑 没有新的搜索方向，或搜索词重复，停止搜索。")
                break
                
            # 准备下一轮
            print(f"👉 决定发起下一轮搜索: 【{next_q}】")
            current_query = next_q
        else:
            print("🛑 达到最大轮数，强制停止。")

    return collected_docs

# ================= 最终回答 =================

def generate_answer(user_query, docs):
    if not docs:
        print("❌ 未收集到任何资料，无法回答。")
        return "抱歉，经过深度搜索仍未找到相关信息。"

    # 组装最终 Prompt
    context_str = ""
    for i, doc in enumerate(docs):
        meta = doc.get('meta') or {}
        tags = []
        if meta.get('is_expired'): tags.append("已过期")
        if meta.get('deadline'): tags.append(f"截止:{meta.get('deadline')}")
        tag_str = f"({', '.join(tags)})" if tags else ""
        
        # 这里用全文内容
        context_str += f"""
【资料ID】：[{i+1}]
【标题】：{doc['title']} {tag_str}
【链接】：{doc['url'] or '本地文件'}
【正文】：
{doc['content'][:3000]} 
"""

    system_prompt = f"""
    你是一个专家级科研助手。当前时间：{datetime.datetime.now().strftime("%Y-%m-%d")}。
    你已经通过多轮检索收集了以下资料。
    请综合这些资料，逻辑清晰地回答用户问题。
    
    要求：
    1. **综合性**：不要只复述某一篇，要综合多篇资料的信息。
    2. **引用**：必须标注 [ID]。
    3. **链接**：文末列出参考来源。
    """

    print(f"\n🤖 正在基于 {len(docs)} 份资料生成最终回答...")
    
    try:
        completion = client.chat.completions.create(
            model="gpt-5-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"资料库：\n{context_str}\n\n问题：{user_query}"}
            ],
            stream=True
        )
        
        print("\n=== AI 最终回答 ===")
        full_resp = ""
        for chunk in completion:
            if chunk.choices[0].delta.content:
                t = chunk.choices[0].delta.content
                print(t, end="", flush=True)
                full_resp += t
        print("\n")
        return full_resp
    except Exception as e:
        print(f"生成回答失败: {e}")
        return "生成出错"

def chat(user_query):
    docs = search_loop(user_query)
    return generate_answer(user_query, docs)

if __name__ == "__main__":
    # 测试
    query = "对比一下2024年和2023年研究生学业奖学金的评选条件有什么变化？"
    chat(query)
