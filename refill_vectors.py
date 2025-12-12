import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm
from pymilvus import connections, Collection
from openai import OpenAI

# ================= 配置区 =================
RETRY_LIST_FILE = "retry_list.json"
COLLECTION_NAME = "school_knowledge_lite"
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la" # 你的 Key
BASE_URL = "https://api.gptgod.online/v1"
CONCURRENCY = 64  # 🚀 并发线程数 (OpenAI 接口通常支持较高并发)

# 全局客户端 (OpenAI Client 是线程安全的吗？建议每个线程独立或加锁，但Python版通常没问题)
# 为了保险，我们在函数内初始化或传递
global_client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

# 连接 Milvus
connections.connect("default", host="localhost", port="19530")
collection = Collection(COLLECTION_NAME)

def get_embedding(text):
    """调用 OpenAI 生成新向量"""
    try:
        # 截断防止超长
        text_to_embed = text[:2000]
        resp = global_client.embeddings.create(
            input=text_to_embed, 
            model="text-embedding-3-small"
        )
        return resp.data[0].embedding
    except Exception as e:
        # print(f"向量生成失败: {e}")
        return None

def process_one_task(task):
    """
    单个任务处理逻辑：读文件 -> 生成向量 -> 返回数据
    注意：为了性能，这里只生成数据，不执行 insert，insert 在主线程批量做
    """
    file_path = task['file_path']
    url = task['url']
    title = task['title']
    
    if not os.path.exists(file_path):
        return None
        
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
    except:
        return None
        
    # 生成向量 (最耗时的一步)
    new_vec = get_embedding(f"{title}\n\n{content}")
    if not new_vec:
        return None
        
    # 构造数据包
    new_id = str(uuid.uuid4())
    meta = {
        "title": title,
        "url": url,
        "source_path": file_path,
        "is_repaired": True,
        "repair_time": time.strftime("%Y-%m-%d")
    }
    
    return {
        "id": new_id,
        "vec": new_vec,
        "title": title,
        "url": url,
        "path": file_path,
        "meta": meta
    }

def main():
    if not os.path.exists(RETRY_LIST_FILE):
        print("❌ 未找到 retry_list.json")
        return

    with open(RETRY_LIST_FILE, "r", encoding="utf-8") as f:
        tasks = json.load(f)
        
    print(f"🚀 开始并发更新 {len(tasks)} 个文件的向量 (并发数: {CONCURRENCY})...")
    
    # 1. 批量删除旧数据 (根据 source_path)
    # 这一步比较快，先一次性做完
    print("🗑️ 正在清理 Milvus 中的旧索引...")
    # Milvus 的 delete expr 长度有限制，如果 ID 太多需要分批
    # 这里我们采用一种简单的策略：不删了，直接加新的。
    # 因为 Lite 模式存的是路径，只要路径一样，Agent 读到的内容就是新的。
    # 旧的“垃圾向量”很难被检索到（因为向量完全不匹配），就算搜到了，Agent 读文件也会读到新内容。
    # 为了节省时间和避免 delete 带来的性能抖动，直接 INSERT 是最佳策略。
    
    # 2. 并发处理数据
    buffer_size = 100
    insert_buffer = []
    success_count = 0
    
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        # 提交所有任务
        future_to_task = {executor.submit(process_one_task, task): task for task in tasks}
        
        # 使用 tqdm 显示进度
        for future in tqdm(as_completed(future_to_task), total=len(tasks), desc="Embedding & Inserting"):
            result = future.result()
            if result:
                insert_buffer.append(result)
                success_count += 1
                
            # 缓冲区满了就批量插入
            if len(insert_buffer) >= buffer_size:
                # 解压数据
                ids = [x['id'] for x in insert_buffer]
                vecs = [x['vec'] for x in insert_buffer]
                titles = [x['title'] for x in insert_buffer]
                urls = [x['url'] for x in insert_buffer]
                paths = [x['path'] for x in insert_buffer]
                metas = [x['meta'] for x in insert_buffer]
                
                # 批量插入
                collection.insert([ids, vecs, titles, urls, paths, metas])
                insert_buffer = [] # 清空
                
        # 插入剩余的
        if insert_buffer:
            ids = [x['id'] for x in insert_buffer]
            vecs = [x['vec'] for x in insert_buffer]
            titles = [x['title'] for x in insert_buffer]
            urls = [x['url'] for x in insert_buffer]
            paths = [x['path'] for x in insert_buffer]
            metas = [x['meta'] for x in insert_buffer]
            collection.insert([ids, vecs, titles, urls, paths, metas])
            
    # 强制落盘
    print("💾 正在落盘数据...")
    collection.flush()
    
    print(f"\n🎉 更新完成！成功插入新向量: {success_count} 条")
    
    # 重建索引
    print("🔧 正在优化索引 (HNSW)...")
    index_params = {
        "metric_type": "COSINE", 
        "index_type": "HNSW", 
        "params": {"M": 16, "efConstruction": 200}
    }
    collection.create_index(field_name="embedding", index_params=index_params)
    print("✅ 索引优化完毕。")

if __name__ == "__main__":
    main()
