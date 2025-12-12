import json

meta_path = "hdu_kb/index_meta_llm_expired.jsonl"

def load_meta():
    docs = []
    with open(meta_path, "r", encoding="utf-8") as f:
        for line in f:
            docs.append(json.loads(line))
    return docs

docs = load_meta()

# 示例：教务 + 本科生 + 未过期 + 通知公告
candidates = [
    d for d in docs
    if d["domain"] == "教务"
    and "本科生" in d["audience"]
    and not d["is_expired"]
    and "通知公告" in d["doc_type"]
]

print("匹配数量:", len(candidates))
for d in candidates[:5]:
    print(d["title"], d["url"])