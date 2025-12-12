import os
import re
import json
from pathlib import Path
from typing import Dict, Any, List

# ========= 基本配置 =========

BASE_OUTPUT_DIR = "hdu_kb"
INDEX_INPUT = os.path.join(BASE_OUTPUT_DIR, "index_meta_llm_expired.jsonl")
INDEX_OUTPUT_CLEAN = os.path.join(BASE_OUTPUT_DIR, "index_meta_clean.jsonl")
INDEX_OUTPUT_ERRORS = os.path.join(BASE_OUTPUT_DIR, "index_meta_error_pages.jsonl")


def read_md_head(path: str, max_chars: int = 800) -> str:
    """读对应 markdown 文件的前 max_chars 个字符"""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    return text[:max_chars]


# 一些典型错误页的中文/英文关键短语
ERROR_SUBSTRINGS = [
    # 你点名的几种
    "403 禁止访问页面",
    "访问被403拦截",
    "访问被 403 拦截",
    "访问被拦截，需联系管理员",
    "访问被拦截，需联系系统管理员",
    "网站访问被禁止的错误页面",

    # 通用的中文提示
    "访问被禁止",
    "禁止访问",
    "没有访问权限",
    "无权访问该页面",
    "您无权访问该页面",
    "您没有权限访问",
    "该页面无法访问",
    "页面无法访问",
    "网页无法访问",
    "服务暂时不可用",
    "系统繁忙，请稍后再试",
    "服务器开小差了",
    "服务器开小差",
    "系统发生错误",
    "系统异常",
    "出错啦",
    "出错了",
    "错误页面",

    # 常见 HTTP 错误描述
    "http 403",
    "http 404",
    "http 500",
    "http 502",
    "http 503",
    "500 内部服务器错误",
    "502 bad gateway",
    "503 service unavailable",
    "404 not found",
    "page not found",

    # 你之前看到的例子
    "服务器错误及排错步骤",
]

# 有些是纯数字 code，要配合“错误/异常”等词一起判断
HTTP_CODES = ["403", "404", "500", "502", "503"]
HTTP_ERROR_WORDS = [
    "错误",
    "error",
    "异常",
    "forbidden",
    "未找到",
    "not found",
    "bad gateway",
    "service unavailable",
]


def text_contains_any(text: str, patterns: List[str]) -> bool:
    return any(p.lower() in text for p in patterns)


def is_http_error_code_pattern(text: str) -> bool:
    """
    粗略判断：如果出现 403/404/500/502/503 这些 code，
    且附近有“错误/异常/error”等词，认为高度可疑。
    """
    if not any(code in text for code in HTTP_CODES):
        return False

    # 只要 code + 错误词同时出现，就认为是错误页的可能性很高
    if text_contains_any(text, HTTP_ERROR_WORDS):
        return True

    # 再补一个简单 regex 匹配：HTTP 500 / 500 错误 等
    if re.search(r"http\s*(403|404|500|502|503)", text):
        return True
    if re.search(r"(403|404|500|502|503)\s*(错误|error|异常)", text):
        return True

    return False


def is_error_page(rec: Dict[str, Any]) -> bool:
    """
    判断一条记录是不是“错误页面”（需要过滤）。

    策略：
    1）从 title / topic / URL / 正文开头 综合拼成 text；
    2）如果命中 ERROR_SUBSTRINGS，直接认为是错误页；
    3）如果正文非常短（比如 < 400 字），且出现 HTTP 错误码 + 错误词，也认为是错误页。
    """

    title = rec.get("title", "") or ""
    topic = rec.get("topic", "") or ""
    url = rec.get("url", "") or ""
    source_path = rec.get("source_path", "")

    body_head = read_md_head(source_path, max_chars=800)
    text = f"{title}\n{topic}\n{url}\n{body_head}".lower()

    # 1) 直接命中典型错误页短语
    if text_contains_any(text, ERROR_SUBSTRINGS):
        return True

    # 2) 一些 URL 明显在 error 目录下
    #    如 /error/xxx, /errors/xxx, error.html 等
    url_lower = url.lower()
    if "/error/" in url_lower or "/errors/" in url_lower or "error.html" in url_lower:
        # 再加一个正文长度限制，避免误伤“错误处理教程”之类的文章
        if len(body_head) < 1000:
            return True

    # 3) 检查 HTTP 状态码 + 错误词（正文比较短时）
    if len(body_head) < 600 and is_http_error_code_pattern(text):
        return True

    # 4) topic 本身就是显然的错误提示
    #    例如：HTTP 500 服务器错误及排错步骤
    topic_lower = topic.lower()
    if is_http_error_code_pattern(topic_lower):
        # 再加个长度条件，防止是“教学：如何解决 HTTP 500 错误”这类长文
        if len(body_head) < 1000:
            return True

    return False


def main():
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

    total = len(records)
    print(f"📂 index_meta_llm_expired.jsonl 记录总数: {total}")

    error_records: List[Dict[str, Any]] = []
    clean_records: List[Dict[str, Any]] = []

    for rec in records:
        if is_error_page(rec):
            rec["is_error_page"] = True
            error_records.append(rec)
        else:
            rec["is_error_page"] = False
            clean_records.append(rec)

    print(f"🚫 识别为错误页面的记录数: {len(error_records)}")
    print(f"✅ 保留的正常记录数: {len(clean_records)}")

    # 写出过滤后的主索引
    out_clean = Path(INDEX_OUTPUT_CLEAN)
    out_clean.parent.mkdir(parents=True, exist_ok=True)
    with out_clean.open("w", encoding="utf-8") as f_out:
        for rec in clean_records:
            f_out.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # 把被过滤的错误页单独存一份，方便以后回查 / 调整规则
    out_err = Path(INDEX_OUTPUT_ERRORS)
    with out_err.open("w", encoding="utf-8") as f_err:
        for rec in error_records:
            f_err.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"🧹 已生成过滤错误页后的索引: {INDEX_OUTPUT_CLEAN}")
    print(f"📄 所有被识别为错误页面的记录已写入: {INDEX_OUTPUT_ERRORS}")


if __name__ == "__main__":
    main()