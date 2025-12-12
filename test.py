import os
from pymilvus import connections, Collection
from openai import OpenAI
import numpy as np

# ================= 配置 =================
# 找一句肯定在库里的话 (比如某个文件的标题，或者正文第一句)
TARGET_TEXT = "机械工程学院机构设置与师资信息导航" 
COLLECTION_NAME = "school_knowledge_lite"
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la" # 你的key
BASE_URL = "https://api.gptgod.online/v1"

# 连接 Milvus
connections.connect("default", host="localhost", port="19530")
collection = Collection(COLLECTION_NAME)
collection.load()

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

def try_model(model_name, dims=None):
    print(f"\n🧪 正在尝试模型: 【{model_name}】 (Dims: {dims})...")
    try:
        # 调用 API
        if dims:
            resp = client.embeddings.create(input=TARGET_TEXT, model=model_name, dimensions=dims)
        else:
            resp = client.embeddings.create(input=TARGET_TEXT, model=model_name)
            
        vec = resp.data[0].embedding
        
        # 维度检查
        if len(vec) != 1536:
            # 如果是 3-large 默认 3072，我们需要切片测试（Matryoshka 嵌入特性）
            if len(vec) == 3072 and model_name == "text-embedding-3-large":
                print(f"   ⚠️ 原生是3072维，尝试切片前1536维...")
                vec = vec[:1536]
            else:
                print(f"   ❌ 维度不匹配 (API返回 {len(vec)} vs 库 1536)，跳过。")
                return

        # 搜索
        res = collection.search([vec], "embedding", {"metric_type": "COSINE"}, limit=1, output_fields=["title"])
        
        if res and res[0]:
            score = res[0][0].distance
            title = res[0][0].entity.get('title')
            print(f"   📊 相似度得分: {score:.4f}")
            print(f"   📑 匹配到的标题: {title}")
            
            if score > 0.4:
                print(f"   ✅✅✅ 找到了！正确模型是: {model_name}")
            else:
                print(f"   ❌ 分数太低，不是这个模型。")
        else:
            print("   ❌ 未搜到任何结果。")
            
    except Exception as e:
        print(f"   ❌ API 调用报错: {e}")

if __name__ == "__main__":
    # 1. 怀疑对象一：text-embedding-3-small (最常见的 1536 维模型)
    try_model("text-embedding-3-small")
    
    # 2. 怀疑对象二：text-embedding-ada-002 (老版本默认模型)
    try_model("text-embedding-ada-002")
    
    # 3. 怀疑对象三：text-embedding-3-large (切片版)
    # 你之前试过 explicit dimensions=1536 失败了，这次试手动切片
    try_model("text-embedding-3-large") 
