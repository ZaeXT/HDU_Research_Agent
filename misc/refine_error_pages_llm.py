import os
import json
import asyncio
from pathlib import Path
from typing import Dict, Any, List

from tqdm import tqdm
from openai import AsyncOpenAI

# ========== 基本配置 ==========

BASE_OUTPUT_DIR = "hdu_kb"

INDEX_CLEAN_IN = os.path.join(BASE_OUTPUT_DIR, "index_meta_clean.jsonl")
INDEX_ERROR_IN = os.path.join(BASE_OUTPUT_DIR, "index_meta_error_pages.jsonl")

INDEX_CLEAN_OUT = os.path.join(BASE_OUTPUT_DIR, "index_meta_clean_v2.jsonl")
INDEX_ERROR_OUT = os.path.join(BASE_OUTPUT_DIR, "index_meta_error_pages_v2.jsonl")

LLM_BASE_URL = os.environ.get("OPENAI_API_BASE", "https://api.gptgod.online/v1")
LLM_API_KEY = os.environ.get("OPENAI_API_KEY", "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la")
LLM_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5-nano")

if not LLM_API_KEY:
    raise RuntimeError("必须先在环境变量中设置 OPENAI_API_KEY")

client = AsyncOpenAI(
    api_key=LLM_API_KEY,
    base_url=LLM_BASE_URL,
)


def read_md_head(path: str, max_chars: int = 800) -> str:
    """读对应 markdown 文件的前 max_chars 个字符"""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    return text[:max_chars]


SYSTEM_PROMPT = """
你是一个负责区分“真正的 HTTP/权限错误页面”和“正常网页/文章”的助手。

【错误页面的典型特征】
- 页面只包含类似于：
  - “403 禁止访问”
  - “访问被拦截，需联系管理员”
  - “HTTP 500 服务器错误”
  - “服务暂时不可用，请稍后再试”
  - “您没有权限访问该页面”
  - “页面无法访问 / 网页无法访问”
- 主要内容是系统错误提示、权限提示、维护提示、网关错误等；
- 不含实际的业务通知、政策内容、办事信息、新闻报道等。

【不是错误页面的情况】
- 虽然提到了“500 错误”“403 错误”“HTTP 错误”等，但属于：
  - 教程、说明、排错指南；
  - 通知公告、新闻报道、结果公示；
  - 只是在文中引用了错误码，而不是页面本身报错。
- 如果有明确的标题/主题、正文段落，说明业务内容，就视为正常页面。

【输出要求】
- 只输出一个 JSON 对象，不要有其他文字。
- 字段：
  - is_error_page: boolean
    - true 表示这是“错误提示页面”（无实际业务内容）
    - false 表示是正常文章/通知/说明等
  - reason: string
    - 简短中文说明理由，不超过 50 字

如果无法确定，倾向于认为 false（不是错误页）。
""".strip()


async def llm_judge_error_page(rec: Dict[str, Any]) -> Dict[str, Any]:
    """
    用 LLM 重新判断：这条记录是否真的是“错误页”。
    重点参考 topic，但也附带 title/url/正文开头。
    """
    source_path = rec.get("source_path", "")
    body_head = read_md_head(source_path, max_chars=800)

    user_obj = {
        "title": rec.get("title", ""),
        "topic": rec.get("topic", ""),
        "url": rec.get("url", ""),
        "body_head": body_head,
        "meta": {
            "domain": rec.get("domain"),
            "doc_type": rec.get("doc_type"),
            "audience": rec.get("audience"),
        },
    }

    try:
        resp = await client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "请判断下面这个页面是否是“真正的错误提示页面”：\n\n"
                        + json.dumps(user_obj, ensure_ascii=False)
                    ),
                },
            ],
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        raw = resp.choices[0].message.content
        data = json.loads(raw)
        return {
            "is_error_page": bool(data.get("is_error_page", False)),
            "reason": data.get("reason", ""),
        }
    except Exception as e:
        print(f"⚠️ LLM 判断错误页失败: {e}")
        # 保守：维持原有“错误页”标签，避免误放进 clean
        return {
            "is_error_page": True,
            "reason": "LLM 调用失败，保持为错误页",
        }


async def refine_error_pages_async(concurrency: int = 32):
    # 1. 读 clean / error 两个文件
    clean_path = Path(INDEX_CLEAN_IN)
    err_path = Path(INDEX_ERROR_IN)

    if not clean_path.exists():
        raise FileNotFoundError(f"找不到 index_meta_clean.jsonl: {INDEX_CLEAN_IN}")
    if not err_path.exists():
        raise FileNotFoundError(f"找不到 index_meta_error_pages.jsonl: {INDEX_ERROR_IN}")

    clean_records: List[Dict[str, Any]] = []
    error_records: List[Dict[str, Any]] = []

    with clean_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                clean_records.append(json.loads(line))
            except Exception as e:
                print(f"⚠️ 解析 clean 行失败，跳过: {e}")

    with err_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                error_records.append(json.loads(line))
            except Exception as e:
                print(f"⚠️ 解析 error 行失败，跳过: {e}")

    print(f"✅ 当前 clean 记录数: {len(clean_records)}")
    print(f"🚫 当前 error 记录数: {len(error_records)}")

    if not error_records:
        print("没有错误页可复核，直接退出。")
        return

    # 2. 并发让 LLM 重新判断所有 error_records
    sem = asyncio.Semaphore(concurrency)
    llm_results: Dict[str, Dict[str, Any]] = {}

    pbar = tqdm(total=len(error_records), desc="LLM 复核错误页", unit="doc")

    async def worker(rec: Dict[str, Any]):
        nonlocal llm_results
        async with sem:
            doc_id = rec.get("id")
            res = await llm_judge_error_page(rec)
            llm_results[doc_id] = res
            pbar.update(1)

    await asyncio.gather(*(worker(r) for r in error_records))
    pbar.close()

    # 3. 按 LLM 结果拆分：留在 error / 召回到 clean
    new_error_records: List[Dict[str, Any]] = []
    recovered_records: List[Dict[str, Any]] = []

    for rec in error_records:
        doc_id = rec.get("id")
        extra = llm_results.get(doc_id) or {"is_error_page": True, "reason": "无 LLM 结果，保持为错误页"}

        rec["llm_error_check_is_error_page"] = extra["is_error_page"]
        rec["llm_error_check_reason"] = extra["reason"]

        if extra["is_error_page"]:
            # 仍然认为是错误页
            rec["is_error_page"] = True
            new_error_records.append(rec)
        else:
            # 被召回，视为正常文档
            rec["is_error_page"] = False
            recovered_records.append(rec)

    print(f"🔁 LLM 复核后仍为错误页的数量: {len(new_error_records)}")
    print(f"🧾 从错误集中“召回”的文档数量: {len(recovered_records)}")

    # 4. 写出新的 clean / error
    clean_out_path = Path(INDEX_CLEAN_OUT)
    error_out_path = Path(INDEX_ERROR_OUT)

    if clean_out_path.exists():
        clean_out_path.unlink()
    if error_out_path.exists():
        error_out_path.unlink()

    with clean_out_path.open("w", encoding="utf-8") as f_clean:
        # 原 clean + recovered
        for rec in clean_records + recovered_records:
            f_clean.write(json.dumps(rec, ensure_ascii=False) + "\n")

    with error_out_path.open("w", encoding="utf-8") as f_err:
        for rec in new_error_records:
            f_err.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"✅ 新的 clean 索引已写入: {INDEX_CLEAN_OUT}")
    print(f"✅ 新的 error 索引已写入: {INDEX_ERROR_OUT}")


def main():
    asyncio.run(refine_error_pages_async(concurrency=16))  # 并发可按 QPS 调


if __name__ == "__main__":
    main()