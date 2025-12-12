import os
import re
import json
import asyncio
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List

from tqdm import tqdm
from openai import AsyncOpenAI

# ========= 基本配置 =========

BASE_OUTPUT_DIR = "hdu_kb"
INDEX_INPUT = os.path.join(BASE_OUTPUT_DIR, "index_meta.jsonl")
INDEX_OUTPUT = os.path.join(BASE_OUTPUT_DIR, "index_meta_llm_expired.jsonl")

LLM_BASE_URL = os.environ.get("OPENAI_API_BASE", "https://api.gptgod.online/v1")
LLM_API_KEY = os.environ.get("OPENAI_API_KEY", "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la")
LLM_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5-nano")

if not LLM_API_KEY:
    raise RuntimeError("必须先在环境变量中设置 OPENAI_API_KEY")

client = AsyncOpenAI(
    api_key=LLM_API_KEY,
    base_url=LLM_BASE_URL,
)

NOW = datetime.now()
CURRENT_DATE_STR = NOW.strftime("%Y-%m-%d")
CURRENT_YEAR = NOW.year

SYSTEM_PROMPT = f"""
你是一个高校校园信息分类与时效性判断助手。

当前日期是 {CURRENT_DATE_STR}，也就是 {CURRENT_YEAR} 年。
请根据给定的“标题、正文前几百字、已有元数据”来判断文档在现在是否已经明显过时。

【“明显过时”的典型情况】
- 明确针对往届学生（如：2016级、2017级、2018届）的选课安排、毕业论文安排、报名通知等；
- 明确是某一年度的活动通知/报名（例如 2016 年某项活动的“报名通知”）；
- 已经结束很多年的评奖结果、公示结果、拟录取名单等；
- 明确写明适用学年/学期，并且时间显然早于当前时间很多年；

【不算过时，或保守处理的情况】
- 制度性文件、长期有效的管理办法、实施细则；
- 没有具体年份/届别信息，或者虽然有日期但看起来像长期有效的规定；
- 无法明确判断时，请倾向于认为“不过期”。

【输出要求】
请严格输出一个 JSON 对象（不要输出其他文字），包含字段：

- llm_is_expired: boolean
  - true 表示这篇文档在当前日期下可以认为“已经过时”
  - false 表示不认为已经过时（可能仍然有参考价值）
- reason: string
  - 用简短中文解释为什么（不超过 50 字）

如果无法判断，请输出：
{{ "llm_is_expired": false, "reason": "无法确定是否过期，保守认为不过期" }}
""".strip()


def read_md_head(path: str, max_chars: int = 500) -> str:
    """读对应 markdown 文件的前 max_chars 个字符"""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    return text[:max_chars]


def rule_maybe_expired(rec: Dict[str, Any]) -> bool:
    """
    规则筛一遍“高度可疑的过期文档”，命中的才丢给 LLM。

    改进点：
    1）凡是标题/主题里带“2016级/2017届/2014-2015学年”这类明显往届信息的一律作为候选，
       不再要求 doc_type 必须是通知公告等。
    2）支持“2014-2015学年”这种区间格式；
    3）支持文号里的「〔2017〕」；
    4）URL 中出现旧年份路径也会当成候选。

    阈值：当前年 (CURRENT_YEAR) 往前至少 3 年认为“明显旧”（比如现在 2025，则 <= 2022 视为候选）。
    """

    doc_types = rec.get("doc_type") or []
    title = rec.get("title", "") or ""
    topic = rec.get("topic", "") or ""
    url = rec.get("url", "") or ""
    text = f"{title} {topic}"

    # 辅助：匹配 pattern 里的年份，判断是否 <= CURRENT_YEAR - 3
    def has_old_year(pattern: str, s: str, threshold_year: int = CURRENT_YEAR - 3) -> bool:
        for m in re.finditer(pattern, s):
            try:
                y = int(m.group(1))
            except Exception:
                continue
            if 2000 <= y <= threshold_year:
                return True
        return False

    # ==== 1) “2016级 / 2018届” 这种，直接当候选，不看 doc_type ====
    # 例如：2016级本科专业培养方案
    if has_old_year(r"(20\d{2})[级届]", text):
        return True

    # ==== 2) “2014-2015学年” 这种区间 ====
    # 例如：2014-2015学年第一学期公办本科课程安排表
    for m in re.finditer(r"(20\d{2})-(20\d{2})学年", text):
        y1 = int(m.group(1))
        y2 = int(m.group(2))
        # 只要学年区间的结束年份明显早于当前学年，就当候选
        if y2 <= CURRENT_YEAR - 1:
            return True

    # ==== 3) URL 里出现学年区间，也当候选 ====
    # 例如 URL 中带 /2014-2015/
    for m in re.finditer(r"(20\d{2})-(20\d{2})", url):
        y1 = int(m.group(1))
        y2 = int(m.group(2))
        if y2 <= CURRENT_YEAR - 1:
            return True

    # ===== 下面这些保留原来的“只对强时效 doc_type 检查”的逻辑 =====
    if not any(dt in ["通知公告", "办事指南", "结果公示", "FAQ"] for dt in doc_types):
        # 对非强时效类型，不再继续往下判断（上面的“级/届/学年”已经单独放行）
        return False

    # ==== 4) “2016年 / 2018年” 这种年份 ====
    if has_old_year(r"(20\d{2})年", text):
        return True

    # ==== 5) 文号里的「〔2017〕」 ====
    # 例如：杭电本〔2017〕220号
    if has_old_year(r"〔(20\d{2})〕", text):
        return True

    # ==== 6) URL 路径里的年份，如 /2014/、/2017/ ====
    for m in re.finditer(r"/(20\d{2})/", url):
        y = int(m.group(1))
        if 2000 <= y <= CURRENT_YEAR - 3:
            return True

    return False



async def llm_judge_expired(title: str, body_head: str, meta: Dict[str, Any]) -> Dict[str, Any]:
    """让 LLM 根据标题 + 正文 + 之前的 metadata 判断是否过期。"""
    user_obj = {
        "title": title,
        "body_head": body_head,
        "meta": {
            "url": meta.get("url"),
            "domain": meta.get("domain"),
            "doc_type": meta.get("doc_type"),
            "audience": meta.get("audience"),
            "deadline": meta.get("deadline"),
            "effective_date_start": meta.get("effective_date_start"),
            "effective_date_end": meta.get("effective_date_end"),
            "topic": meta.get("topic"),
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
                        "下面是需要判断是否已过时的文档信息：\n\n"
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
            "llm_is_expired": bool(data.get("llm_is_expired", False)),
            "reason": data.get("reason", ""),
        }
    except Exception as e:
        print(f"⚠️ LLM 过期判断失败: {e}")
        return {
            "llm_is_expired": False,
            "reason": "LLM 调用失败，保守认为不过期",
        }


async def refine_expired_async():
    # 1. 读原始 index
    in_path = Path(INDEX_INPUT)
    if not in_path.exists():
        raise FileNotFoundError(f"找不到 index 文件: {INDEX_INPUT}")

    records: List[Dict[str, Any]] = []
    with in_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                records.append(rec)
            except Exception as e:
                print(f"⚠️ 解析行失败，跳过: {e}")

    print(f"📂 index_meta.jsonl 中记录数: {len(records)}")

    # 2. 先用 is_expired 过滤一遍，只看“规则认为没过期”的
    not_expired = [r for r in records if not r.get("is_expired", False)]
    print(f"🟢 规则层面标记为未过期的记录数: {len(not_expired)}")

    # 3. 在未过期中继续做“规则怀疑已过期”的筛选
    candidates = [r for r in not_expired if rule_maybe_expired(r)]
    print(f"🧐 规则筛选后需要 LLM 二次判断的数量: {len(candidates)}")

    if not candidates:
        print("✅ 规则过滤后没有需要 LLM 进一步判断的文档，无需处理。")
        # 直接 copy 一份 output
        out_path = Path(INDEX_OUTPUT)
        with out_path.open("w", encoding="utf-8") as f_out:
            for rec in records:
                f_out.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"📝 已原样写出到: {INDEX_OUTPUT}")
        return

    # 4. 并发跑 LLM
    CONCURRENCY = 32  # ⚙️ 这里可以调高/调低并发数
    sem = asyncio.Semaphore(CONCURRENCY)
    llm_results: Dict[str, Dict[str, Any]] = {}

    pbar = tqdm(total=len(candidates), desc="LLM 二次过期判断", unit="doc")

    async def worker(rec: Dict[str, Any]):
        nonlocal llm_results
        async with sem:
            doc_id = rec["id"]
            title = rec.get("title") or Path(rec["source_path"]).stem
            body_head = read_md_head(rec["source_path"], max_chars=500)

            res = await llm_judge_expired(title, body_head, rec)
            llm_results[doc_id] = res
            pbar.update(1)

    await asyncio.gather(*(worker(r) for r in candidates))
    pbar.close()

    # 5. 写新 index（合并 llm_is_expired）
    out_path = Path(INDEX_OUTPUT)
    if out_path.exists():
        out_path.unlink()

    with out_path.open("w", encoding="utf-8") as f_out:
        for rec in records:
            doc_id = rec["id"]
            extra = llm_results.get(doc_id)

            if extra:
                rec["llm_is_expired"] = extra["llm_is_expired"]
                rec["llm_expired_reason"] = extra["reason"]
                # 组合拳：只要任一层认为过期，就算过期
                rec["is_expired"] = rec.get("is_expired", False) or extra["llm_is_expired"]

            f_out.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"✅ 已输出新的 index（含 llm_is_expired）到: {INDEX_OUTPUT}")


def main():
    asyncio.run(refine_expired_async())


if __name__ == "__main__":
    main()