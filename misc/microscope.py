import json
import pprint

# 尝试打开文件
try:
    f = open('hdu_kb/index_vector.jsonl', 'r', encoding='utf-8')
except:
    try:
        f = open('index_vector.jsonl', 'r', encoding='utf-8')
    except:
        print("❌ 找不到文件！")
        exit()

print("正在读取第一行数据...\n")
line = f.readline()

try:
    data = json.loads(line)
    print("✅ JSON 解析成功！结构如下：\n")
    
    # 漂亮的打印出所有层级
    pprint.pprint(data, indent=2, compact=True)
    
    print("\n" + "="*50)
    
    # 帮我不看 Embedding（太长了），只看其他的
    if 'embedding' in data:
        data['embedding'] = "<已隐藏 1536 维向量>"
    elif 'vectors' in data:
        data['vectors'] = "<已隐藏向量>"
        
    print("\n🔍 简化版结构 (不含向量):")
    pprint.pprint(data, indent=2)

except Exception as e:
    print(f"❌ 解析失败: {e}")
