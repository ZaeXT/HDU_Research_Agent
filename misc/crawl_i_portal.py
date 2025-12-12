import asyncio
import aiohttp
import os
import time
import json
import hashlib
from urllib.parse import urljoin, urlparse, parse_qs, unquote

import requests
from tqdm import tqdm

import pdfplumber
from docx import Document
from openpyxl import load_workbook

from crawl4ai import AsyncWebCrawler
from crawl4ai.async_configs import BrowserConfig, CrawlerRunConfig
from crawl4ai.content_scraping_strategy import LXMLWebScrapingStrategy
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

import subprocess
import xlrd
from bs4 import BeautifulSoup

import shutil
from pathlib import Path

# ============== 基本配置 ==============
# 只爬门户，不再爬 www.hdu.edu.cn
PORTAL_API_URL = "https://i.hdu.edu.cn/mnews/_web/customized/getPortalArticleList16ByUser.jsp"

BASE_OUTPUT_DIR = "hdu_kb"
PAGES_DIR = os.path.join(BASE_OUTPUT_DIR, "pages")
ATTACH_DIR = os.path.join(BASE_OUTPUT_DIR, "attachments")
LOG_FILE = "crawl_ihdu_portal.log"

MAX_DEPTH = 0            # 这里只按文章单页爬，不做深度搜索
MAX_PAGES = 200000       # 最大页面数（门户文章总数 + 附件页面，但这里其实只算文章页）
WORD_MIN = 20            # 过滤超短页面

PROFILE_PATH = "/Users/akaze/.crawl4ai/profiles/hdu-portal"

# ✅ 把下面这串 Cookie 更新成你当前浏览器里对 i.hdu.edu.cn 的那一串
COOKIE_STR_IHDU = """
SESSION=66cf0f1c-5dc1-435c-aff6-45f05b7f2e3e; route=2b12b882393b8cb001279579dbc4b01b; language=; _sop_session_=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIiLCJpYXQiOjE3NjU0MjIxNjcsInVpZCI6IjI1MjAwMjI4IiwiaGlkIjowLCJhbGlhcyI6IiIsImNuIjoiIiwidGlja2V0IjoiYzZmODM4NDE5M2FjY2MwZjQ1MGZmOWU3NjkwMmZhMGUiLCJleHRyYSI6IiIsImV4cCI6MTc2NTQyNTc2NywiZ3JvdXBOYW1lcyI6IiJ9.flOLbBFN_khGwlM47YyQmhT4VdKeFd0ipK-L4HkTIz4; sudyLoginToken=BAoKBAdxogIAAAAAANd1XAubAQAAAC6TAgAAAAABSxQAAAUNBwwHDUFsbFNjaG9vbFVzZXJncm9fYmtzZ3JvX2NoeHlfYmtzQW55VXNlckludGVybmFsVXNlcnMJ5byg6ZGr55CzCDI1MjAwMjI4JDk1NDFmYjZiLWVmMDEtNDUxOS1hNzNmLWY0OTI5YTBhZDczMA%3D%3D_%2BTePEhWElkaCiegbTVt9ZA%3D%3D
""".strip()

SOFFICE_PATH = "/Applications/LibreOffice.app/Contents/MacOS/soffice"

# 门户接口分页参数
PORTAL_PAGE_SIZE = 250
MAX_PORTAL_ARTICLES = 20000   # 安全起见先拉 2000 条，后面你可以慢慢调大

# ============== 分类规则（按 URL 关键词） ==============
CATEGORY_MAP = {
    "kxyj": "科研",
    "kyc": "科研",
    "research": "科研",
    "lab": "实验室",
    "keylab": "实验室",
    "xwzx": "新闻",
    "xw": "新闻",
    "news": "新闻",
    "zsjy": "招生就业",
    "zs": "招生就业",
    "rcpy": "人才培养",
    "jgsz": "机构设置",
    "mnews": "门户",
}

EXCLUDE_PATTERNS = [
    "login", "logout", "javascript:",
    "/_redirect", "#", "mailto:",
]

ATTACH_EXT = [
    ".pdf", ".docx", ".xlsx", ".xls", ".doc"
]


# ============== 小工具函数 ==============
def log(msg: str):
    """打印 + 写入日志文件"""
    print(msg)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(msg + "\n")


def classify_url(url: str) -> str:
    lower = url.lower()
    for key, cat in CATEGORY_MAP.items():
        if key in lower:
            return cat
    return "其他"


def is_attachment(url: str) -> bool:
    lower = url.lower()
    return any(lower.endswith(ext) for ext in ATTACH_EXT)


def safe_filename_from_url(url: str) -> str:
    return hashlib.md5(url.encode("utf-8")).hexdigest() + ".md"


def parse_cookie_str_to_list(cookie_str: str, domain: str):
    cookies = []
    for part in cookie_str.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        cookies.append({
            "name": name,
            "value": value,
            "domain": domain,   # 如 "i.hdu.edu.cn"
            "path": "/",
        })
    return cookies


def convert_xls_to_xlsx(xls_path: str) -> str | None:
    """
    用 LibreOffice 把 .xls 转成 .xlsx
    成功返回新文件路径；失败返回 None
    """
    xls_path = Path(xls_path).resolve()
    out_dir = xls_path.parent

    if SOFFICE_PATH and Path(SOFFICE_PATH).exists():
        soffice_cmd = SOFFICE_PATH
    else:
        soffice_cmd = shutil.which("soffice")

    if not soffice_cmd:
        log("⚠️ 找不到 soffice 可执行文件，无法做 xls -> xlsx 转换")
        return None

    cmd = [
        soffice_cmd,
        "--headless",
        "--convert-to", "xlsx",
        "--outdir", str(out_dir),
        str(xls_path),
    ]

    try:
        log(f"🔁 LibreOffice 转 xls -> xlsx: {xls_path}")
        # ⚠ 不再真正调用 LibreOffice，而是给需要后处理的文件加前缀 PADDING_
        xls_path_obj = Path(xls_path)
        padded_path = xls_path_obj.with_name("PADDING_" + xls_path_obj.name)

        if not padded_path.exists():
            try:
                xls_path_obj.rename(padded_path)
                log(f"⏩ [MARK] 需要 LibreOffice 处理的 xls 已标记为: {padded_path}")
            except Exception as re:
                log(f"⚠️ 重命名为 PADDING_ 失败（xls）: {xls_path_obj} -> {padded_path} | 原因: {re}")
        else:
            log(f"ℹ️ 标记文件已存在（xls），保持现状: {padded_path}")

        # 返回 None，表示当前不做转换，后处理脚本再来处理
        return None
        # subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log(f"⚠️ LibreOffice 转换失败: {xls_path} | 原因: {e}")
        return None
    xlsx_path = out_dir / (xls_path.stem + ".xlsx")
    if not xlsx_path.exists():
        log(f"⚠️ 转换后未找到 xlsx 文件: {xlsx_path}")
        return None

    return str(xlsx_path)


def convert_docx_to_pdf(docx_path: str) -> str | None:
    docx = Path(docx_path).resolve()
    out_dir = docx.parent

    if SOFFICE_PATH and Path(SOFFICE_PATH).exists():
        soffice_cmd = SOFFICE_PATH
    else:
        soffice_cmd = shutil.which("soffice")

    if not soffice_cmd:
        log("⚠️ 找不到 soffice，可执行程序，无法做 docx -> pdf 转换")
        return None

    cmd = [
        soffice_cmd,
        "--headless",
        "--convert-to", "pdf",
        "--outdir", str(out_dir),
        str(docx),
    ]
    try:
        log(f"🔁 LibreOffice 转 docx -> pdf: {docx}")
        # ⚠ 不再真正调用 LibreOffice，而是标记需要后处理的 docx 文件
        docx_path_obj = Path(docx)
        padded_path = docx_path_obj.with_name("PADDING_" + docx_path_obj.name)

        if not padded_path.exists():
            try:
                docx_path_obj.rename(padded_path)
                log(f"⏩ [MARK] 需要 LibreOffice 处理的 docx 已标记为: {padded_path}")
            except Exception as re:
                log(f"⚠️ 重命名为 PADDING_ 失败（docx）: {docx_path_obj} -> {padded_path} | 原因: {re}")
        else:
            log(f"ℹ️ 标记文件已存在（docx），保持现状: {padded_path}")

        # 返回 None，表示当前不做转换，后处理脚本再来处理
        return None
        # subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log(f"⚠️ LibreOffice 转 docx -> pdf 失败: {docx} | 原因: {e}")
        return None

    pdf_path = out_dir / (docx.stem + ".pdf")
    if not pdf_path.exists():
        log(f"⚠️ 转换后未找到 pdf 文件: {pdf_path}")
        return None

    return str(pdf_path)


# ============== 附件下载与解析 ==============

def download_file(url: str, save_path: str) -> bool:
    """模拟浏览器请求头 + Cookie 下载附件"""
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
                  "image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/143.0.0.0 Safari/537.36"
        ),
        "sec-ch-ua": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
    }
    if "i.hdu.edu.cn" in url:
        headers["Cookie"] = COOKIE_STR_IHDU
        headers["Referer"] = "https://i.hdu.edu.cn/"

    try:
        resp = requests.get(url, headers=headers, timeout=25)
        resp.raise_for_status()
        with open(save_path, "wb") as f:
            f.write(resp.content)
        return True
    except Exception as e:
        log(f"❌ 附件下载失败: {url} | 原因: {e}")
        return False


def extract_pdf_text(path: str) -> str:
    text = ""
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            text += (page.extract_text() or "") + "\n"
    return text.strip()

async def download_file_async(url: str, save_path: str, session: aiohttp.ClientSession) -> bool:
    """
    用 aiohttp 异步下载附件，避免阻塞事件循环
    """
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
                  "image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/143.0.0.0 Safari/537.36"
        ),
        "sec-ch-ua": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
    }
    if "i.hdu.edu.cn" in url:
        headers["Cookie"] = COOKIE_STR_IHDU
        headers["Referer"] = "https://i.hdu.edu.cn/"

    try:
        async with session.get(url, headers=headers, timeout=25) as resp:
            if resp.status != 200:
                log(f"❌ 附件下载失败: {url} | 状态码: {resp.status}")
                return False
            content = await resp.read()
        with open(save_path, "wb") as f:
            f.write(content)
        return True
    except Exception as e:
        log(f"❌ 附件下载失败: {url} | 原因: {e}")
        return False

DOCX_MIN_CHARS_FOR_OK = 200   # 解析出来少于这个字数才认为“不够好”再用 LibreOffice
USE_LIBREOFFICE_DOCX = True   # 想彻底关掉 LibreOffice，可以设成 False


def extract_docx_text(path: str) -> str:
    """
    优先用 python-docx 解析 docx（带表格），只有内容明显太少时才用 LibreOffice -> PDF 兜底
    """
    text = ""

    # 1) 轻量：python-docx 解析 段落 + 表格
    try:
        from docx import Document
        doc = Document(path)

        lines = []

        # 段落
        for p in doc.paragraphs:
            if p.text and p.text.strip():
                lines.append(p.text.strip())

        # 表格：按行拼接
        for table in doc.tables:
            lines.append("")  # 表格前空一行
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                if cells:
                    lines.append(" | ".join(cells))

        text = "\n".join(lines).strip()
    except Exception as e:
        log(f"⚠️ python-docx 解析 docx 失败: {path} | 原因: {e}")
        text = ""

    # 如果文本已经足够长，就直接用，不再花钱叫 LibreOffice
    if text and len(text) >= DOCX_MIN_CHARS_FOR_OK:
        return text

    # 2) 如有需要，再用 LibreOffice -> PDF 做高成本兜底
    if not USE_LIBREOFFICE_DOCX:
        # 配置里禁用了 LibreOffice，则直接返回刚才的结果（可能不完整，但很快）
        return text

    pdf_path = convert_docx_to_pdf(path)
    if not pdf_path:
        return text  # 没法转 pdf，就保底用 python-docx 的结果

    try:
        pdf_text = extract_pdf_text(pdf_path)
        # 如果 pdf 抽出来更长，就用 pdf 的
        if pdf_text and len(pdf_text) > len(text):
            return pdf_text
        else:
            return text
    except Exception as e:
        log(f"⚠️ pdfplumber 解析 docx 转换的 pdf 失败: {pdf_path} | 原因: {e}")
        return text


def extract_xlsx_text(path: str) -> str:
    wb = load_workbook(path, data_only=True)
    chunks = []
    for sheet in wb.worksheets:
        chunks.append(f"# 工作表: {sheet.title}")
        for row in sheet.iter_rows(values_only=True):
            cells = [str(c) for c in row if c not in (None, "")]
            if cells:
                chunks.append(" | ".join(cells))
    return "\n".join(chunks).strip()


def extract_xls_text(path: str) -> str:
    """
    解析 .xls：
    统一用 LibreOffice 转为 .xlsx，然后走 extract_xlsx_text
    """
    xlsx_path = convert_xls_to_xlsx(path)
    if not xlsx_path:
        return ""

    try:
        return extract_xlsx_text(xlsx_path)
    except Exception as e:
        log(f"⚠️ 解析转换后的 xlsx 失败: {xlsx_path} | 原因: {e}")
        return ""


def extract_doc_text(path: str) -> str:
    """解析老式 .doc（antiword）"""
    try:
        out = subprocess.check_output(["antiword", path])
        return out.decode("utf-8", errors="ignore").strip()
    except Exception as e:
        log(f"⚠️ .doc 解析失败: {path} | 原因: {e}")
        return ""


def parse_attachment_to_markdown(file_path: str, url: str) -> str:
    lower = file_path.lower()
    try:
        if lower.endswith(".pdf"):
            body = extract_pdf_text(file_path)
        elif lower.endswith(".docx"):
            body = extract_docx_text(file_path)
        elif lower.endswith(".xlsx"):
            body = extract_xlsx_text(file_path)
        elif lower.endswith(".xls"):  # ✅ 修正：xls 单独走 LibreOffice 流程
            body = extract_xls_text(file_path)
        elif lower.endswith(".doc"):
            body = extract_doc_text(file_path)
        else:
            body = ""
    except Exception as e:
        log(f"⚠️ 附件解析失败: {file_path} | 原因: {e}")
        body = ""

    md = f"# 附件来源：{url}\n\n"
    md += f"本地文件：`{os.path.basename(file_path)}`\n\n"
    if body:
        md += body
    else:
        md += "（未能成功解析正文内容，可能是二进制或不支持的格式。）"
    return md


# ============== 门户接口相关 ==============

def get_portal_headers():
    return {
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Connection": "keep-alive",
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer": "https://i.hdu.edu.cn/?chosenItem=all&choseTagId=2-50",
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/143.0.0.0 Safari/537.36"
        ),
        "sec-ch-ua": '"Google Chrome";v="143", "Chromium";v="143", "Not A(Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
        "Cookie": COOKIE_STR_IHDU,
    }


def extract_real_page_url(wrapper_url: str) -> str:
    """
    wrapper_url 形如：
      http://i.hdu.edu.cn/mnews/_web/_apps/visit/api/recordArtVisit.mo?articleId=48052&...&linkUrl=ENCODED_URL
    真实页面在 linkUrl 这个参数里（URL 编码）
    """
    try:
        parsed = urlparse(wrapper_url)
        qs = parse_qs(parsed.query)
        link = qs.get("linkUrl", [None])[0]
        if link:
            return unquote(link)
    except Exception:
        pass
    return wrapper_url


def iter_portal_articles(max_articles: int | None = None):
    """
    通过门户 API，按页迭代文章元数据。

    注意：
    - beginIndex 是“页号（从 0 开始）”，不是偏移量。
    - pageSize 是每页条数。
    """
    headers = get_portal_headers()
    page_no = 0          # ✅ 页号
    fetched = 0
    total = None

    while True:
        params = {
            "siteId": 2,
            "columnId": 50,
            "beginIndex": page_no,                # ✅ 这里传页号
            "pageSize": PORTAL_PAGE_SIZE,
            "title": "",
            "imgLogo": "",
            "scope": 0,
            "createOrgName": "",
            "beginTime": "",
            "endTime": "",
            "createOrgId": "",
            # ✅ 每次请求动态生成一个“当前毫秒级时间戳”
            "reloadOtherArticle": str(int(time.time() * 1000)),
            "_p": "YXM9MiZ0PTEmcD0xJm09TiY_",
        }

        try:
            resp = requests.get(
                PORTAL_API_URL,
                params=params,
                headers=headers,
                timeout=20,
            )
            resp.raise_for_status()

            text = resp.text
            # ✅ 先简单判断一下是不是 JSON，避免直接 json() 把 HTML 卡死
            if not text.strip().startswith("{"):
                log(
                    f"⚠️ 非 JSON 响应 page_no={page_no}, "
                    f"status={resp.status_code}, 前 200 字：\n{text[:200]}"
                )
                break

            data = json.loads(text)
        except Exception as e:
            log(f"❌ 门户接口请求失败 page_no={page_no} | 原因: {e}")
            break

        if data.get("result") != "1":
            log(f"⚠️ 门户接口返回 result={data.get('result')} reason={data.get('reason')}")
            break

        if total is None:
            total = data.get("data", {}).get("count")
            log(f"ℹ️ 门户接口总条数: {total}")

        arts = data.get("data", {}).get("articles", [])
        log(f"DEBUG: page_no={page_no}, 本页返回 {len(arts)} 条")

        if not arts:
            log("ℹ️ 门户接口已无更多数据，结束。")
            break

        for art in arts:
            yield art
            fetched += 1
            if max_articles is not None and fetched >= max_articles:
                log(f"⏹ 已达到 max_articles={max_articles}，停止从门户拉取。")
                return

        page_no += 1     # ✅ 翻到下一页

        if total is not None and fetched >= total:
            log("ℹ️ 已遍历完所有门户文章。")
            break


# ============== AsyncWebCrawler 钩子：注入 Cookie 和头 ==============

async def on_page_context_created(page, context, **kwargs):
    """
    每次创建新浏览器上下文时，为 i.hdu.edu.cn 注入 Cookie
    """
    cookies = parse_cookie_str_to_list(COOKIE_STR_IHDU, "i.hdu.edu.cn")
    try:
        await context.add_cookies(cookies)
        log("✅ 已向浏览器上下文注入 i.hdu.edu.cn Cookie")
    except Exception as e:
        log(f"⚠️ 注入 Cookie 失败: {e}")


async def before_goto(page, url, context, config, **kwargs):
    """
    在 goto 前为 i.hdu.edu.cn 设置额外请求头（保持和浏览器一致）
    """
    if "i.hdu.edu.cn" not in url:
        return
    try:
        await page.set_extra_http_headers({
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
                      "image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
            "Accept-Language": "en-US,en;q=0.9",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Upgrade-Insecure-Requests": "1",
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/143.0.0.0 Safari/537.36"
            ),
        })
        log(f"➡️  即将访问（带 Cookie）：{url}")
    except Exception as e:
        log(f"⚠️ 设置额外请求头失败: {e}")


# ============== 门户爬取主逻辑 ==============

async def crawl_one_article(
    art,
    crawler,
    single_page_cfg,
    visited_urls: set,
    sem: asyncio.Semaphore,
    lock,
    page_count_ref,
    saved_pages_ref,
    attach_count_ref,
    pbar: tqdm,
    session: aiohttp.ClientSession,
):
    """
    并发抓取一篇门户文章 + 其附件
    """
    title = art.get("title")
    from_dep = art.get("from")
    wrapper_url = art.get("linkUrl") or art.get("articleUrl") or ""
    page_url = extract_real_page_url(wrapper_url)

    if not page_url:
        return

    # 去重
    async with lock:
        if page_url in visited_urls:
            return
        visited_urls.add(page_url)

    async with sem:
        log(f"[Portal] 抓取文章: {title} | {from_dep} | {page_url}")
        try:
            # 单页模式：arun 返回列表，取第 0 个
            results = await crawler.arun(page_url, config=single_page_cfg)
        except Exception as e:
            log(f"❌ 门户文章页面抓取失败: {page_url} | 原因: {e}")
            return

        if not results:
            log(f"⚠️ 门户文章页面无结果: {page_url}")
            return

        result = results[0]
        if not result.success:
            log(f"❌ 门户文章页面抓取失败: {page_url} | 状态: {result.status_code} | 错误: {result.error_message}")
            return

        url = result.url
        depth = result.metadata.get("depth", 0)

        # ==== 正文处理 ====
        md_content = ""
        if result.markdown is not None:
            if hasattr(result.markdown, "raw_markdown"):
                md_content = result.markdown.raw_markdown
            else:
                md_content = str(result.markdown)

        if not md_content or len(md_content.strip()) < WORD_MIN:
            # 回退用接口返回的 summary/content
            summary = (art.get("summary") or art.get("content") or "").replace("\u00a0", " ")
            if summary.strip():
                md_content = summary
            else:
                log(f"⚠️ 门户文章正文过少，且 summary 为空，跳过: {url}")
                return

        category = classify_url(url)
        cat_dir = os.path.join(PAGES_DIR, category)
        os.makedirs(cat_dir, exist_ok=True)

        filename = safe_filename_from_url(url)
        save_path = os.path.join(cat_dir, filename)

        # 计数 & 进度条更新
        async with lock:
            page_count_ref[0] += 1
            pbar.update(1)

        if os.path.exists(save_path):
            log(f"📄 [Portal] 已存在页面文件，跳过: {save_path}")
        else:
            try:
                with open(save_path, "w", encoding="utf-8") as f:
                    f.write(f"# 来源：{url}\n")
                    f.write(f"# 标题：{title}\n")
                    f.write(f"# 部门：{from_dep}\n")
                    f.write(f"# 分类：{category}\n")
                    f.write(f"# 深度：{depth}\n\n")
                    f.write(md_content)
                async with lock:
                    saved_pages_ref[0] += 1
            except Exception as e:
                log(f"❌ 门户文章保存失败: {url} | 原因: {e}")

        # ==== 附件处理 ====
        links = result.links or {}
        internal_links = links.get("internal", [])
        external_links = links.get("external", [])
        all_links = internal_links + external_links

        for link in all_links:
            href = link.get("href")
            if not href:
                continue

            full_url = urljoin(url, href)
            if not is_attachment(full_url):
                continue

            attach_category = classify_url(full_url)
            attach_cat_dir = os.path.join(ATTACH_DIR, attach_category)
            os.makedirs(attach_cat_dir, exist_ok=True)

            file_hash = hashlib.md5(full_url.encode("utf-8")).hexdigest()
            ext = os.path.splitext(full_url)[1].lower() or ".bin"
            raw_file_path = os.path.join(attach_cat_dir, file_hash + ext)
            md_attach_path = os.path.join(attach_cat_dir, file_hash + ".md")

            if os.path.exists(md_attach_path):
                log(f"📎 [Portal] 已存在附件解析文件，跳过: {md_attach_path}")
                continue

            if os.path.exists(raw_file_path):
                log(f"📎 [Portal] 已存在附件文件，跳过下载: {full_url}")
            else:
                log(f"📎 [Portal] 检测到附件，开始下载: {full_url}")
                ok = await download_file_async(full_url, raw_file_path, session)
                if not ok:
                    continue

            md_attach = await asyncio.to_thread(parse_attachment_to_markdown, raw_file_path, full_url)
            try:
                with open(md_attach_path, "w", encoding="utf-8") as f:
                    f.write(md_attach)
                async with lock:
                    attach_count_ref[0] += 1
                log(f"✅ [Portal] 附件解析并保存为 markdown: {md_attach_path}")
            except Exception as e:
                log(f"❌ [Portal] 附件 markdown 保存失败: {md_attach_path} | 原因: {e}")


async def crawl_portal_with_api(crawler, page_count_ref, saved_pages_ref, attach_count_ref):
    """
    并发版门户抓取：
    1）先用 API 拉文章列表
    2）起多个 worker 并发抓取
    """
    log("🌐 开始通过门户 API 并发抓取校园信息 ...")

    single_page_cfg = CrawlerRunConfig(
        scraping_strategy=LXMLWebScrapingStrategy(),
        markdown_generator=DefaultMarkdownGenerator(
            options={"ignore_links": False, "escape_html": False}
        ),
        process_iframes=True,
        remove_overlay_elements=True,
        word_count_threshold=WORD_MIN,
        stream=False,
        verbose=False,
    )

    # 先把要抓的文章都拉出来
    articles = list(iter_portal_articles())
    total = len(articles)
    log(f"ℹ️ 本轮计划抓取门户文章数: {total}")

    # 控制并发度，建议 3~8 之间，太大会把浏览器压垮
    CONCURRENCY = 8
    sem = asyncio.Semaphore(CONCURRENCY)

    visited_urls: set[str] = set()
    lock = asyncio.Lock()

    pbar = tqdm(total=total, desc="门户文章并发爬取", unit="篇")

    tasks = []
    async with aiohttp.ClientSession() as session:
        tasks = []
        for art in articles:
            # 超过 MAX_PAGES 就不再创建新任务
            if page_count_ref[0] >= MAX_PAGES:
                break
            t = asyncio.create_task(
                crawl_one_article(
                    art,
                    crawler,
                    single_page_cfg,
                    visited_urls,
                    sem,
                    lock,
                    page_count_ref,
                    saved_pages_ref,
                    attach_count_ref,
                    pbar,
                    session,  # 👈 把 session 传进去
                )
            )
            tasks.append(t)

    # 等所有任务跑完
    if tasks:
        await asyncio.gather(*tasks)

    pbar.close()
    log("✅ 门户并发爬取结束")


# ============== 主函数 ==============

async def main():
    os.makedirs(PAGES_DIR, exist_ok=True)
    os.makedirs(ATTACH_DIR, exist_ok=True)

    if os.path.exists(LOG_FILE):
        os.remove(LOG_FILE)

    log(f"🚀 开始爬取门户网站：i.hdu.edu.cn（只通过 API 拉取 mnews 文章）")
    log(f"🔢 最大文章数: {MAX_PORTAL_ARTICLES}, MAX_PAGES: {MAX_PAGES}")

    browser_cfg = BrowserConfig(
        headless=True,
        verbose=False,
        accept_downloads=True,
    )

    page_count = [0]
    saved_pages = [0]
    attach_count = [0]

    start_time = time.time()

    async with AsyncWebCrawler(config=browser_cfg) as crawler:
        # 注入 Cookie + 额外头
        crawler.crawler_strategy.set_hook("on_page_context_created", on_page_context_created)
        crawler.crawler_strategy.set_hook("before_goto", before_goto)

        await crawl_portal_with_api(
            crawler,
            page_count_ref=page_count,
            saved_pages_ref=saved_pages,
            attach_count_ref=attach_count,
        )

    duration = time.time() - start_time

    log("\n🎉 门户爬取任务完成！")
    log(f"🌐 实际处理文章页数：{page_count[0]}")
    log(f"✅ 成功保存文章数：{saved_pages[0]}")
    log(f"📎 解析附件数量：{attach_count[0]}")
    log(f"📁 页面目录：{PAGES_DIR}")
    log(f"📁 附件目录：{ATTACH_DIR}")
    log(f"⏱ 总耗时：{duration:.2f} 秒")


if __name__ == "__main__":
    asyncio.run(main())