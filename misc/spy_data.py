import json

FILE_PATH = 'hdu_kb/index_vector.jsonl'
TARGET_DIM = 1536  # 我们现在设定的标准

print(f"🕵️‍♂️ 正在侦查文件: {FILE_PATH} ...\n")

try:
    f = open(FILE_PATH, 'r', encoding='utf-8')
except FileNotFoundError:
    print("❌ 找不到文件！请检查路径。")
    exit()

with f:
    for i, line in enumerate(f):
        if i >= 3: break  # 只看前3个，不用多
        
        print(f"========== 第 {i+1} 行数据侦查 ==========")
        try:
            row = json.loads(line)
            
            # 1. 检查键名 (Keys)
            print(f"🔑 包含字段: {list(row.keys())}")
            
            # 2. 检查 Content
            content = row.get('content')
            if content is None:
                print("❌ [致命] content 字段不存在！")
            elif not str(content).strip():
                print("❌ [致命] content 为空字符串！")
            else:
                print(f"✅ content 正常 (长度 {len(content)})")

            # 3. 检查 Embedding
            embed = row.get('embedding')
            if embed is None:
                print("❌ [致命] embedding 字段不存在！")
            else:
                dim = len(embed)
                print(f"📏 向量维度: {dim}")
                if dim != TARGET_DIM:
                    print(f"❌ [致命] 维度不匹配！目标 {TARGET_DIM} vs 实际 {dim}")
                else:
                    print("✅ 维度匹配")

            # 4. 模拟入库判断
            if content and embed and len(embed) == TARGET_DIM:
                print("🎉 结论: 这条数据本应该入库成功！")
            else:
                print("💀 结论: 这条数据会被代码丢弃！")
                
        except json.JSONDecodeError:
            print("❌ JSON 解析失败 (格式错误)")
        except Exception as e:
            print(f"❌ 发生未知错误: {e}")
            
        print("\n")
