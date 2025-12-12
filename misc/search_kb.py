import os
import json
from typing import List, Dict

import faiss
import numpy as np
from sentence_transformers import SentenceTransformer
from rich import print
from rich.console import Console
from rich.panel import Panel

INDEX_DIR = "kb_index"

console = Console()


def load_index():
    index_path = os.path.join(INDEX_DIR, "kb.faiss")
    meta_path = os.path.join(INDEX_DIR, "metadata.jsonl")
    cfg_path = os.path.join(INDEX_DIR, "config.json")

    if not (os.path.exists(index_path) and os.path.exists(meta_path) and os.path.exists(cfg_path)):
        raise FileNotFoundError("索引文件不完整，请先运行 build_index.py")

    index = faiss.read_index(index_path)

    metadatas: List[Dict] = []
    with open(meta_path, "r", encoding="utf-8") as f:
        for line in f:
            metadatas.append(json.loads(line))

    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    return index, metadatas, cfg


def main():
    index, metadatas, cfg = load_index()
    model_name = cfg["embedding_model"]

    print(f"[green]✅ 已加载索引，chunk 数: {len(metadatas)}，模型: {model_name}[/]")

    model = SentenceTransformer(model_name)

    while True:
        q = console.input("\n[bold magenta]🔍 输入查询（q 退出）：[/] ").strip()
        if q.lower() in ("q", "quit", "exit"):
            break
        if not q:
            continue

        q_emb = model.encode(
            [q],
            convert_to_numpy=True,
            normalize_embeddings=True,
        ).astype("float32")

        top_k = 10
        scores, idxs = index.search(q_emb, top_k)
        scores = scores[0]
        idxs = idxs[0]

        print(f"[cyan]Top {top_k} 结果：[/]")
        for rank, (score, idx) in enumerate(zip(scores, idxs), start=1):
            if idx < 0:
                continue
            meta = metadatas[idx]
            title = meta.get("title") or "(无标题)"
            cat = meta.get("category") or meta.get("doc_type")
            src = meta.get("source", "")
            path = meta.get("path", "")
            chunk_preview = meta.get("chunk_text_preview", "")

            panel_title = f"[{rank}] {title}  [dim]({cat})[/]"
            body_lines = []

            if src:
                body_lines.append(f"[dim]来源：{src}[/]")
            body_lines.append(f"[dim]文件：{path}[/]")
            body_lines.append(f"[dim]chunk#{meta.get('chunk_index')}[/]")
            body_lines.append("")
            body_lines.append(chunk_preview)

            console.print(
                Panel(
                    "\n".join(body_lines),
                    title=panel_title,
                    subtitle=f"score={score:.4f}",
                    expand=False,
                )
            )

    print("[bold green]👋 退出检索。[/]")


if __name__ == "__main__":
    main()