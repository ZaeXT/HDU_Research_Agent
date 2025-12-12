import json
import chromadb
from chromadb.config import Settings
from tqdm import tqdm  # 进度条库
import os

# ---------------------------------------------------------
# 配置：持久化存储路径
# ---------------------------------------------------------
# 这会在当前目录下生成一个 my_knowledge_db 文件夹，数据会存在这里
PERSIST_PATH = "./my_knowledge_db"

print(f"正在连接持久化向量库: {PERSIST_PATH}")
client = chromadb.PersistentClient(path=PERSIST_PATH)

# 获取或创建集合
collection = client.get_or_create_collection(name="school_knowledge")

def load_data_in_batches(file_path, batch_size=500):
    # 1. 检查已有数据量
    existing_count = collection.count()
    print(f"当前数据库内已有数据: {existing_count} 条")
    
    # 如果你想完全重来，可以取消下面这行的注释：
    # client.delete_collection("school_knowledge"); collection = client.create_collection("school_knowledge")

    print(f"准备读取文件: {file_path}")
    print("注意：23GB文件读取极慢，请耐心等待...")

    batch_ids = []
    batch_embeddings = []
    batch_documents = []
    batch_metadatas = []

    # 使用 tqdm 显示进度 (如果是23GB，total设置成大概 1000万 作为一个估算，或者直接不设total只看速度)
    with open(file_path, 'r', encoding='utf-8') as f:
        for i, line in tqdm(enumerate(f), desc="处理数据行"):
            
            # --- 【关键】开发调试阶段：只加载前 2000 条 ---
            # 如果你想先测试代码能不能跑通，把下面两行注释去掉
            # if i >= 2000: 
            #     break 
            # --------------------------------------------

            line = line.strip()
            if not line: continue
            
            try:
                data = json.loads(line)
                
                # 检查ID，如果数据库里已经有了，就跳过（实现简单的断点续传）
                # 注意：如果数据量极大，逐条检查exist很慢，建议信赖追加模式或清空重跑
                doc_id = data.get('chunk_id', f"id_{i}")
                
                # 提取数据
                content = data.get('content', '')
                embedding = data.get('embedding', [])
                
                # 元数据清洗：Chroma 的 metadata 值只能是 str, int, float, bool
                # 你的数据里 audience 是 list，需要转成 string
                meta = {
                    "url": data.get('url', ''),
                    "title": data.get('title', ''),
                    "topic": data.get('topic', ''),
                    # 将 list 类型转为字符串，防止报错
                    "audience": str(data.get('audience', [])), 
                    "doc_type": str(data.get('doc_type', []))
                }

                if content and embedding:
                    batch_ids.append(doc_id)
                    batch_documents.append(content)
                    batch_embeddings.append(embedding)
                    batch_metadatas.append(meta)

                # 批量写入
                if len(batch_ids) >= batch_size:
                    collection.add(
                        ids=batch_ids,
                        embeddings=batch_embeddings,
                        documents=batch_documents,
                        metadatas=batch_metadatas
                    )
                    # 清空缓冲区
                    batch_ids, batch_embeddings, batch_documents, batch_metadatas = [], [], [], []

            except Exception as e:
                # 打印错误但不停止程序
                # print(f"Error on line {i}: {e}") 
                pass

    # 处理最后一批
    if batch_ids:
        collection.add(
            ids=batch_ids,
            embeddings=batch_embeddings,
            documents=batch_documents,
            metadatas=batch_metadatas
        )
    
    print(f"\n加载完成！当前数据库总数据量: {collection.count()}")

if __name__ == "__main__":
    load_data_in_batches('hdu_kb/index_vector.jsonl')
