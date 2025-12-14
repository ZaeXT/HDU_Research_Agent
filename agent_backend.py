import os
import json
import time
import datetime
from pymilvus import connections, Collection
from openai import OpenAI
from config import *

# ================= 配置区 =================
COLLECTION_NAME = "school_knowledge_lite"
MAX_TURNS = 5   # 最大反思轮数
MAX_HISTORY = 6 # 对话记忆保留轮数

class SchoolAgent:
    def __init__(self,API_KEY=API_KEY,BASE_URL=BASE_URL):
        self._init_milvus()
        self.client = OpenAI(api_key=API_KEY,base_url=BASE_URL)
        self.history = [] 
        self.logs = []

    def _init_milvus(self):
        try:
            connections.connect("default", host="localhost", port="19530")
            self.collection = Collection(COLLECTION_NAME)
            self.collection.load()
        except Exception as e:
            print(f"❌ Milvus Error: {e}")

    def log(self, message, log_box=None):
        """记录中间状态供前端显示"""
        timestamp = time.strftime("%H:%M:%S")
        self.logs.append(f"[{timestamp}] {message}")
        print(f"[{timestamp}] {message}")
        if log_box:
            log_box.text("\n".join(self.logs))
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

    def search_milvus(self, query, top_k=3, domain_filter=None):
            try:
                resp = self.client.embeddings.create(input=query, model="text-embedding-3-small")
                vec = resp.data[0].embedding
                
                # --- 构造混合检索表达式 ---
                # 默认只看没过期的 (is_expired == false)
                # expr = "is_expired == false"
                
                # 如果需要，可以加上领域过滤
                # expr += ' and domain == "教务"' 
                
                results = self.collection.search(
                    data=[vec], 
                    anns_field="embedding", 
                    # 传入 expr 进行标量过滤
                    param={"metric_type": "COSINE", "params": {"ef": 64}}, 
                    limit=top_k, 
                    # 输出我们新定义的字段，方便前端展示
                    output_fields=["title", "source_path", "url", "domain", "topic", "is_expired"]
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
        except Exception as e:
            print("Query Rewrite Error:", e)
            return user_query


    # ================= 🧠 核心 2: 反思判断 =================

    def reflection_brain(self, query, current_docs):
        """判断当前收集的资料是否足够"""
        
        # --- 修改点：摘要中加入元数据标签 ---
        summary_text = ""
        for i, doc in enumerate(current_docs.values()):
            # 提取标签
            expired_str = "已过期" if doc.get('is_expired', False) else "有效"
            domain = doc.get('domain', '未知')
            
            # 这里的 doc['summary'] 是在 run_search_loop 里读取的前800字
            summary_text += (
                f"[{i+1}] 标题：{doc['title']}\n"
                f"    标签：[{domain} | {expired_str}]\n"
                f"    摘要：{doc['summary']}...\n\n"
            )
            
        system_prompt = """
        你是一个杭州电子科技大学（杭电）校内文件检索策略专家。
        任务：判断【已知资料】是否足以回答【问题】。
        要求：明确主体，如用户是研究生，则查询关键词中请不要包含"本科生" “博士”等无关内容。
        
        判断标准：
        1. 内容相关性：摘要必须包含问题的答案核心。
        2. 时效性：如果用户问最新政策，但资料显示"已过期"，请视为不足(sufficient=false)，并在 new_query 中尝试加上"最新"或年份。
        
        输出JSON：{"sufficient": true/false, "new_query": "..."}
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

    def run_search_loop(self, init_query, log_box):
        # 使用字典去重：key=source_path
        all_retrieved_docs = {} 
        current_q = init_query
        
        for turn in range(1, MAX_TURNS + 1):
            self.log(f"🔍 [Round {turn}] 搜索: {current_q}",log_box)
            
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
            
            self.log(f"   + 本轮新增资料: {new_count} 篇", log_box)
            
            # 3. 反思
            if turn < MAX_TURNS:
                decision = self.reflection_brain(init_query, all_retrieved_docs)
                if decision.get("sufficient"):
                    self.log("✅ AI 判断资料已足够。",log_box)
                    break
                else:
                    new_q = decision.get("new_query")
                    if new_q and new_q != current_q:
                        self.log(f"🤔 资料不足，追加搜索: {new_q}",log_box)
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
