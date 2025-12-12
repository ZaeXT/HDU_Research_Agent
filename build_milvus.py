import json
import os
import uuid
from pymilvus import connections, utility, FieldSchema, CollectionSchema, DataType, Collection
from tqdm import tqdm

# ================= 配置区 =================
JSONL_PATH = 'hdu_kb/index_vector.jsonl'
COLLECTION_NAME = "school_knowledge_lite"
DIMENSION = 1536 
BATCH_SIZE = 1000 

# 1. 连接 Milvus
print("正在连接 Milvus...")
connections.connect("default", host="localhost", port="19530")

# 2. 重置集合
if utility.has_collection(COLLECTION_NAME):
    print(f"检测到旧集合 {COLLECTION_NAME}，正在删除重建...")
    utility.drop_collection(COLLECTION_NAME)

fields = [
    FieldSchema(name="chunk_id", dtype=DataType.VARCHAR, max_length=128, is_primary=True),
    FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=DIMENSION),
    FieldSchema(name="doc_id", dtype=DataType.VARCHAR, max_length=128),
    FieldSchema(name="domain", dtype=DataType.VARCHAR, max_length=128),
    FieldSchema(name="topic", dtype=DataType.VARCHAR, max_length=2048), # 保持大长度
    FieldSchema(name="doc_type", dtype=DataType.VARCHAR, max_length=128),
    FieldSchema(name="is_expired", dtype=DataType.BOOL), # 定义存在即可，不用建索引
    FieldSchema(name="title", dtype=DataType.VARCHAR, max_length=2048),    
    FieldSchema(name="url", dtype=DataType.VARCHAR, max_length=4096),
    FieldSchema(name="source_path", dtype=DataType.VARCHAR, max_length=4096),
    FieldSchema(name="metadata_json", dtype=DataType.JSON) 
]

schema = CollectionSchema(fields, description="杭电科研知识库(Fix-Bool-Index)")
collection = Collection(name=COLLECTION_NAME, schema=schema)
print("✅ 集合创建成功！")

def safe_str(val, max_len):
    s = str(val) if val is not None else ""
    return s[:max_len]

# 3. 入库逻辑
def load_data():
    buffer = {
        "chunk_id": [], "embedding": [], "doc_id": [],
        "domain": [], "topic": [], "doc_type": [], "is_expired": [],
        "title": [], "url": [], "source_path": [], "metadata_json": []
    }
    
    file_path = JSONL_PATH
    if not os.path.exists(file_path):
        print(f"❌ 找不到文件: {file_path}")
        return

    print(f"🚀 开始全量加载 (Safe Mode)...")
    
    count = 0
    skipped = 0
    
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            for line in tqdm(f, desc="Ingesting", unit="lines"):
                try:
                    row = json.loads(line)
                    meta = row.get('meta', {})
                    embed = row.get('embedding')
                    
                    if not embed or len(embed) != DIMENSION: continue
                    
                    rel_path = meta.get('source_path')
                    if not rel_path: 
                        skipped += 1
                        continue

                    # --- 数据组装 ---
                    cid = row.get('id') or str(uuid.uuid4())
                    did = row.get('doc_id', '')
                    
                    d_type_list = meta.get('doc_type', [])
                    if isinstance(d_type_list, list) and len(d_type_list) > 0:
                        d_type = str(d_type_list[0])
                    else:
                        d_type = str(d_type_list) if d_type_list else "未知"
                    
                    # 填充 Buffer
                    buffer["chunk_id"].append(safe_str(cid, 128))
                    buffer["embedding"].append(embed)
                    buffer["doc_id"].append(safe_str(did, 128))
                    buffer["domain"].append(safe_str(meta.get('domain', '其他'), 128))
                    buffer["topic"].append(safe_str(meta.get('topic', ''), 2048))
                    buffer["doc_type"].append(safe_str(d_type, 128))
                    buffer["is_expired"].append(bool(meta.get('is_expired', False)))
                    buffer["title"].append(safe_str(meta.get('title', '无标题'), 2048))
                    buffer["url"].append(safe_str(meta.get('url', ''), 4096))
                    buffer["source_path"].append(safe_str(rel_path, 4096))
                    
                    slim_meta = {
                        "audience": meta.get("audience"),
                        "effective_date_start": meta.get("effective_date_start")
                    }
                    buffer["metadata_json"].append(slim_meta)
                    
                    count += 1
                    
                    if len(buffer["chunk_id"]) >= BATCH_SIZE:
                        collection.insert([v for v in buffer.values()])
                        for k in buffer: buffer[k] = []
                        
                except Exception:
                    continue
                    
        if buffer["chunk_id"]:
            collection.insert([v for v in buffer.values()])
            
        print(f"\n🎉 入库完成！共插入 {count} 条索引。")
        print(f"⚠️ 跳过无路径数据: {skipped} 条")
        
        # --- 🔴 修正点开始：索引构建区 ---
        print("1. 构建向量索引 (HNSW)...")
        index_params = {
            "metric_type": "COSINE", 
            "index_type": "HNSW", 
            "params": {"M": 16, "efConstruction": 200}
        }
        collection.create_index(field_name="embedding", index_params=index_params)
        
        print("2. 构建标量索引 (Domain)...")
        # 只对字符串类型的 domain 建索引
        # 注意：不要对 is_expired 建索引
        try:
            collection.create_index(field_name="domain", index_name="idx_domain")
        except Exception as e:
            print(f"⚠️ 标量索引构建警告 (可忽略): {e}")

        print("✅ 所有索引构建完成。")
        # --- 修正点结束 ---

    except Exception as e:
        print(f"\n❌ 发生错误: {e}")

if __name__ == "__main__":
    load_data()