import asyncio
import os
import time
import hashlib
from urllib.parse import urljoin

import requests
from tqdm import tqdm

import pdfplumber
from docx import Document
from openpyxl import load_workbook

from crawl4ai import AsyncWebCrawler
from crawl4ai.async_configs import BrowserConfig, CrawlerRunConfig
from crawl4ai.deep_crawling import BFSDeepCrawlStrategy
from crawl4ai.content_scraping_strategy import LXMLWebScrapingStrategy
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator

from crawl4ai.async_configs import BrowserConfig, CrawlerRunConfig

import subprocess
import xlrd
from openpyxl import load_workbook
from bs4 import BeautifulSoup

import shutil
import tempfile
from pathlib import Path

from playwright.async_api import Page, BrowserContext 

from urllib.parse import urlparse, parse_qs, unquote
import json

# ============== 基本配置 ==============
START_URL = "https://i.hdu.edu.cn/mnews/_s2/bb/b4/c50a48052/page.psp"

BASE_OUTPUT_DIR = "hdu_kb"
PAGES_DIR = os.path.join(BASE_OUTPUT_DIR, "pages")
ATTACH_DIR = os.path.join(BASE_OUTPUT_DIR, "attachments")
LOG_FILE = "crawl_hdu.log"

MAX_DEPTH = 6        # 爬取深度
MAX_PAGES = 200000     # 最大页面数量（防炸）
WORD_MIN = 20        # 过滤超短页面

PROFILE_PATH = "/Users/akaze/.crawl4ai/profiles/hdu-portal"

COOKIE_STR_IHDU = """
route=64cbfac9de24c8ffe6d8d1e2a222a0e7; mnews=B7BEB50949499026EA79C4ABC350A142; language=; _sop_session_=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIiLCJpYXQiOjE3NjU0MTg0MjQsInVpZCI6IjI1MjAwMjI4IiwiaGlkIjowLCJhbGlhcyI6IiIsImNuIjoiIiwidGlja2V0IjoiNzdjYmI0NzIyYmQ3YjIyNTJkNTcyMjczZGZhOGUyMzAiLCJleHRyYSI6IiIsImV4cCI6MTc2NTQyMjAyNCwiZ3JvdXBOYW1lcyI6IiJ9.eG6zCXgoaf71S10PHQjZK4HNEnQS8huJnI21sk5SNRg; sudyLoginToken=BAoKDIhxogIAAAAAAN9cIwubAQAAAC6TAgAAAAABSxQAAAUNBwwHDUFsbFNjaG9vbFVzZXJncm9fYmtzZ3JvX2NoeHlfYmtzQW55VXNlckludGVybmFsVXNlcnMJ5byg6ZGr55CzCDI1MjAwMjI4JGE3MDMwYTA2LWM1MGEtNGUwNy1iY2Q4LTY3OTAwNGYxMDA2Mw%3D%3D_DUVy3xdvINJUDtW1mr1kjQ%3D%3D
""".strip()

SOFFICE_PATH = "/Applications/LibreOffice.app/Contents/MacOS/soffice"

PORTAL_API_URL = "https://i.hdu.edu.cn/mnews/_web/customized/getPortalArticleList16ByUser.jsp"

# 一次取多少条；你可以先 50/100 试试，再视情况放大
PORTAL_PAGE_SIZE = 50

# 安全阈值，最多从门户拉多少条，防止一次全 10524 条太慢
MAX_PORTAL_ARTICLES = 2000   # 后面你可以慢慢加大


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


def is_valid_page(url: str) -> bool:
    lower = url.lower()
    return all(p not in lower for p in EXCLUDE_PATTERNS)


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
            "domain": domain,   # 例如 "i.hdu.edu.cn"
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

    # 选一个可用的 soffice 命令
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
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log(f"⚠️ LibreOffice 转换失败: {xls_path} | 原因: {e}")
        return None

    xlsx_path = out_dir / (xls_path.stem + ".xlsx")
    if not xlsx_path.exists():
        log(f"⚠️ 转换后未找到 xlsx 文件: {xlsx_path}")
        return None

    return str(xlsx_path)

def convert_docx_to_pdf(docx_path: str) -> str | None:
    from pathlib import Path
    import subprocess, shutil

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
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log(f"⚠️ LibreOffice 转 docx -> pdf 失败: {docx} | 原因: {e}")
        return None

    pdf_path = out_dir / (docx.stem + ".pdf")
    if not pdf_path.exists():
        log(f"⚠️ 转换后未找到 pdf 文件: {pdf_path}")
        return None

    return str(pdf_path)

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
    通过门户接口，按页迭代所有文章元数据。
    max_articles: 限制最多拉多少条，None 表示不限制
    """
    headers = get_portal_headers()
    begin_index = 0
    fetched = 0
    total = None

    while True:
        params = {
            "siteId": 2,
            "columnId": 50,              # 50 = 全部信息
            "beginIndex": begin_index,
            "pageSize": PORTAL_PAGE_SIZE,
            "title": "",
            "imgLogo": "",
            "scope": 0,
            "createOrgName": "",
            "beginTime": "",
            "endTime": "",
            "createOrgId": "",
            "reloadOtherArticle": "1765420110366",
            "_p": "YXM9MiZ0PTEmcD0xJm09TiY_",
        }

        try:
            resp = requests.get(PORTAL_API_URL, params=params, headers=headers, timeout=20)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            log(f"❌ 门户接口请求失败 beginIndex={begin_index} | 原因: {e}")
            break

        if data.get("result") != "1":
            log(f"⚠️ 门户接口返回 result={data.get('result')} reason={data.get('reason')}")
            break

        if total is None:
            total = data.get("data", {}).get("count")
            log(f"ℹ️ 门户接口总条数: {total}")

        arts = data.get("data", {}).get("articles", [])
        if not arts:
            log("ℹ️ 门户接口已无更多数据，结束。")
            break

        for art in arts:
            yield art
            fetched += 1
            if max_articles is not None and fetched >= max_articles:
                log(f"⏹ 已达到 max_articles={max_articles}，停止从门户拉取。")
                return

        begin_index += PORTAL_PAGE_SIZE
        if total is not None and begin_index >= total:
            log("ℹ️ 已遍历完所有门户文章。")
            break

# ============== 附件下载与解析 ==============

def download_file(url: str, save_path: str) -> bool:
    """模拟浏览器 curl 的下载请求头，绕过 403"""
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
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
    import pdfplumber
    text = ""
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            text += (page.extract_text() or "") + "\n"
    return text.strip()


def extract_docx_text(path: str) -> str:
    """
    解析 docx：
    1. 先 docx -> pdf -> pdfplumber（更完整）
    2. 如果失败，再回退到 python-docx
    """
    # 1) 先走 LibreOffice 路线
    pdf_path = convert_docx_to_pdf(path)
    if pdf_path:
        try:
            text = extract_pdf_text(pdf_path)
            if len(text.strip()) > 20:  # 简单认为有点内容
                return text
        except Exception as e:
            log(f"⚠️ pdfplumber 解析 docx 转换的 pdf 失败: {pdf_path} | 原因: {e}")

    # 2) 回退：用 python-docx
    try:
        from docx import Document
        doc = Document(path)
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    except Exception as e:
        log(f"⚠️ python-docx 解析 docx 失败: {path} | 原因: {e}")
        return ""


def extract_xlsx_text(path: str) -> str:
    """用 openpyxl 解析 xlsx 为文本"""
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
    # 先转成 xlsx
    xlsx_path = convert_xls_to_xlsx(path)
    if not xlsx_path:
        # 转换失败就直接返回空字符串，交给上层决定怎么提示
        return ""

    try:
        return extract_xlsx_text(xlsx_path)
    except Exception as e:
        log(f"⚠️ 解析转换后的 xlsx 失败: {xlsx_path} | 原因: {e}")
        return ""

def extract_doc_text(path: str) -> str:
    """
    解析老式 .doc（用 antiword）
    需要系统已安装 antiword:  brew install antiword
    """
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
        elif lower.endswith(".doc"):
            body = extract_doc_text(file_path)
        elif lower.endswith(".xls"):
            body = extract_xls_text(file_path)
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

async def on_page_context_created(page: Page, context: BrowserContext, **kwargs):
    """
    在每个浏览器 context 创建后，统一注入 i.hdu.edu.cn 的登录 Cookie。
    这样之后访问任何 i.hdu.edu.cn 的页面，都是登陆态。
    """
    cookies = parse_cookie_str_to_list(COOKIE_STR_IHDU, domain="i.hdu.edu.cn")
    # 也可以用 ".i.hdu.edu.cn"，看你 cookie 的 domain 设置习惯
    await context.add_cookies(cookies)
    return page


async def before_goto(page: Page, context: BrowserContext, url: str, **kwargs):
    """
    在每次跳转之前，如果是 i.hdu.edu.cn 的页面，补充一些头（可选）。
    """
    if "i.hdu.edu.cn" in url:
        await page.set_extra_http_headers({
            "Referer": "https://i.hdu.edu.cn/",
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/143.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        })
    return page

# ============== 门户网站深度爬虫 ==============
async def crawl_portal_with_api(crawler, visited_urls: set, page_count_ref, saved_pages_ref, attach_count_ref):
    """
    使用门户 API 作为“索引”，批量抓取 i.hdu.edu.cn/mnews 下的通知/公告。
    三个 *_ref 是 list，里面只有一个整数，用来在多函数之间“传引用”。
    """
    log("🌐 开始通过门户 API 抓取校园信息 ...")

    # 单页爬取配置：不做深度 BFS，只抓这个 URL
    single_page_cfg = CrawlerRunConfig(
        scraping_strategy=LXMLWebScrapingStrategy(),
        markdown_generator=DefaultMarkdownGenerator(
            options={"ignore_links": False, "escape_html": False}
        ),
        process_iframes=True,
        remove_overlay_elements=True,
        word_count_threshold=WORD_MIN,
        stream=False,         # 单页模式，用 list 接结果
        verbose=False,
    )

    for art in iter_portal_articles(max_articles=MAX_PORTAL_ARTICLES):
        title = art.get("title")
        from_dep = art.get("from")
        wrapper_url = art.get("linkUrl") or art.get("articleUrl") or ""
        page_url = extract_real_page_url(wrapper_url)

        if not page_url:
            continue

        # 全局 URL 去重
        if page_url in visited_urls:
            continue
        visited_urls.add(page_url)

        log(f"[Portal] 抓取文章: {title} | {from_dep} | {page_url}")

        try:
            results = await crawler.arun(page_url, config=single_page_cfg)
        except Exception as e:
            log(f"❌ 门户文章页面抓取失败: {page_url} | 原因: {e}")
            continue

        if not results:
            log(f"⚠️ 门户文章页面无结果: {page_url}")
            continue

        # single_page_cfg + stream=False → results 是 list，取第 1 个
        result = results[0]
        page_count_ref[0] += 1

        if not result.success:
            log(f"❌ 门户文章页面抓取失败: {page_url} | 状态: {result.status_code} | 错误: {result.error_message}")
            continue

        depth = result.metadata.get("depth", 0)  # 这里一般就是 0
        url = result.url

        # ====== 复用你原来的“保存页面 markdown”的逻辑 ======
        md_content = ""
        if result.markdown is not None:
            if hasattr(result.markdown, "raw_markdown"):
                md_content = result.markdown.raw_markdown
            else:
                md_content = str(result.markdown)

        if not md_content or len(md_content.strip()) < WORD_MIN:
            # 页面正文过少的话，可以用接口里的 summary 来兜底
            summary = (art.get("summary") or art.get("content") or "").replace("\u00a0", " ")
            if summary.strip():
                md_content = summary
            else:
                log(f"⚠️ 门户文章正文过少，且 summary 为空，跳过: {url}")
                continue

        category = classify_url(url)
        cat_dir = os.path.join(PAGES_DIR, category)
        os.makedirs(cat_dir, exist_ok=True)

        filename = safe_filename_from_url(url)
        save_path = os.path.join(cat_dir, filename)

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
                saved_pages_ref[0] += 1
            except Exception as e:
                log(f"❌ 门户文章保存失败: {url} | 原因: {e}")

        # ====== 复用你原来的“附件处理逻辑” ======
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
                ok = download_file(full_url, raw_file_path)
                if not ok:
                    continue

            md_attach = parse_attachment_to_markdown(raw_file_path, full_url)
            try:
                with open(md_attach_path, "w", encoding="utf-8") as f:
                    f.write(md_attach)
                attach_count_ref[0] += 1
                log(f"✅ [Portal] 附件解析并保存为 markdown: {md_attach_path}")
            except Exception as e:
                log(f"❌ [Portal] 附件 markdown 保存失败: {md_attach_path} | 原因: {e}")

        # 全局安全退出（再叠加你原来的 MAX_PAGES 逻辑）
        if page_count_ref[0] >= MAX_PAGES:
            log(f"🔚 已达到 MAX_PAGES={MAX_PAGES}，停止门户爬取。")
            break

# ============== 主爬虫逻辑（官方 API 写法） ==============
async def main():
    os.makedirs(PAGES_DIR, exist_ok=True)
    os.makedirs(ATTACH_DIR, exist_ok=True)

    # 清空旧日志
    if os.path.exists(LOG_FILE):
        os.remove(LOG_FILE)

    log(f"🚀 开始深度爬取：{START_URL}")
    log(f"🔢 最大深度: {MAX_DEPTH}, 最大页面数: {MAX_PAGES}")

    # 浏览器配置：按官方文档使用 BrowserConfig  [oai_citation:2‡Crawl4AI Documentation](https://docs.crawl4ai.com/advanced/file-downloading/)
    browser_cfg = BrowserConfig(
    headless=True,              # 爬虫跑的时候可以关掉界面，调试时可以改成 False
    verbose=False,
    accept_downloads=True,
    # use_managed_browser=True,   # 关键1：启用 Managed Browser（持久身份）
    # browser_type="chromium",    # 默认就是 chromium，这里显式写一下
    # user_data_dir=PROFILE_PATH  # 关键2：指向你刚才登录过的 profile 目录
)

    # 深度爬取策略：BFSDeepCrawlStrategy（广度优先）  [oai_citation:3‡Crawl4AI Documentation](https://docs.crawl4ai.com/core/deep-crawling/)
    deep_strategy = BFSDeepCrawlStrategy(
        max_depth=MAX_DEPTH,
        include_external=False,
        max_pages=MAX_PAGES,
    )

    # Markdown 生成策略：DefaultMarkdownGenerator  [oai_citation:4‡Crawl4AI Documentation](https://docs.crawl4ai.com/core/markdown-generation/)
    md_generator = DefaultMarkdownGenerator(
        options={
            "ignore_links": False,
            "escape_html": False,
        }
    )

    # 运行配置：CrawlerRunConfig（官方推荐方式）  [oai_citation:5‡Crawl4AI Documentation](https://docs.crawl4ai.com/core/simple-crawling/)
    run_cfg = CrawlerRunConfig(
        deep_crawl_strategy=deep_strategy,
        scraping_strategy=LXMLWebScrapingStrategy(),
        markdown_generator=md_generator,
        exclude_external_links=True,
        process_iframes=True,
        remove_overlay_elements=True,
        word_count_threshold=WORD_MIN,
        stream=True,       # 使用流式模式，实时处理每个页面  [oai_citation:6‡Crawl4AI Documentation](https://docs.crawl4ai.com/core/deep-crawling/)
        verbose=False,     # 如需 Crawl4AI 自己的 debug 日志可设 True
    )

    start_time = time.time()
    page_count = [0]
    saved_pages = [0]
    attach_count = [0]
    visited_urls = set()

    # 用 tqdm 作为总进度条（上限就是 MAX_PAGES）
    pbar = tqdm(total=MAX_PAGES, desc="爬取+保存进度", unit="页")

    async with AsyncWebCrawler(config=browser_cfg) as crawler:
        # 官方文档中的流式遍历写法：async for result in await crawler.arun(...)  [oai_citation:7‡Crawl4AI Documentation](https://docs.crawl4ai.com/core/deep-crawling/)
        crawler.crawler_strategy.set_hook("on_page_context_created", on_page_context_created)
        crawler.crawler_strategy.set_hook("before_goto", before_goto)
        async for result in await crawler.arun(START_URL, config=run_cfg):
            page_count[0] += 1
            pbar.update(1)

            url = result.url
            visited_urls.add(url)
            depth = result.metadata.get("depth", 0)
            log(f"[Depth {depth}] 正在处理页面: {url}")

            if not result.success:
                log(f"❌ 页面抓取失败: {url} | 状态: {result.status_code} | 错误: {result.error_message}")
                continue

            if not is_valid_page(url):
                log(f"⏭ 跳过无效/噪声页面: {url}")
                continue

            # 处理正文 markdown
            md_content = ""
            if result.markdown is not None:
                # 有些配置下 result.markdown 是对象（含 raw_markdown/fit_markdown） [oai_citation:8‡Crawl4AI Documentation](https://docs.crawl4ai.com/core/markdown-generation/)
                if hasattr(result.markdown, "raw_markdown"):
                    md_content = result.markdown.raw_markdown
                else:
                    md_content = str(result.markdown)

            if not md_content or len(md_content.strip()) < WORD_MIN:
                log(f"⚠️ 页面正文过少，跳过: {url}")
            else:
                category = classify_url(url)
                cat_dir = os.path.join(PAGES_DIR, category)
                os.makedirs(cat_dir, exist_ok=True)

                filename = safe_filename_from_url(url)
                save_path = os.path.join(cat_dir, filename)

                # ⭐ 如果文件已经存在，直接跳过，避免重复解析/覆盖
                if os.path.exists(save_path):
                    log(f"📄 已存在页面文件，跳过: {save_path}")
                else:   
                    try:
                        with open(save_path, "w", encoding="utf-8") as f:
                            f.write(f"# 来源：{url}\n")
                            f.write(f"# 分类：{category}\n")
                            f.write(f"# 深度：{depth}\n\n")
                            f.write(md_content)
                        saved_pages += 1
                    except Exception as e:
                        log(f"❌ 保存页面失败: {url} | 原因: {e}")

            # 处理附件链接（从 links.internal / links.external 中找带附件后缀的） [oai_citation:9‡Crawl4AI Documentation](https://docs.crawl4ai.com/core/link-media/)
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

                # 原始文件保存路径
                file_hash = hashlib.md5(full_url.encode("utf-8")).hexdigest()
                ext = os.path.splitext(full_url)[1].lower() or ".bin"
                raw_file_path = os.path.join(attach_cat_dir, file_hash + ext)
                md_attach_path = os.path.join(attach_cat_dir, file_hash + ".md")

                # ⭐ 如果解析后的 md 已经存在，说明之前完整处理过，直接全部跳过
                if os.path.exists(md_attach_path):
                    log(f"📎 已存在附件解析文件，跳过: {md_attach_path}")
                    continue

                # 原始二进制文件不存在才下载
                if os.path.exists(raw_file_path):
                    log(f"📎 已存在附件文件，跳过下载: {full_url}")
                else:
                    log(f"📎 检测到附件，开始下载: {full_url}")
                    ok = download_file(full_url, raw_file_path)
                    if not ok:
                        continue

                # 现在解析为 markdown（此时 md 一定不存在）
                md_attach = parse_attachment_to_markdown(raw_file_path, full_url)
                try:
                    with open(md_attach_path, "w", encoding="utf-8") as f:
                        f.write(md_attach)
                    attach_count += 1
                    log(f"✅ 附件解析并保存为 markdown: {md_attach_path}")
                except Exception as e:
                    log(f"❌ 附件 markdown 保存失败: {md_attach_path} | 原因: {e}")

            # 安全退出条件
            if page_count[0] >= MAX_PAGES:
                log(f"🔚 已达到最大页面数 {MAX_PAGES}，停止爬取。")
                break
            await crawl_portal_with_api(
            crawler,
            visited_urls=visited_urls,
            page_count_ref=page_count,
            saved_pages_ref=saved_pages,
            attach_count_ref=attach_count,
            )   

    pbar.close()
    duration = time.time() - start_time

    log("\n🎉 爬取任务完成！")
    log(f"🌐 实际处理页面数：{page_count}")
    log(f"✅ 成功保存页面数：{saved_pages}")
    log(f"📎 解析附件数量：{attach_count}")
    log(f"📁 页面目录：{PAGES_DIR}")
    log(f"📁 附件目录：{ATTACH_DIR}")
    log(f"⏱ 总耗时：{duration:.2f} 秒")


if __name__ == "__main__":
    asyncio.run(main())