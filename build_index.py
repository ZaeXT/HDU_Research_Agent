import os
import re
import json
from pathlib import Path
from typing import List, Dict

import faiss
import numpy as np
from sentence_transformers import SentenceTransformer
from rich import print

BASE_OUTPUT_DIR = "hdu_kb"
PAGES_DIR = os.path.join(BASE_OUTPUT_DIR, "pages")
ATTACH_DIR = os.path.join(BASE_OUTPUT_DIR, "attachments")

INDEX_DIR = "kb_index"
os.makedirs(INDEX_DIR, exist_ok=True)

# 多语种小模型，足够做检索用
EMBEDDING_MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

# chunk 参数
MAX_CHARS_PER_CHUNK = 500
CHUNK_OVERLAP = 100


def log(msg: str):
    print(msg)


def iter_markdown_files(root_dir: str, doc_type: str):
    """
    遍历 root_dir 下所有 .md
    doc_type: 'page' / 'attachment'
    """
    root = Path(root_dir)
    if not root.exists():
        return

    for p in root.rglob("*.md"):
        if not p.is_file():
            continue
        yield p, doc_type


META_PATTERNS = {
    "source": re.compile(r"^#\s*来源：(.+)$"),
    "title": re.compile(r"^#\s*标题：(.+)$"),
    "department": re.compile(r"^#\s*部门：(.+)$"),
    "category": re.compile(r"^#\s*分类：(.+)$"),
    "depth": re.compile(r"^#\s*深度：(.+)$"),
}


def parse_md_file(path: Path, doc_type: str) -> Dict:
    """
    解析 markdown：
    - 头部元信息（来源/标题/部门/分类/深度）
    - 正文内容
    """
    text = path.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()

    meta = {
        "source": "",
        "title": "",
        "department": "",
        "category": "",
        "depth": "",
        "path": str(path),
        "doc_type": doc_type,
    }

    body_lines: List[str] = []
    in_header = True

    for line in lines:
        stripped = line.strip()
        if in_header and stripped.startswith("#"):
            matched = False
            for k, pat in META_PATTERNS.items():
                m = pat.match(stripped)
                if m:
                    meta[k] = m.group(1).strip()
                    matched = True
                    break
            if not matched:
                # 不是我们定义的 meta，就视为正文开始
                in_header = False
                body_lines.append(line)
        else:
            in_header = False
            body_lines.append(line)

    body = "\n".join(body_lines).strip()

    # 有些附件 md 是我们生成的格式，保留“本地文件”那一行也没问题
    return {
        "meta": meta,
        "text": body,
    }


def chunk_text(text: str, max_chars: int = MAX_CHARS_PER_CHUNK, overlap: int = CHUNK_OVERLAP):
    """
    简单按字符切 chunk（对中文也 OK）
    """
    text = text.strip()
    if not text:
        return []

    chunks = []
    start = 0
    length = len(text)
    while start < length:
        end = min(start + max_chars, length)
        chunk = text[start:end]
        chunks.append(chunk)
        if end == length:
            break
        start = end - overlap
    return chunks


def main():
    log("[bold cyan]🚀 开始构建 KB 索引...[/]")
    
    # 🔍 Debug: 看看实际扫描的目录和 .md 数量
    from pathlib import Path
    for root, doc_type in [(PAGES_DIR, "page"), (ATTACH_DIR, "attachment")]:
        p = Path(root)
        log(f"📁 准备扫描目录 ({doc_type}): {p.resolve()}")
        if not p.exists():
            log(f"⚠️ 目录不存在: {p.resolve()}")
        else:
            md_files = list(p.rglob("*.md"))
            log(f"✅ 目录存在: {p.resolve()}，其中 .md 文件数: {len(md_files)}")
            # 可以顺便打印前几个文件看一下
            for sample in md_files[:5]:
                log(f"  - {sample}")

    # 1. 收集所有文档
    docs = []
    for root, doc_type in [(PAGES_DIR, "page"), (ATTACH_DIR, "attachment")]:
        for p, dt in iter_markdown_files(root, doc_type):
            parsed = parse_md_file(p, dt)
            docs.append(parsed)

    log(f"[green]📄 文档总数: {len(docs)}（pages + attachments）[/]")

    # 2. 切 chunk + 建立样本列表
    all_texts: List[str] = []
    all_metadatas: List[Dict] = []

    for doc in docs:
        meta = doc["meta"]
        text = doc["text"]

        chunks = chunk_text(text)
        if not chunks:
            continue

        for i, chunk in enumerate(chunks):
            all_texts.append(chunk)
            chunk_meta = meta.copy()
            chunk_meta["chunk_index"] = i
            chunk_meta["chunk_text_preview"] = chunk[:120].replace("\n", " ")
            all_metadatas.append(chunk_meta)

    log(f"[green]🔹 总 chunk 数: {len(all_texts)}[/]")

    if not all_texts:
        log("[red]❌ 没有可索引的文本 chunk，终止。[/]")
        return

    # 3. 生成向量
    log("[cyan]🧠 加载向量模型...[/]")
    model = SentenceTransformer(EMBEDDING_MODEL_NAME)

    log("[cyan]🧮 开始编码所有 chunk...[/]")
    embeddings = model.encode(
        all_texts,
        batch_size=64,
        show_progress_bar=True,
        convert_to_numpy=True,
        normalize_embeddings=True,
    )

    dim = embeddings.shape[1]
    log(f"[green]✅ 向量维度: {dim}[/]")

    # 4. 构建 FAISS index
    index = faiss.IndexFlatIP(dim)  # 余弦相似度（normalize 后的内积）
    index.add(embeddings.astype("float32"))
    log(f"[green]✅ 已加入向量数: {index.ntotal}[/]")

    # 5. 保存 index + metadata + 模型名
    faiss.write_index(index, os.path.join(INDEX_DIR, "kb.faiss"))
    with open(os.path.join(INDEX_DIR, "metadata.jsonl"), "w", encoding="utf-8") as f:
        for m in all_metadatas:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")

    cfg = {
        "embedding_model": EMBEDDING_MODEL_NAME,
        "dim": dim,
        "total_chunks": len(all_texts),
    }
    with open(os.path.join(INDEX_DIR, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

    log("[bold green]\n🎉 KB 索引构建完成！[/]")
    log(f"📁 索引目录: {INDEX_DIR}")


if __name__ == "__main__":
    main()