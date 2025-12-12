import os
import json
from tqdm import tqdm

# ================= 配置 =================
DATA_DIR = "hdu_kb"
RETRY_LIST_FILE = "retry_list.json"

# 你提供的精准特征块（选几行最具代表性的即可，不用全匹配，防止空格差异）
SIGNATURES = [
    "./images/login-page/UsernamePassword.png",
    "dingDingQr",
    "corpwechatQr",
    "smsLogin"
]

def is_garbage(content):
    """
    只有当所有特征都存在时，才认定为特定登录页
    """
    for sig in SIGNATURES:
        if sig not in content:
            return False
    return True

def extract_meta(content, file_path):
    """从 Markdown 头部提取 URL 和 标题"""
    lines = content.split('\n')
    url = ""
    title = ""
    for line in lines[:10]:
        if line.startswith("# 来源："):
            url = line.replace("# 来源：", "").strip()
        if line.startswith("# 标题："):
            title = line.replace("# 标题：", "").strip()
    
    return {
        "url": url,
        "file_path": file_path,
        "title": title
    }

def main():
    tasks = []
    deleted_count = 0
    
    files_to_check = []
    for root, dirs, files in os.walk(DATA_DIR):
        for file in files:
            if file.endswith(".md"):
                files_to_check.append(os.path.join(root, file))
    
    print(f"🕵️‍♂️ 开始扫描 {len(files_to_check)} 个文件...")
    
    for fpath in tqdm(files_to_check):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                content = f.read()
            
            if is_garbage(content):
                # 1. 记录信息
                meta = extract_meta(content, fpath)
                if meta['url']: # 只有能提取出 URL 的才值得重试
                    tasks.append(meta)
                
                # 2. 删除文件
                # 必须先关掉文件句柄再删，with open 块结束后自动关闭
                # 但为了安全，我们在循环外删，或者在这里直接 os.remove
                # 这里 with 块还没结束，不能删自己？
                # 不，读取内容到内存后，文件其实已经可以操作了，但最好放在 with 外面
                pass 
                
        except Exception:
            continue

    # 执行删除
    print(f"🗑️ 正在删除 {len(tasks)} 个失效文件...")
    for item in tasks:
        try:
            if os.path.exists(item['file_path']):
                os.remove(item['file_path'])
                deleted_count += 1
        except:
            pass
            
    # 保存重试列表
    with open(RETRY_LIST_FILE, "w", encoding="utf-8") as f:
        json.dump(tasks, f, ensure_ascii=False, indent=2)
        
    print(f"\n✅ 清洗完成！")
    print(f"   删除数量: {deleted_count}")
    print(f"   已生成重试列表: {RETRY_LIST_FILE} (共 {len(tasks)} 条)")
    print("👉 请进行第二步：更新 Cookie 并运行 step2_recrawl.py")

if __name__ == "__main__":
    main()
