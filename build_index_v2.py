import asyncio
import os
import re
import json
import hashlib
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List

from tqdm import tqdm
from openai import AsyncOpenAI

# ================== 基本配置 ==================

BASE_OUTPUT_DIR = "hdu_kb"
PAGES_DIR = os.path.join(BASE_OUTPUT_DIR, "pages")
ATTACH_DIR = os.path.join(BASE_OUTPUT_DIR, "attachments")
INDEX_OUTPUT = os.path.join(BASE_OUTPUT_DIR, "index_meta.jsonl")

LLM_BASE_URL = os.environ.get("OPENAI_API_BASE", "https://api.gptgod.online/v1")
LLM_API_KEY = os.environ.get("OPENAI_API_KEY", "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la")  # 记得环境变量里配好
LLM_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5-nano")

if not LLM_API_KEY:
    raise RuntimeError("必须先在环境变量中设置 OPENAI_API_KEY")

client = AsyncOpenAI(
    api_key=LLM_API_KEY,
    base_url=LLM_BASE_URL,
)

META_SUFFIX = ".meta.json"

# ================== 工具函数 ==================

def read_md(path: Path):
    """读取 markdown，拆成 header(前几行以 # 开头的) + body"""
    text = path.read_text(encoding="utf-8", errors="ignore")
    lines = text.splitlines()
    header_lines = []
    body_lines = []
    in_header = True
    for line in lines:
        if in_header and line.startswith("#"):
            header_lines.append(line)
        else:
            in_header = False
            body_lines.append(line)
    header_text = "\n".join(header_lines)
    body_text = "\n".join(body_lines)
    return header_text, body_text


def parse_header(header_text: str) -> Dict[str, str]:
    """从 crawler 写的头部解析 url / title / department / legacy_category"""
    url = ""
    title = ""
    department = ""
    legacy_category = ""

    for line in header_text.splitlines():
        raw = line.strip().lstrip("#").strip()
        if raw.startswith("来源："):
            url = raw.replace("来源：", "").strip()
        elif raw.startswith("标题："):
            title = raw.replace("标题：", "").strip()
        elif raw.startswith("部门："):
            department = raw.replace("部门：", "").strip()
        elif raw.startswith("分类："):
            legacy_category = raw.replace("分类：", "").strip()

    return {
        "url": url,
        "title": title,
        "department": department,
        "legacy_category": legacy_category,
    }


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


# ================== 规则分类 ==================

class RuleClassifier:
    @staticmethod
    def infer_domain(title: str, department: str, legacy_category: str, url: str):
        text = f"{title} {department} {legacy_category} {url}".lower()
        if any(k in text for k in ["教务处", "本科生院", "教务", "选课", "考试"]):
            return "教务", 0.9
        if any(k in text for k in ["研究生院", "研工部", "学位", "导师", "研究生"]):
            return "研究生", 0.9
        if any(k in text for k in ["科研处", "科研", "项目申报", "课题"]):
            return "科研", 0.9
        if any(k in text for k in ["学生工作部", "学工部", "奖学金", "助学金", "辅导员"]):
            return "学工", 0.8
        if any(k in text for k in ["就业指导", "招聘会", "双选会", "就业"]):
            return "就业", 0.8
        if any(k in text for k in ["人事处", "人才引进", "招聘启事", "人事"]):
            return "人事", 0.8
        if any(k in text for k in ["财务处", "报销", "经费", "财务"]):
            return "财务", 0.8
        if any(k in text for k in ["国际处", "出国", "留学", "交换生"]):
            return "国际", 0.8
        return "综合", 0.3

    @staticmethod
    def infer_doc_type(title: str, body_head: str):
        text = f"{title}\n{body_head}".replace(" ", "")
        doc_types: List[str] = []
        conf = 0.3

        if any(k in text for k in ["通知", "公告", "安排如下"]):
            doc_types.append("通知公告")
            conf = max(conf, 0.8)
        if any(k in text for k in ["流程", "指南", "操作说明", "办理", "操作步骤"]):
            doc_types.append("办事指南")
            conf = max(conf, 0.8)
        if any(k in text for k in ["管理办法", "实施细则", "规定", "条例"]):
            doc_types.append("政策办法")
            conf = max(conf, 0.8)
        if any(k in text for k in ["报道", "简讯", "圆满结束", "隆重举行", "开展了"]):
            doc_types.append("新闻报道")
            conf = max(conf, 0.7)
        if any(k in text for k in ["公示", "名单", "结果", "拟录取"]):
            doc_types.append("结果公示")
            conf = max(conf, 0.8)
        if any(k in text for k in ["问答", "常见问题", "FAQ", "解答"]):
            doc_types.append("FAQ")
            conf = max(conf, 0.7)

        if not doc_types:
            doc_types.append("其他")
            conf = 0.2

        return doc_types, conf

    @staticmethod
    def infer_audience(title: str, body_head: str, department: str):
        text = f"{title}\n{body_head}\n{department}"
        audience: List[str] = []

        if any(k in text for k in ["本科生", "本专科生", "全体本科生"]):
            audience.append("本科生")
        if any(k in text for k in ["研究生", "硕士研究生", "博士研究生"]):
            audience.append("研究生")
        if any(k in text for k in ["全体学生", "全校学生"]):
            audience.append("全体学生")
        if any(k in text for k in ["教职工", "教师", "全体教职工"]):
            audience.append("全体教职工")

        return audience

    @staticmethod
    def infer_task_like(title: str, body_head: str, doc_types: List[str]) -> bool:
        text = f"{title}\n{body_head}"
        if any(k in text for k in ["报名", "申请", "办理", "提交", "上报", "填报", "缴费", "注册", "报到"]):
            return True
        if any(dt in ["办事指南", "通知公告", "结果公示"] for dt in doc_types):
            return True
        return False

    @staticmethod
    def infer_time_info(title: str, body_head: str):
        text = f"{title}\n{body_head}"

        date_patterns = [
            r"(\d{4})-(\d{1,2})-(\d{1,2})",
            r"(\d{4})年(\d{1,2})月(\d{1,2})日",
        ]

        def parse_first_date(s: str):
            for pat in date_patterns:
                m = re.search(pat, s)
                if m:
                    y, mth, d = m.groups()
                    return f"{int(y):04d}-{int(mth):02d}-{int(d):02d}"
            return None

        deadline = None
        m = re.search(r"(截止|截至).{0,10}?(\d{4}[-年]\d{1,2}[-月]\d{1,2})", text)
        if m:
            deadline = parse_first_date(m.group(0))

        effective_start = parse_first_date(text)
        effective_end = None

        return deadline, effective_start, effective_end


# ================== LLM 分类 ==================

SYSTEM_PROMPT = """
你是一个高校校园信息分类助手，负责给“通知/公告/新闻/指南”等中文文档打标签。

【任务要求】
- 请根据“标题”“正文前几百字”“部门信息”“规则分类建议”对文档进行结构化分类。
- 输出必须是一个 JSON 对象，不要包含任何多余的文字。
- 所有日期统一使用 YYYY-MM-DD 格式，不确定就返回 null。
- 如果无法确定某个字段，填 null 或空数组（不要胡编）。

【字段含义说明】
- domain：主要业务领域
  - 教务 / 研究生 / 科研 / 学工 / 就业 / 人事 / 财务 / 国际 / 综合
- doc_type：文档类型，可多选
  - 通知公告：发布信息、安排、说明
  - 办事指南：流程、步骤、操作说明、如何办理
  - 政策办法：管理办法、实施细则、条例、规定等
  - 新闻报道：活动报道、会议报道、赛事报道等
  - 结果公示：录取名单、公示名单、拟录取结果等
  - FAQ：常见问题、问答
  - 其他：以上都不太合适
- audience：目标人群
  - 如：本科生、研究生、全体学生、全体教职工、某学院学生等
- task_like：是否是“能办事”的文档
  - 包含报名、申请、办理、缴费、注册、报到、提交材料等实际操作内容，则为 true
- topic：用简短的一句话概括这篇文档的主题，20 字以内，保留关键信息
- grade_scope：如果可以判断适用年级范围，填中文描述；否则 null
- campus：适用校区列表，如 ["下沙校区"]、["屏峰校区"]、["所有校区"]
- deadline：如果文中有“截止日期/截至日期/报名截止”等，抽取出最近的一个日期；否则 null
- effective_date_start / effective_date_end：如果有比较明显的起止时间可以推断则填写，否则 null

请严格按照用户消息提供的 JSON Schema 输出结果。
""".strip()


def build_user_content(title: str, body_head: str, rule_meta: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": title,
        "department": rule_meta.get("department", ""),
        "legacy_category": rule_meta.get("legacy_category", ""),
        "url": rule_meta.get("url", ""),
        "body_head": body_head,
        "rule_suggestion": {
            "domain": rule_meta["domain"],
            "doc_type": rule_meta["doc_type"],
            "audience": rule_meta["audience"],
            "task_like": rule_meta["task_like"],
            "deadline": rule_meta.get("deadline"),
            "effective_date_start": rule_meta.get("effective_date_start"),
            "effective_date_end": rule_meta.get("effective_date_end"),
            "domain_conf": rule_meta.get("domain_conf"),
            "doc_type_conf": rule_meta.get("doc_type_conf"),
        },
        "output_schema_hint": {
            "domain": "string",
            "doc_type": ["string"],
            "audience": ["string"],
            "task_like": "boolean",
            "topic": "string",
            "grade_scope": "string or null",
            "campus": ["string"],
            "deadline": "YYYY-MM-DD or null",
            "effective_date_start": "YYYY-MM-DD or null",
            "effective_date_end": "YYYY-MM-DD or null",
        },
    }


async def classify_with_llm_async(title: str, body_head: str, rule_meta: Dict[str, Any]) -> Dict[str, Any]:
    """真正的异步 LLM 调用"""
    user_content = build_user_content(title, body_head, rule_meta)
    try:
        resp = await client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "下面是需要分类的文档信息，请根据内容和规则建议输出 JSON：\n\n"
                        + json.dumps(user_content, ensure_ascii=False)
                    ),
                },
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        raw = resp.choices[0].message.content
        data = json.loads(raw)

        return {
            "domain": data.get("domain"),
            "doc_type": data.get("doc_type"),
            "audience": data.get("audience"),
            "task_like": data.get("task_like"),
            "topic": data.get("topic"),
            "grade_scope": data.get("grade_scope"),
            "campus": data.get("campus"),
            "deadline": data.get("deadline"),
            "effective_date_start": data.get("effective_date_start"),
            "effective_date_end": data.get("effective_date_end"),
        }
    except Exception as e:
        print(f"⚠️ LLM 分类失败: {e}")
        # 出错时让上层回退到规则分类
        return {}


def need_llm(rule_meta: Dict[str, Any], body_head: str, source_type: str) -> bool:
    """
    判断是否需要 LLM 补充/修正（更苛刻版）：
    - 先总是做规则分类
    - 只有在“规则很没底 + 文本有点内容”的情况下才丢给 LLM
    """
    body_len = len(body_head.strip())

    # 1）内容太短：LLM 也基本看不出东西，直接不用
    if body_len < 30:
        return False

    # 附件一般结构化为主，如果内容很短，也没必要浪费 LLM
    if source_type == "attachment" and body_len < 100:
        return False

    low_domain = rule_meta["domain_conf"] < 0.5
    low_type_conf = rule_meta["doc_type_conf"] < 0.5
    doc_type_is_other = (rule_meta.get("doc_type") == ["其他"])

    # 2）只有在“领域也不确定 + 类型也不确定/是其他”的时候才调用 LLM
    if low_domain and (low_type_conf or doc_type_is_other):
        return True

    return False


# ================== 主流程：先规则 + 本地解析，再批量异步 LLM ==================

def load_processed_ids(index_path: str) -> set[str]:
    """从已有的 index_meta.jsonl 中读出已经处理过的 doc_id 集合"""
    processed = set()
    if not os.path.exists(index_path):
        return processed

    with open(index_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                processed.add(obj["id"])
            except Exception:
                # 某一行坏掉也不要影响整体
                continue
    return processed

def collect_docs() -> List[Dict[str, Any]]:
    """
    遍历 pages / attachments，做本地解析 + 规则分类。
    返回 doc 列表，每个 doc:
    - path, source_type, body_head, front, rule_meta, need_llm, doc_id
    """
    docs: List[Dict[str, Any]] = []

    # 先收集所有文件路径，便于 tqdm 显示总数
    file_list: List[tuple[Path, str]] = []
    for root in [PAGES_DIR, ATTACH_DIR]:
        source_type = "page" if root == PAGES_DIR else "attachment"
        for dirpath, _, filenames in os.walk(root):
            for name in filenames:
                if not name.endswith(".md"):
                    continue
                path = Path(dirpath) / name
                file_list.append((path, source_type))

    # 规则分类 + 本地解析进度条
    for path, source_type in tqdm(file_list, desc="规则分类 / 本地解析", unit="doc"):
        try:
            header_text, body_text = read_md(path)
            front = parse_header(header_text)
            body_head = body_text[:500]

            title = front.get("title") or path.stem
            department = front.get("department") or ""
            legacy_category = front.get("legacy_category") or ""
            url = front.get("url") or ""

            domain, domain_conf = RuleClassifier.infer_domain(
                title, department, legacy_category, url
            )
            doc_type, doc_type_conf = RuleClassifier.infer_doc_type(
                title, body_head
            )
            audience = RuleClassifier.infer_audience(
                title, body_head, department
            )
            task_like = RuleClassifier.infer_task_like(
                title, body_head, doc_type
            )
            deadline, eff_start, eff_end = RuleClassifier.infer_time_info(
                title, body_head
            )

            rule_meta = {
                "title": title,
                "department": department,
                "legacy_category": legacy_category,
                "url": url,
                "domain": domain,
                "doc_type": doc_type,
                "audience": audience,
                "task_like": task_like,
                "deadline": deadline,
                "effective_date_start": eff_start,
                "effective_date_end": eff_end,
                "domain_conf": domain_conf,
                "doc_type_conf": doc_type_conf,
            }

            doc_id = md5(str(path))
            docs.append(
                {
                    "doc_id": doc_id,
                    "path": path,
                    "source_type": source_type,
                    "body_head": body_head,
                    "front": front,
                    "rule_meta": rule_meta,
                    "need_llm": need_llm(rule_meta, body_head, source_type),
                }
            )
        except Exception as e:
            print(f"❌ 本地解析失败: {path} | 原因: {e}")

    return docs


async def run_llm_for_docs(docs: List[Dict[str, Any]], concurrency: int = 8):
    """
    对需要 LLM 的文档并发调用 LLM，并显示进度条。
    返回: {doc_id: llm_result}
    """
    llm_docs = [d for d in docs if d.get("need_llm")]
    total = len(llm_docs)
    print(f"🤖 需要 LLM 精细分类的文档数: {total}")

    results: Dict[str, Any] = {}

    if total == 0:
        return results

    sem = asyncio.Semaphore(concurrency)
    pbar = tqdm(total=total, desc="LLM 分类中", unit="doc")

    async def worker(d):
        nonlocal results
        async with sem:
            front = d["front"]
            title = front.get("title") or Path(d["path"]).stem
            body_head = d["body_head"]
            rule_meta = d["rule_meta"]

            llm_res = await classify_with_llm_async(
                title=title,
                body_head=body_head,
                rule_meta=rule_meta,
            )
            results[d["doc_id"]] = llm_res
            pbar.update(1)

    await asyncio.gather(*(worker(d) for d in llm_docs))

    pbar.close()
    return results


def merge_meta(rule_meta: Dict[str, Any], llm_meta: Dict[str, Any]) -> Dict[str, Any]:
    """把规则结果 + LLM 结果合并为最终 meta 字段"""
    title = rule_meta["title"]
    domain = rule_meta["domain"]
    doc_type = rule_meta["doc_type"]
    audience = rule_meta["audience"]
    task_like = rule_meta["task_like"]
    deadline = rule_meta["deadline"]
    eff_start = rule_meta["effective_date_start"]
    eff_end = rule_meta["effective_date_end"]

    if not llm_meta:
        return {
            "domain": domain,
            "doc_type": doc_type,
            "audience": audience,
            "task_like": task_like,
            "topic": title,
            "grade_scope": None,
            "campus": [],
            "deadline": deadline,
            "effective_date_start": eff_start,
            "effective_date_end": eff_end,
        }

    domain_final = llm_meta.get("domain") or domain
    doc_type_final = llm_meta.get("doc_type") or doc_type
    audience_final = llm_meta.get("audience") or audience
    task_like_final = llm_meta.get("task_like")
    if task_like_final is None:
        task_like_final = task_like
    topic_final = llm_meta.get("topic") or title
    grade_scope = llm_meta.get("grade_scope")
    campus = llm_meta.get("campus") or []
    deadline_final = llm_meta.get("deadline") or deadline
    eff_start_final = llm_meta.get("effective_date_start") or eff_start
    eff_end_final = llm_meta.get("effective_date_end") or eff_end

    return {
        "domain": domain_final,
        "doc_type": doc_type_final,
        "audience": audience_final,
        "task_like": task_like_final,
        "topic": topic_final,
        "grade_scope": grade_scope,
        "campus": campus,
        "deadline": deadline_final,
        "effective_date_start": eff_start_final,
        "effective_date_end": eff_end_final,
    }


async def build_index_async():
    docs = collect_docs()
    print(f"📂 本次共发现文档数量: {len(docs)}")

    # ① 读已有 index_meta.jsonl，获取已处理的 doc_id
    processed_ids = load_processed_ids(INDEX_OUTPUT)
    print(f"🧩 已有索引文档数（已处理过）: {len(processed_ids)}")

    # ② 只对“还没写入 index 的文档”做后续处理
    docs_to_process = [d for d in docs if d["doc_id"] not in processed_ids]
    print(f"🆕 本次需要新处理的文档数: {len(docs_to_process)}")

    need_llm_docs = [d for d in docs_to_process if d["need_llm"]]
    print(f"🤖 其中需要 LLM 精细分类的文档数: {len(need_llm_docs)}")

    # ③ 只对未处理的文档跑 LLM
    llm_results = await run_llm_for_docs(docs_to_process, concurrency=64)

    out_path = Path(INDEX_OUTPUT)
    # ❌ 不要再 unlink 了，保留原记录
    # if out_path.exists():
    #     out_path.unlink()

    now = datetime.now()

    # ④ 用 append 模式追加新记录
    with out_path.open("a", encoding="utf-8") as f_out:
        for doc in tqdm(docs_to_process, desc="写入索引", unit="doc"):
            rule_meta = doc["rule_meta"]
            path = doc["path"]
            source_type = doc["source_type"]
            doc_id = doc["doc_id"]

            llm_meta = llm_results.get(doc_id, {}) if doc["need_llm"] else {}

            merged = merge_meta(rule_meta, llm_meta)

            # 是否过期：按 deadline 比较
            is_expired = False
            if merged["deadline"]:
                try:
                    d = datetime.fromisoformat(merged["deadline"])
                    is_expired = d < now
                except Exception:
                    pass

            record = {
                "id": doc_id,
                "source_path": str(path),
                "source_type": source_type,
                "url": rule_meta["url"],
                "title": rule_meta["title"],
                "department": rule_meta["department"],
                "legacy_category": rule_meta["legacy_category"],
                "domain": merged["domain"],
                "doc_type": merged["doc_type"],
                "audience": merged["audience"],
                "task_like": merged["task_like"],
                "topic": merged["topic"],
                "grade_scope": merged["grade_scope"],
                "campus": merged["campus"],
                "deadline": merged["deadline"],
                "effective_date_start": merged["effective_date_start"],
                "effective_date_end": merged["effective_date_end"],
                "is_expired": is_expired,
                "lang": "zh",
            }

            f_out.write(json.dumps(record, ensure_ascii=False) + "\n")

    print(f"✅ 索引 metadata 已写入/追加: {INDEX_OUTPUT}")


def main():
    import asyncio
    asyncio.run(build_index_async())


if __name__ == "__main__":
    main()