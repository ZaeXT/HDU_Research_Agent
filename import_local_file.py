import os
import shutil
import uuid
import time
import hashlib
import subprocess
import pdfplumber
from docx import Document
from openpyxl import load_workbook
from tqdm import tqdm
from pymilvus import connections, Collection
from openai import OpenAI

# ================= 配置区 =================
SOURCE_DIR = "/Users/akaze/Documents/QA_Source"
TARGET_KB_DIR = "hdu_kb/manual_import"
COLLECTION_NAME = "school_knowledge_lite"
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la" # 你的 Key
BASE_URL = "https://api.gptgod.online/v1"
SOFFICE_PATH = "/Applications/LibreOffice.app/Contents/MacOS/soffice"

# 切片配置
CHUNK_SIZE = 800  # 每个切片约 800 字
OVERLAP = 150     # 重叠 150 字 (防止上下文断在句子里)

# 连接
connections.connect("default", host="localhost", port="19530")
collection = Collection(COLLECTION_NAME)
client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

# ================= 解析工具 (保持不变) =================
def convert_to_pdf(input_path):
    out_dir = os.path.dirname(input_path)
    cmd = [SOFFICE_PATH, "--headless", "--convert-to", "pdf", "--outdir", out_dir, input_path]
    try:
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pdf_path = os.path.splitext(input_path)[0] + ".pdf"
        if os.path.exists(pdf_path): return pdf_path
    except: pass
    return None

def extract_text(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    text = ""
    print(f"📄 解析文件: {os.path.basename(file_path)}")
    try:
        if ext == ".pdf":
            with pdfplumber.open(file_path) as pdf:
                for p in pdf.pages: text += (p.extract_text() or "") + "\n"
        elif ext == ".docx":
            doc = Document(file_path)
            lines = [p.text for p in doc.paragraphs if p.text.strip()]
            for t in doc.tables:
                for r in t.rows:
                    lines.append("|".join([c.text.strip() for c in r.cells]))
            text = "\n".join(lines)
        elif ext in [".xlsx", ".xls"]:
            wb = load_workbook(file_path, data_only=True)
            lines = []
            for s in wb.worksheets:
                for r in s.iter_rows(values_only=True):
                    cells = [str(c) for c in r if c]
                    if cells: lines.append(" | ".join(cells))
            text = "\n".join(lines)
        elif ext == ".doc":
            pdf = convert_to_pdf(file_path)
            if pdf: 
                text = extract_text(pdf)
                os.remove(pdf)
        elif ext in [".txt", ".md"]:
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                text = f.read()
    except Exception as e:
        print(f"解析失败 {os.path.basename(file_path)}: {e}")
    return text.strip()

# ================= 核心：切片逻辑 =================

def split_text(text, chunk_size, overlap):
    """简单的滑动窗口切片"""
    if len(text) <= chunk_size:
        return [text]
    
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        # 尽量在换行符处截断，防止切断句子
        if end < len(text):
            # 往回找最近的换行符
            next_newline = text.rfind('\n', start, end)
            if next_newline != -1 and next_newline > start + chunk_size // 2:
                end = next_newline + 1
        
        chunk = text[start:end]
        chunks.append(chunk)
        start = end - overlap # 回退一点，形成重叠
    return chunks

def process_and_import():
    if not os.path.exists(TARGET_KB_DIR):
        os.makedirs(TARGET_KB_DIR)
        
    files = []
    for root, dirs, filenames in os.walk(SOURCE_DIR):
        for f in filenames:
            if not f.startswith(".") and f.lower().endswith(tuple(['.pdf','.docx','.doc','.xlsx','.xls','.txt','.md'])):
                files.append(os.path.join(root, f))
                
    print(f"🚀 发现 {len(files)} 个新文件，准备切片导入...")
    
    total_chunks = 0
    
    for src_path in tqdm(files, desc="Processing Files"):
        filename = os.path.basename(src_path)
        
        # 1. 解析全量文本
        full_content = extract_text(src_path)
        if len(full_content) < 10: continue
            
        # 2. 执行切片
        chunks = split_text(full_content, CHUNK_SIZE, OVERLAP)
        
        file_base_hash = hashlib.md5(filename.encode()).hexdigest()
        
        # 3. 遍历切片处理
        for i, chunk_text in enumerate(chunks):
            # 构造子文件名：hash_part_0.md
            part_filename = f"{file_base_hash}_part_{i}.md"
            target_path = os.path.join(TARGET_KB_DIR, part_filename)
            
            # 构造 Markdown (包含元数据，方便 Agent 知道这是哪个文件的哪一部分)
            md_content = f"""# 来源：本地导入
# 标题：{filename} (片段 {i+1}/{len(chunks)})
# 原始文件：{filename}
# 导入时间：{time.strftime("%Y-%m-%d")}

{chunk_text}
"""
            # 写入小文件
            with open(target_path, "w", encoding="utf-8") as f:
                f.write(md_content)
            
            # 4. 生成向量 (用切片内容生成)
            try:
                # 拼上标题，增加语义关联
                embed_input = f"{filename}\n\n{chunk_text}"
                resp = client.embeddings.create(
                    input=embed_input[:2000], 
                    model="text-embedding-3-small"
                )
                vec = resp.data[0].embedding
            except:
                continue
            
            # 5. 存入 Milvus
            new_id = str(uuid.uuid4())
            meta = {
                "title": f"{filename} (Part {i+1})", # 标题带上 Part
                "url": "local_file",
                "source_path": target_path,
                "is_manual": True,
                "parent_file": filename
            }
            
            collection.insert([
                [new_id],
                [vec],
                [f"{filename} (Part {i+1})"], # title
                [""],       # url
                [target_path], # path
                [meta]
            ])
            total_chunks += 1
        
    collection.flush()
    print(f"\n🎉 导入完成！")
    print(f"   原文件数: {len(files)}")
    print(f"   切片总数: {total_chunks}")
    print("   Milvus 索引已更新。")
    
    # 优化索引
    index_params = {"metric_type": "COSINE", "index_type": "HNSW", "params": {"M": 16, "efConstruction": 200}}
    collection.create_index(field_name="embedding", index_params=index_params)

if __name__ == "__main__":
    process_and_import()
