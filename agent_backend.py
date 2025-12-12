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
MAX_TURNS = 3   # 最大反思轮数
MAX_HISTORY = 6 # 对话记忆保留轮数

class SchoolAgent:
    def __init__(self):
        self._init_milvus()
        self.client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
        self.history = [] 
        # 用于 Streamlit 显示中间状态
        self.logs = [] 

    def _init_milvus(self):
        try:
            connections.connect("default", host="localhost", port="19530")
            self.collection = Collection(COLLECTION_NAME)
            self.collection.load()
        except Exception as e:
            print(f"❌ Milvus Error: {e}")

    def log(self, message):
        """记录中间状态供前端显示"""
        timestamp = time.strftime("%H:%M:%S")
        self.logs.append(f"[{timestamp}] {message}")
        print(f"[{timestamp}] {message}")

    # ================= 文件与搜索工具 =================

    def read_local_file(self, rel_path, mode="full"):
        if not rel_path: return None
        candidates = [rel_path, f"hdu_kb/{rel_path}", rel_path.replace("hdu_kb/", ""), os.path.normpath(rel_path)]
        target_path = None
        for p in candidates:
            if os.path.exists(p):
                target_path = p
                break
        if not target_path: return None
        try:
            with open(target_path, 'r', encoding='utf-8') as f:
                content = f.read().replace("\n\n\n", "\n")
                if mode == "summary":
                    if len(content) > 1000: return content[:800] + "\n...(略)...\n" + content[-200:]
                    return content
                else:
                    if len(content) > 6000: return content[:6000] + "\n...(截断)..."
                    return content
        except: return None

    def search_milvus(self, query, top_k=3):
        try:
            resp = self.client.embeddings.create(input=query, model="text-embedding-3-small")
            vec = resp.data[0].embedding
            results = self.collection.search(
                data=[vec], anns_field="embedding", param={"metric_type": "COSINE", "params": {"ef": 64}}, 
                limit=top_k, output_fields=["title", "source_path", "url", "metadata_json"]
            )
            return results[0]
        except Exception as e:
            self.log(f"搜索报错: {e}")
            return []

    # ================= 🧠 核心 1: 记忆重写 =================
    
    # 修改前：def rewrite_query(self, user_query):
    # 修改后：增加 history 参数
    def rewrite_query(self, user_query, global_history):
        """基于全局历史重写问题"""
        
        # 如果历史为空，直接返回
        if not global_history: return user_query
        
        system_prompt = "你是一个查询重写专家。请根据对话历史，将用户最新的模糊问题（包含'它'、'这个'等代词）改写为完整的、独立的搜索语句。如果不需要改写，原样输出。直接输出结果，不要解释。"
        
        # 格式化历史记录
        # global_history 是 [{"role":"user", "content":...}, ...]
        history_text = "\n".join([f"{m['role']}: {m['content']}" for m in global_history[-6:]])
        
        user_prompt = f"历史对话：\n{history_text}\n\n当前问题：{user_query}\n\n重写为："
        
        try:
            resp = self.client.chat.completions.create(
                model="gpt-5-mini",
                messages=[{"role":"system","content":system_prompt}, {"role":"user","content":user_prompt}],
                temperature=0.1
            )
            rewritten = resp.choices[0].message.content.strip()
            self.log(f"🔄 上下文重写: {user_query} -> {rewritten}")
            return rewritten
        except:
            return user_query


    # ================= 🧠 核心 2: 反思判断 =================

    def reflection_brain(self, query, current_docs):
        """判断当前收集的资料是否足够"""
        # 生成摘要给 AI 看
        summary_text = ""
        for i, doc in enumerate(current_docs.values()):
            summary_text += f"[{i+1}] 标题：{doc['title']}\n摘要：{doc['summary']}...\n\n"
            
        system_prompt = """
        你是一个检索策略专家。
        任务：判断【已知资料】是否足以回答【问题】。
        输出JSON：{"sufficient": true/false, "new_query": "如果不足，提供新的搜索词"}
        注意：只要标题和摘要看起来高度相关，就认为足够(sufficient=true)，不要过度搜索。
        """
        
        try:
            resp = self.client.chat.completions.create(
                model="gpt-5-mini",
                messages=[
                    {"role":"system","content":system_prompt},
                    {"role":"user","content":f"问题：{query}\n\n已知资料：\n{summary_text}"}
                ],
                response_format={"type":"json_object"},
                temperature=0.1
            )
            return json.loads(resp.choices[0].message.content)
        except:
            return {"sufficient": True, "new_query": ""}

    # ================= 🔄 核心 3: 循环搜索主流程 =================

    def run_search_loop(self, init_query):
        # 使用字典去重：key=source_path
        all_retrieved_docs = {} 
        current_q = init_query
        
        for turn in range(1, MAX_TURNS + 1):
            self.log(f"🔍 [Round {turn}] 搜索: {current_q}")
            
            # 1. 搜索
            hits = self.search_milvus(current_q, top_k=3)
            
            # 2. 读取摘要并存入
            new_count = 0
            for hit in hits:
                path = hit.entity.get('source_path')
                if path in all_retrieved_docs: continue # 已存在
                
                summary = self.read_local_file(path, "summary") # 只读摘要给反思用
                if not summary: continue
                
                all_retrieved_docs[path] = {
                    "title": hit.entity.get('title'),
                    "url": hit.entity.get('url'),
                    "meta": hit.entity.get('metadata_json'),
                    "path": path,
                    "summary": summary
                }
                new_count += 1
            
            self.log(f"   + 本轮新增资料: {new_count} 篇")
            
            # 3. 反思
            if turn < MAX_TURNS:
                decision = self.reflection_brain(init_query, all_retrieved_docs)
                if decision.get("sufficient"):
                    self.log("✅ AI 判断资料已足够。")
                    break
                else:
                    new_q = decision.get("new_query")
                    if new_q and new_q != current_q:
                        self.log(f"🤔 资料不足，追加搜索: {new_q}")
                        current_q = new_q
                    else:
                        break
        
        # 4. 最后一步：将所有命中的文档，读取【全文】
        final_docs_list = []
        for path, doc in all_retrieved_docs.items():
            full_content = self.read_local_file(path, "full") # 读取全文
            if full_content:
                doc['content'] = full_content
                final_docs_list.append(doc)
                
        return final_docs_list
