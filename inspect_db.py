from pymilvus import connections, Collection, utility

# 1. 连接
print("正在连接 Milvus...")
connections.connect("default", host="localhost", port="19530")
collection_name = "school_knowledge_full"

# 2. 检查集合是否存在
if collection_name not in utility.list_collections():
    print(f"❌ 错误：找不到集合 {collection_name}")
    print(f"当前存在的集合: {utility.list_collections()}")
    exit()

collection = Collection(collection_name)
collection.load()

print(f"📚 集合状态: {collection_name}")
print(f"📊 总数据量: {collection.num_entities} 条")

# 3. 采样查询
# 我们不通过向量搜，而是直接取前 3 条 ID 看看
res = collection.query(
    expr="chunk_id != ''", 
    output_fields=["chunk_id", "title", "content"],
    limit=3
)

print("\n🔍 数据库采样检查：")
if not res:
    print("❌ 警告：集合内虽然有计数，但 query 返回为空！可能是数据未持久化或索引问题。")
else:
    for i, item in enumerate(res):
        print(f"--- Data #{i+1} ---")
        print(f"[ID]: {item.get('chunk_id')}")
        
        # 检查 Title
        title = item.get('title')
        print(f"[Title]: {title if title else '❌ (空)'}")
        
        # 检查 Content
        content = item.get('content')
        if content:
            # 打印前 50 个字
            print(f"[Content]: {content[:50].replace(chr(10), ' ')}...") 
        else:
            print(f"[Content]: ❌ (空/None) —— 这就是问题所在！")
        print("-" * 30)
