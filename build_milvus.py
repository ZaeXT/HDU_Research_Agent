import json
import os
import uuid
from pymilvus import connections, utility, FieldSchema, CollectionSchema, DataType, Collection
from tqdm import tqdm

# ================= 配置区 =================
JSONL_PATH = 'hdu_kb/index_vector.jsonl'
COLLECTION_NAME = "school_knowledge_lite" # 改个名，区分之前的
DIMENSION = 1536 
BATCH_SIZE = 500  # 因为不存文本，批次可以大一点

# 1. 连接 Milvus
print("正在连接 Milvus...")
connections.connect("default", host="localhost", port="19530")

# 2. 重置集合
if utility.has_collection(COLLECTION_NAME):
    utility.drop_collection(COLLECTION_NAME)

fields = [
    # 核心字段
    FieldSchema(name="chunk_id", dtype=DataType.VARCHAR, max_length=128, is_primary=True),
    FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=DIMENSION),
    
    # 元数据字段 (不再存 content)
    FieldSchema(name="title", dtype=DataType.VARCHAR, max_length=1024),    
    FieldSchema(name="url", dtype=DataType.VARCHAR, max_length=2048),
    FieldSchema(name="source_path", dtype=DataType.VARCHAR, max_length=2048), # 关键：存路径
    
    # 杂项元数据
    FieldSchema(name="metadata_json", dtype=DataType.JSON) 
]

schema = CollectionSchema(fields, description="轻量级科研知识库(只存索引)")
collection = Collection(name=COLLECTION_NAME, schema=schema)
print("✅ 轻量级集合创建成功！")

# 3. 入库逻辑
def load_data():
    buffer = {
        "chunk_id":[], "embedding":[], 
        "title":[], "url":[], "source_path":[],
        "metadata_json":[]
    }
    
    # 路径兼容
    file_path = JSONL_PATH
    if not os.path.exists(file_path):
        if os.path.exists('index_vector.jsonl'):
            file_path = 'index_vector.jsonl'
        else:
            print(f"❌ 找不到文件: {file_path}")
            return

    print(f"🚀 开始全量加载 (Lite模式 - 不读文件内容)...")
    
    # 计数器
    count = 0
    skipped_no_path = 0

    try:
        f = open(file_path, 'r', encoding='utf-8')
    except Exception as e:
        print(f"❌ 打开失败: {e}")
        return

    with f:
        for i, line in tqdm(enumerate(f)):
            try:
                row = json.loads(line)
                meta = row.get('meta', {})
                
                # --- 1. 获取向量 ---
                embed = row.get('embedding')
                if not embed or len(embed) != DIMENSION: 
                    continue

                # --- 2. 获取路径 (这是以后找回文本的唯一钥匙) ---
                rel_path = meta.get('source_path')
                if not rel_path:
                    skipped_no_path += 1
                    continue
                
                # --- 3. 组装数据 (极快，纯内存操作) ---
                cid = row.get('id') or row.get('chunk_id') or str(uuid.uuid4())
                
                buffer["chunk_id"].append(str(cid))
                buffer["embedding"].append(embed)
                buffer["title"].append(str(meta.get('title', '无标题')))
                buffer["url"].append(str(meta.get('url', '')))
                buffer["source_path"].append(str(rel_path)) # 存下路径
                buffer["metadata_json"].append(meta)
                
                count += 1
                
                # --- 4. 批量插入 ---
                if len(buffer["chunk_id"]) >= BATCH_SIZE:
                    collection.insert([v for v in buffer.values()])
                    for k in buffer: buffer[k] = []
                    
            except Exception:
                continue
                
    # 插入剩余
    if buffer["chunk_id"]:
        collection.insert([v for v in buffer.values()])
        
    print(f"\n🎉 入库完成！共插入 {count} 条索引。")
    print(f"⚠️ 跳过无路径数据: {skipped_no_path} 条")
    
    print("正在构建 HNSW 索引 (速度会很快)...")
    
    # 既然只存向量，我们可以用最强的 HNSW 索引
    index_params = {
        "metric_type": "COSINE", 
        "index_type": "HNSW", 
        "params": {"M": 16, "efConstruction": 200}
    }
    collection.create_index(field_name="embedding", index_params=index_params)
    print("✅ 索引构建完成。")

if __name__ == "__main__":
    load_data()
