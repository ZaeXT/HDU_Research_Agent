import arxiv
import json
import time
from concurrent.futures import ThreadPoolExecutor
from tavily import TavilyClient
from openai import OpenAI
from config import *

class MultiSourceResearchAgent:
    def __init__(self, openai_client, tavily_key=None):
        self.client = openai_client
        self.tavily = TavilyClient(api_key=tavily_key) if tavily_key else None
        self.seen_urls = set() 

    def _search_arxiv(self, query):
        # ArXiv 可以接受较长的 query，但也做个保护
        safe_query = query[:300]
        try:
            search = arxiv.Search(query=safe_query, max_results=5, sort_by=arxiv.SortCriterion.Relevance)
            results = []
            for r in search.results():
                results.append({
                    "source": "ArXiv",
                    "title": r.title,
                    "url": r.entry_id,
                    "summary": r.summary.replace("\n", " ")[:300] + "...",
                    "year": r.published.year
                })
            return results
        except Exception as e:
            print(f"ArXiv Error: {e}")
            return []

    def _search_web(self, query):
        if not self.tavily: return []
        # 🔴 修复点 1: 物理截断，防止 Tavily 报错 (Max 400 chars)
        # 留一点 buffer 给 Tavily 内部处理
        safe_query = query[:300] 
        try:
            # 搜索 "query research paper" 增加学术相关性
            resp = self.tavily.search(query=f"{safe_query} research paper", search_depth="advanced", max_results=5)
            results = []
            for r in resp.get('results', []):
                results.append({
                    "source": "Web/Scholar",
                    "title": r.get('title'),
                    "url": r.get('url'),
                    "summary": r.get('content', '')[:300] + "...",
                    "year": "Unknown"
                })
            return results
        except Exception as e:
            print(f"Tavily Error: {e}")
            return []

    # ================= 🧠 修复点 2: 严格限制 Prompt 输出格式 =================
    def generate_search_queries(self, original_query, n=3):
        """将用户模糊的自然语言，转化为 n 个精准的学术搜索词"""
        
        prompt = f"""
        你是一个专业的科研检索专家。
        任务：将用户问题转化为 {n} 个用于学术搜索引擎的简短关键词。
        
        用户问题："{original_query}"
        
        要求：
        1. **必须是 JSON 格式**，包含一个 "queries" 列表。
        2. 每个关键词必须 **简短精准** (英文，不超过 10 个单词)。
        3. **禁止** 使用复杂的布尔逻辑 (如 "OR", "AND" 堆砌)。
        4. **禁止** 包含任何解释性文字、建议或前缀。
        
        正确示例：
        {{
            "queries": ["edge computing offloading", "Kubernetes scheduling algorithms", "cloud-edge orchestration"]
        }}
        """
        try:
            resp = self.client.chat.completions.create(
                model=MODEL_MAP["GENERAL"],
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1, # 降低温度，更守规矩
                response_format={"type": "json_object"} # 强制 JSON 模式
            )
            content = resp.choices[0].message.content
            data = json.loads(content)
            # 兼容处理：获取列表
            return data.get("queries", [])[:n]
        except Exception as e:
            print(f"Query Gen Error: {e}")
            return [original_query]

    # ================= 🤔 修复点 3: 限制反思输出的长度 =================
    def evaluate_results(self, user_query, current_docs):
        if not current_docs:
            return {"is_sufficient": False, "next_query": user_query}

        summary_str = "\n".join([f"- {d['title']}" for d in current_docs[:8]]) # 只给标题，省 Token
        
        prompt = f"""
        用户问题："{user_query}"
        已检索到的文献标题：
        {summary_str}
        
        请判断资料是否充足。如果不足，请提供**一个**新的搜索关键词。
        
        要求：
        1. JSON 格式返回。
        2. "next_query" 必须是**单个字符串**，不能包含 "建议检索..." 等废话。
        3. "next_query" 长度必须小于 15 个单词。
        4. 如果资料足够，"next_query" 留空。
        
        格式：
        {{
            "is_sufficient": true/false,
            "reason": "简短原因",
            "next_query": "short keyword here" 
        }}
        """
        try:
            resp = self.client.chat.completions.create(
                model=MODEL_MAP["GENERAL"],
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"}
            )
            return json.loads(resp.choices[0].message.content)
        except:
            return {"is_sufficient": True}

    # ================= 🔄 循环逻辑微调 =================
    def agentic_search_loop(self, user_query, max_turns=3, status_callback=None):
        all_docs = []
        self.seen_urls.clear()
        
        if status_callback: status_callback("🧠 正在将问题转化为学术关键词...")
        queries = self.generate_search_queries(user_query)
        
        # 确保 queries 是列表且不为空
        if not queries or not isinstance(queries, list):
            queries = [user_query]
            
        current_search_terms = queries[:2] 
        
        for turn in range(max_turns):
            # 🔴 清洗搜索词：去除过长的、非字符串的
            current_search_terms = [str(q).strip() for q in current_search_terms if q and len(str(q)) < 300]
            
            if not current_search_terms:
                break
                
            if status_callback: status_callback(f"🔄 第 {turn+1} 轮搜索，关键词: {current_search_terms}")
            print(f"--- Turn {turn+1}: {current_search_terms} ---")
            
            turn_docs = []
            with ThreadPoolExecutor(max_workers=4) as executor:
                futures = []
                for q in current_search_terms:
                    futures.append(executor.submit(self._search_arxiv, q))
                    futures.append(executor.submit(self._search_web, q))
                
                for f in futures:
                    try:
                        res = f.result()
                        for doc in res:
                            if doc['url'] not in self.seen_urls:
                                self.seen_urls.add(doc['url'])
                                turn_docs.append(doc)
                    except Exception as e:
                        print(f"Search Thread Error: {e}")
            
            all_docs.extend(turn_docs)
            if status_callback: status_callback(f"✅ 本轮新增 {len(turn_docs)} 篇文献。")
            
            if turn < max_turns - 1:
                eval_res = self.evaluate_results(user_query, all_docs)
                
                if eval_res.get("is_sufficient", False):
                    if status_callback: status_callback("🎉 AI 判断资料已充足。")
                    break
                else:
                    new_q = eval_res.get("next_query")
                    # 🔴 关键检查：确保 new_q 有效且不是废话
                    if new_q and isinstance(new_q, str) and len(new_q) < 200:
                        if status_callback: status_callback(f"🤔 资料不足 ({eval_res.get('reason', '需补充')})，追加搜索: {new_q}")
                        current_search_terms = [new_q]
                    else:
                        if status_callback: status_callback("🤔 AI 未能提出有效新查询，停止搜索。")
                        break
        
        return all_docs

    # Rerank 和 Generate 方法保持不变...
    def rerank_and_select_best(self, query, raw_results, top_k=5):
        if not raw_results: return []
        # ... (代码不变)
        # 只是建议 Rerank 提示词也加一句 "Return raw JSON array only."
        candidates_str = ""
        for i, item in enumerate(raw_results):
            candidates_str += f"[{i}] {item['title']}\n"
            
        prompt = f"""
        Select best {top_k} papers for: "{query}"
        Candidates:
        {candidates_str}
        
        Output JSON list of indices ONLY. Example: [0, 2, 5]
        """
        try:
            resp = self.client.chat.completions.create(
                model=MODEL_MAP["RESEARCH_ROUTER"],
                messages=[{"role": "user", "content": prompt}],
                temperature=0.0
            )
            selected_indices = json.loads(resp.choices[0].message.content)
            if isinstance(selected_indices, dict): # 兼容性防御
                selected_indices = list(selected_indices.values())[0]
            
            best_results = [raw_results[i] for i in selected_indices if isinstance(i, int) and i < len(raw_results)]
            return best_results
        except:
            return raw_results[:top_k]

    def generate_comprehensive_report(self, query, best_docs):
        context = ""
        for doc in best_docs:
            context += f"- [{doc['source']}] [{doc['title']}]({doc['url']})\n  摘要: {doc['summary']}\n\n"
            
        prompt = f"""
        请根据以下文献撰写关于 "{query}" 的研究综述。
        
        资料：
        {context}
        
        要求：
        1. 必须使用 Markdown 链接引用来源。
        2. 结构清晰（摘要、方法、对比、结论）。
        3. 语言学术、客观。
        """
        
        return self.client.chat.completions.create(
            model=MODEL_MAP["RESEARCH_WRITER"], # 建议用稍微好点的模型写综述
            messages=[{"role": "user", "content": prompt}],
            stream=True
        )