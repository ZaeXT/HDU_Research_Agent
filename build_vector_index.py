import os
import json
import math
import asyncio
from pathlib import Path
from typing import List, Dict, Any

from tqdm import tqdm
from openai import AsyncOpenAI

# ========= 基本配置 =========

BASE_OUTPUT_DIR = "hdu_kb"
INDEX_META_PATH = os.path.join(BASE_OUTPUT_DIR, "index_meta_final.jsonl")
VECTOR_INDEX_PATH = os.path.join(BASE_OUTPUT_DIR, "index_vector.jsonl")

# 你自己的 OpenAI 兼容服务
OPENAI_API_BASE = os.environ.get("OPENAI_API_BASE", "https://api.gptgod.online/v1")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la")
EMBED_MODEL = os.environ.get("OPENAI_EMBED_MODEL", "text-embedding-3-small")

if not OPENAI_API_KEY:
    raise RuntimeError("必须先设置 OPENAI_API_KEY 环境变量")

client = AsyncOpenAI(
    api_key=OPENAI_API_KEY,
    base_url=OPENAI_API_BASE,
)

# ========= 切片参数 =========
CHUNK_MAX_CHARS = 400     # 每个切片最大长度（字符）
CHUNK_OVERLAP = 80        # 相邻切片重叠
EMBED_BATCH_SIZE = 64     # 每次请求 embedding 的条数
EMBED_CONCURRENCY = 64     # ⚠️ 并发请求数，想加速就调这个（别一下子太大）


# ========= 工具函数 =========

def read_meta_records(path: str) -> List[Dict[str, Any]]:
    """读取 index_meta_final.jsonl 中的每行记录"""
    records: List[Dict[str, Any]] = []
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"找不到 meta 文件: {path}")

    with p.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                records.append(rec)
            except Exception as e:
                print(f"⚠️ 解析 meta 行失败，跳过: {e}")
    return records


def read_doc_text(rec: Dict[str, Any]) -> str:
    """根据 meta 里的 source_path 读取对应 markdown 全文"""
    src = rec.get("source_path")
    if not src:
        return ""
    try:
        text = Path(src).read_text(encoding="utf-8", errors="ignore")
        return text
    except Exception as e:
        print(f"⚠️ 读取正文失败: {src} | 原因: {e}")
        return ""


def split_into_chunks(text: str, max_chars: int, overlap: int) -> List[str]:
    """按字符数切片（简单粗暴版），用于中文也够用"""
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
        start = end - overlap  # 往回 overlap 的长度

    return chunks


def build_all_chunks(meta_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    根据文档级 metadata + 正文，生成所有用于 embedding 的 chunk。
    每个 chunk 结构示例：
    {
      "id": "docid#chunk-0",
      "doc_id": "...",
      "text": "...",
      "meta": { ... }   # 用于检索时的过滤字段
    }
    """
    chunks: List[Dict[str, Any]] = []
    pbar = tqdm(meta_records, desc="构建文本切片", unit="doc")

    for rec in pbar:
        doc_id = rec["id"]
        text = read_doc_text(rec)
        if not text:
            continue

        doc_chunks = split_into_chunks(text, CHUNK_MAX_CHARS, CHUNK_OVERLAP)
        if not doc_chunks:
            continue

        for idx, ch in enumerate(doc_chunks):
            chunk_id = f"{doc_id}#chunk-{idx}"
            # 你希望在向量搜索时能用来过滤/展示的字段都塞进 meta
            chunks.append(
                {
                    "id": chunk_id,
                    "doc_id": doc_id,
                    "text": ch,
                    "meta": {
                        "source_path": rec.get("source_path"),
                        "source_type": rec.get("source_type"),
                        "url": rec.get("url"),
                        "title": rec.get("title"),
                        "topic": rec.get("topic"),
                        "domain": rec.get("domain"),
                        "doc_type": rec.get("doc_type"),
                        "audience": rec.get("audience"),
                        "department": rec.get("department"),
                        "deadline": rec.get("deadline"),
                        "effective_date_start": rec.get("effective_date_start"),
                        "effective_date_end": rec.get("effective_date_end"),
                        "is_expired": rec.get("is_expired", False),
                        "lang": rec.get("lang", "zh"),
                    },
                }
            )

    pbar.close()
    print(f"🧩 最终生成 chunk 总数: {len(chunks)}")
    return chunks


# ========= 异步 embedding + 写出 =========

async def embed_and_write(chunks: List[Dict[str, Any]]):
    """并发调用 embedding 接口，并写出到 JSONL"""
    out_path = Path(VECTOR_INDEX_PATH)
    if out_path.exists():
        out_path.unlink()

    f_out = out_path.open("a", encoding="utf-8")
    lock = asyncio.Lock()              # 控制写文件 & 进度条
    sem = asyncio.Semaphore(EMBED_CONCURRENCY)

    total = len(chunks)
    pbar = tqdm(total=total, desc="生成 Embedding", unit="chunk")

    async def worker(batch_idx: int, start: int, end: int):
        """处理一个 batch 的 chunk"""
        async with sem:
            batch = chunks[start:end]
            texts = [c["text"] for c in batch]

            try:
                resp = await client.embeddings.create(
                    model=EMBED_MODEL,
                    input=texts,
                )
                vectors = [item.embedding for item in resp.data]
            except Exception as e:
                print(f"⚠️ embedding 调用失败（batch {batch_idx}）: {e}")
                return

            # 先在内存里组装好 JSON 行，再一起写
            lines = []
            for c, vec in zip(batch, vectors):
                rec = {
                    "id": c["id"],
                    "doc_id": c["doc_id"],
                    "embedding": vec,
                    "meta": c["meta"],
                }
                lines.append(json.dumps(rec, ensure_ascii=False))

            async with lock:
                for line in lines:
                    f_out.write(line + "\n")
                f_out.flush()
                pbar.update(len(batch))

    # 创建所有 batch 的任务
    tasks = []
    batch_count = math.ceil(total / EMBED_BATCH_SIZE)
    for b in range(batch_count):
        start = b * EMBED_BATCH_SIZE
        end = min(start + EMBED_BATCH_SIZE, total)
        tasks.append(worker(b, start, end))

    await asyncio.gather(*tasks)

    pbar.close()
    f_out.close()
    print(f"✅ 向量索引已写入: {VECTOR_INDEX_PATH}")


async def build_vector_index_async():
    # 1. 读取文档级 meta
    meta_records = read_meta_records(INDEX_META_PATH)
    print(f"📂 从 {INDEX_META_PATH} 读取到文档级记录数: {len(meta_records)}")

    # 2. 构建所有 chunk
    chunks = build_all_chunks(meta_records)

    # 3. 异步并发生成 embedding 并写出
    await embed_and_write(chunks)


def main():
    asyncio.run(build_vector_index_async())


if __name__ == "__main__":
    main()