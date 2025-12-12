#!/usr/bin/env python
# -*- coding: utf-8 -*-

import os
import json
from pathlib import Path

from openai import OpenAI

# ========= 根据你项目的目录调整这里 =========
BASE_OUTPUT_DIR = "hdu_kb"
PAGES_DIR = os.path.join(BASE_OUTPUT_DIR, "pages")

# ========= OpenAI 兼容 LLM 配置 =========
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.gptgod.online/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-5-nano")  # 换成你那边实际模型名

client = OpenAI(
    api_key=LLM_API_KEY,
    base_url=LLM_BASE_URL,
)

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
"""


# ========== 工具函数：从 md 里解析基础信息 ==========

def parse_md_file(path: str) -> dict:
    """
    解析你之前保存的页面 md 文件：
    # 来源：...
    # 标题：...
    # 部门：...
    # 分类：...

    后面是正文；我们只截取正文前几百字给 LLM。
    """
    p = Path(path)
    with p.open("r", encoding="utf-8") as f:
        lines = f.readlines()

    url = None
    title = None
    department = None
    legacy_category = None

    body_lines = []
    in_header = True
    for line in lines:
        if in_header and line.startswith("# "):
            if line.startswith("# 来源："):
                url = line.replace("# 来源：", "", 1).strip()
            elif line.startswith("# 标题："):
                title = line.replace("# 标题：", "", 1).strip()
            elif line.startswith("# 部门："):
                department = line.replace("# 部门：", "", 1).strip()
            elif line.startswith("# 分类："):
                legacy_category = line.replace("# 分类：", "", 1).strip()
            # 其他 header 行先不管
            continue

        # 认为 header 已结束，后续全是正文
        in_header = False
        body_lines.append(line)

    body = "".join(body_lines).strip()
    body_head = body[:800]  # 给模型看前 800 字就差不多

    if not title:
        # 没解析到标题就用文件名兜底
        title = p.stem

    return {
        "path": str(p),
        "url": url,
        "title": title,
        "department": department,
        "legacy_category": legacy_category,
        "body_head": body_head,
    }


# ========== 简易规则分类占位（方便测试 LLM） ==========

def build_rule_meta(parsed: dict) -> dict:
    """
    这里先给一个最简易的“规则分类结果”，供 LLM 参考。
    之后你可以换成真实的 rule-based 分类逻辑。
    """
    title = parsed["title"]
    legacy_category = parsed["legacy_category"] or ""

    # 非严谨 heuristic，只为了给 LLM 一个 hint
    if "研究生" in title or "研究生" in legacy_category:
        domain = "研究生"
    elif "本科生" in title or "教务" in legacy_category:
        domain = "教务"
    elif "科研" in title or "科研" in legacy_category:
        domain = "科研"
    elif "就业" in title or "招聘" in title:
        domain = "就业"
    else:
        domain = "综合"

    if any(k in title for k in ["报名", "申请", "办理", "缴费", "注册", "报到", "提交"]):
        task_like = True
    else:
        task_like = False

    # 默认 doc_type 先猜成通知公告
    doc_type = ["通知公告"]

    return {
        "title": title,
        "url": parsed["url"],
        "department": parsed["department"],
        "legacy_category": legacy_category,
        "domain": domain,
        "doc_type": doc_type,
        "audience": [],           # 交给 LLM 来精细判断
        "task_like": task_like,
        "deadline": None,
        "effective_date_start": None,
        "effective_date_end": None,
        "domain_conf": 0.4,       # 随便给个置信度占位
        "doc_type_conf": 0.3,
    }


def build_user_content(parsed: dict, rule_meta: dict) -> dict:
    return {
        "title": parsed["title"],
        "department": parsed["department"],
        "legacy_category": parsed["legacy_category"],
        "url": parsed["url"],
        "body_head": parsed["body_head"],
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
            "effective_date_end": "YYYY-MM-DD or null"
        }
    }


def classify_with_llm(parsed: dict, rule_meta: dict) -> dict:
    user_content = build_user_content(parsed, rule_meta)

    resp = client.chat.completions.create(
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
        # 如果你的服务不支持 response_format，就删掉这一行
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


# ========== 主逻辑：随机抽几个 md 做测试 ==========

def iter_md_files(limit=5):
    """
    从 hdu_kb/pages 下递归找 md 文件，取前 limit 个。
    你也可以改成按学院、按时间选。
    """
    count = 0
    for root, dirs, files in os.walk(PAGES_DIR):
        for name in files:
            if not name.endswith(".md"):
                continue
            yield os.path.join(root, name)
            count += 1
            if count >= limit:
                return


def main():
    print(f"🔍 从 {PAGES_DIR} 抽样测试 LLM 分类...\n")

    for md_path in iter_md_files(limit=5):
        print("=" * 80)
        print(f"📄 文件: {md_path}")

        parsed = parse_md_file(md_path)
        rule_meta = build_rule_meta(parsed)

        print(f"\n🧩 基础信息：")
        print(f"  标题: {parsed['title']}")
        print(f"  部门: {parsed['department']}")
        print(f"  旧分类(legacy): {parsed['legacy_category']}")
        print(f"  URL: {parsed['url']}")

        print("\n🔧 规则分类建议(rule_meta)：")
        print(json.dumps(rule_meta, ensure_ascii=False, indent=2))

        print("\n🤖 调用 LLM 分类中...")
        try:
            llm_result = classify_with_llm(parsed, rule_meta)
        except Exception as e:
            print(f"⚠️ LLM 调用失败: {e}")
            continue

        print("\n✅ LLM 分类结果：")
        print(json.dumps(llm_result, ensure_ascii=False, indent=2))
        print()

    print("\n✅ 测试结束，可以根据结果调整 prompt / 字段 / 规则。")


if __name__ == "__main__":
    main()