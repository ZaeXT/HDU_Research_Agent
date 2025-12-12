import os
from pymilvus import connections, Collection, utility
from openai import OpenAI

# ================= 配置区 =================
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la" # 你的key
BASE_URL = "https://api.gptgod.online/v1"
COLLECTION_NAME = "school_knowledge_lite"

print("🩺 开始全链路诊断 (v2)...")

# 1. 检查 Milvus 连接与数据量
try:
    connections.connect("default", host="localhost", port="19530")
    
    # 兼容性检查
    has_coll = False
    try:
        if utility.has_collection(COLLECTION_NAME):
            has_coll = True
    except:
        # 旧版本 fallback
        if COLLECTION_NAME in connections.list_collections():
            has_coll = True
            
    if not has_coll:
        print(f"❌ 致命错误：集合 {COLLECTION_NAME} 不存在！请先运行 build_milvus_lite.py")
        exit()
    
    collection = Collection(COLLECTION_NAME)
    collection.load()
    count = collection.num_entities
    print(f"✅ Milvus 连接成功。当前数据量: {count} 条")
    
    if count == 0:
        print("❌ 警告：数据库是空的！请运行 build_milvus_lite.py 导入数据。")
        exit()
        
except Exception as e:
    print(f"❌ Milvus 连接或加载失败: {e}")
    exit()

# 2. 检查 Embedding 连通性
client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
test_vec = []
try:
    print("🧪 正在测试 OpenAI Embedding API (text-embedding-3-small)...")
    resp = client.embeddings.create(input="研究生奖学金", model="text-embedding-3-small")
    test_vec = resp.data[0].embedding
    print(f"✅ Embedding 成功生成。维度: {len(test_vec)}")
except Exception as e:
    print(f"❌ OpenAI API 失败: {e}")
    exit()

# 3. 检查检索匹配度
print("🔍 正在进行检索测试 (关键词: '研究生')...")
try:
    search_params = {"metric_type": "COSINE", "params": {"ef": 64}}
    results = collection.search(
        data=[test_vec], 
        anns_field="embedding", 
        param=search_params, 
        limit=3, 
        output_fields=["title", "source_path"]
    )
    
    if not results or len(results[0]) == 0:
        print("❌ 检索返回空结果！数据库可能有问题。")
    else:
        print(f"✅ 检索到 {len(results[0])} 条数据。")
        
        hit = results[0][0]
        print(f"   Top 1 标题: {hit.entity.get('title')}")
        print(f"   Top 1 路径: {hit.entity.get('source_path')}")
        print(f"   相似度得分: {hit.distance:.4f}")
        
        if hit.distance < 0.3:
            print("⚠️ 警告：相似度过低！可能是 Embedding 模型不匹配 (入库用了 Large, 检索用了 Small?)")
        
        # 4. 检查文件读取 (最关键的一步)
        path = hit.entity.get('source_path')
        print(f"\n📂 正在尝试读取文件: {path}")
        
        # 模拟 read_local_file 的逻辑
        candidates = [
            path,
            f"hdu_kb/{path}",
            path.replace("hdu_kb/", ""),
            os.path.normpath(path),
            os.path.join(os.getcwd(), path)
        ]
        
        found = False
        for p in candidates:
            if os.path.exists(p):
                print(f"   ✅ 文件存在于: {p}")
                try:
                    with open(p, 'r', encoding='utf-8') as f:
                        content = f.read(100)
                        if not content.strip():
                            print("   ⚠️ 警告：文件是空的！")
                        else:
                            with open(p, 'r', encoding='utf-8') as f:
                                content = f.read(100)
                                if not content.strip():
                                    print("   ⚠️ 警告：文件是空的！")
                                else:
                                    # 简单的打印，不替换换行符了
                                    print(f"   📄 内容预览: {content[:50]}...")
                            found = True
                            break
                    # found = True
                    # break
                except Exception as e:
                    print(f"   ❌ 文件存在但无法读取: {e}")
        
        if not found:
            print(f"❌ 致命错误：本地找不到文件！")
            print(f"   当前工作目录: {os.getcwd()}")
            print(f"   尝试过的路径: {candidates}")

except Exception as e:
    print(f"❌ 检索过程报错: {e}")
