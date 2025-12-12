import json

# 你的文件名
FILE_PATH = 'hdu_kb/index_vector.jsonl'
TARGET_DIM = 3072  # 之前代码里设定的维度

print(f"正在检查文件: {FILE_PATH} ...\n")

with open(FILE_PATH, 'r', encoding='utf-8') as f:
    for i, line in enumerate(f):
        if i >= 5: break  # 只看前5行
        
        print(f"--- 第 {i+1} 行检查 ---")
        try:
            row = json.loads(line)
            
            # 1. 检查 embedding 是否存在
            if 'embedding' not in row:
                print("❌ 失败: 缺少 'embedding' 字段")
                continue
                
            embed = row['embedding']
            
            # 2. 检查维度
            actual_dim = len(embed)
            print(f"ℹ️ 数据维度: {actual_dim}")
            
            if actual_dim != TARGET_DIM:
                print(f"❌ 失败: 维度不匹配！代码设定 {TARGET_DIM}，实际数据 {actual_dim}")
            else:
                print("✅ 维度检查通过")
                
            # 3. 检查 chunk_id
            if 'chunk_id' not in row:
                print(f"⚠️ 警告: 缺少 'chunk_id' (代码会尝试自动生成)")
            else:
                print(f"✅ ID 正常: {row['chunk_id']}")

        except json.JSONDecodeError:
            print("❌ 失败: JSON 格式解析错误")
        except Exception as e:
            print(f"❌ 失败: 发生未知错误 -> {e}")
        print("\n")
