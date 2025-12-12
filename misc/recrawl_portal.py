import asyncio
import json
import os
import hashlib
import shutil
import subprocess
import time
from urllib.parse import urljoin, urlparse

import aiohttp
import pdfplumber
from docx import Document
from openpyxl import load_workbook
from tqdm import tqdm

from crawl4ai import AsyncWebCrawler
from crawl4ai.async_configs import BrowserConfig, CrawlerRunConfig
from crawl4ai.content_scraping_strategy import LXMLWebScrapingStrategy

# ================= 配置区 =================
RETRY_LIST_FILE = "retry_list.json"
FAILED_LOG_FILE = "repair_failed.json" # 失败记录文件
ATTACH_DIR = "hdu_kb/attachments"
WORD_MIN = 20
SOFFICE_PATH = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
CONCURRENCY = 32  # 🚀 并发数：建议 3~8，太高可能会被反爬或卡死浏览器

# 🚨 配置 1：门户专用 Cookie (i.hdu.edu.cn)
COOKIE_CAS = """
route=64cbfac9de24c8ffe6d8d1e2a222a0e7; mnews=6DB3FABE201FF74F6558C317EDCAF4D6; _sop_session_=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIiLCJpYXQiOjE3NjU1MDA1MjQsInVpZCI6IjI1MjAwMjI4IiwiaGlkIjowLCJhbGlhcyI6IiIsImNuIjoiIiwidGlja2V0IjoiMDgwYzQ5Y2MyODVmNmJkNzhhNWY0ZThhMjA0MjQzYzYiLCJleHRyYSI6IiIsImV4cCI6MTc2NTUwNDEyNCwiZ3JvdXBOYW1lcyI6IiJ9.kgp6iewIWBkZfMDUDb9bodrWz_Xk00JjG_EsRgLaUhs; language=; sudyLoginToken=BAoKDIhxogIAAAAAALQYCBCbAQAAAC6TAgAAAAABSxQAAAUNBwwHDUFsbFNjaG9vbFVzZXJncm9fYmtzZ3JvX2NoeHlfYmtzQW55VXNlckludGVybmFsVXNlcnMJ5byg6ZGr55CzCDI1MjAwMjI4JDExOTYxNzRjLTRmMDktNDk1Ni1iNDZhLWRiOGZkYjg2ZDQyZA%3D%3D_d8PFRmpt4I0iU45KqgKLIw%3D%3D
""".strip()

# 🚨 配置 2：其他网站通用 Cookie (JSESSIONID)
COOKIE_JSESSION = """

JSESSIONID=FEE4F196C8BEB7BB67A16BD6E41CB5F3; sudy_sk=A811D5049C2D81E1807A2163BB4F437DCC4C72487A9AF564165840ABC67C2BB2ED117734E64B4B2395FA36BC5FBB6455BFCEF19455EC4E1F7B99D283F0757FACB9F015D42567F3D6F08EF02231BF75BE; language=
""".strip()

# ============== 核心逻辑：Cookie 路由 ==============

def get_cookie_str_for_url(url: str) -> str:
    if "i.hdu.edu.cn" in url:
        return COOKIE_CAS
    return COOKIE_JSESSION

def parse_cookie_str_to_list(cookie_str: str, domain: str):
    cookies = []
    for part in cookie_str.split(";"):
        part = part.strip()
        if not part or "=" not in part: continue
        name, value = part.split("=", 1)
        cookies.append({"name": name, "value": value, "domain": domain, "path": "/"})
    return cookies

# ============== 格式转换与解析工具 (保持不变) ==============
# (为了节省篇幅，这里使用了紧凑写法，功能与之前完全一致)

ATTACH_EXT = [".pdf", ".docx", ".xlsx", ".xls", ".doc"]
def is_attachment(url: str) -> bool: return any(url.lower().endswith(ext) for ext in ATTACH_EXT)
CATEGORY_MAP = {"kxyj":"科研","kyc":"科研","research":"科研","lab":"实验室","keylab":"实验室","xwzx":"新闻","xw":"新闻","news":"新闻","zsjy":"招生就业","zs":"招生就业","rcpy":"人才培养","jgsz":"机构设置","mnews":"门户","cbs":"财务资产"}
def classify_url(url: str) -> str:
    for k,v in CATEGORY_MAP.items(): 
        if k in url.lower(): return v
    return "其他"

def run_soffice(args):
    soffice = SOFFICE_PATH if os.path.exists(SOFFICE_PATH) else shutil.which("soffice")
    if not soffice: return False
    try:
        subprocess.check_call([soffice, "--headless"] + args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except: return False

def convert_xls_to_xlsx(p):
    from pathlib import Path
    p = Path(p).resolve()
    padded = p.with_name("PADDING_"+p.name)
    if not padded.exists():
        try: p.rename(padded); run_soffice(["--convert-to","xlsx","--outdir",str(p.parent),str(padded)])
        except: pass
    gen = p.parent/(padded.stem+".xlsx"); final = p.parent/(p.stem+".xlsx")
    if gen.exists(): gen.rename(final); return str(final)
    return None

def convert_docx_to_pdf(p):
    from pathlib import Path
    p = Path(p).resolve()
    if run_soffice(["--convert-to","pdf","--outdir",str(p.parent),str(p)]):
        pdf = p.parent/(p.stem+".pdf")
        if pdf.exists(): return str(pdf)
    return None

def extract_pdf_text(p):
    t=""
    try: 
        with pdfplumber.open(p) as f: 
            for page in f.pages: t+=(page.extract_text() or "")+"\n"
    except: pass
    return t.strip()

def extract_docx_text(p):
    t=""
    try: 
        d=Document(p); lines=[x.text.strip() for x in d.paragraphs if x.text.strip()]
        for tbl in d.tables: 
            for r in tbl.rows: lines.append("|".join([c.text.strip() for c in r.cells]))
        t="\n".join(lines).strip()
    except: pass
    if len(t)<200: 
        pdf=convert_docx_to_pdf(p)
        if pdf: return extract_pdf_text(pdf)
    return t

def extract_xlsx_text(p):
    try:
        wb=load_workbook(p, data_only=True); c=[]
        for s in wb.worksheets: 
            for r in s.iter_rows(values_only=True): c.append("|".join([str(x) for x in r if x]))
        return "\n".join(c)
    except: return ""

def extract_doc_text(path: str) -> str:
    """
    策略升级：不再用 antiword，而是先转 docx 再解析
    """
    try:
        # 1. 转为 docx
        docx_path = convert_doc_to_docx(path)
        if docx_path and os.path.exists(docx_path):
            # 2. 复用已有的 docx 解析逻辑
            return extract_docx_text(docx_path)
    except Exception:
        pass
        
    # 如果转换失败，还可以尝试用 antiword 兜底（可选）
    try:
        return subprocess.check_output(["antiword", path]).decode("utf-8", "ignore").strip()
    except:
        return ""

def convert_doc_to_docx(doc_path: str) -> str | None:
    from pathlib import Path
    doc = Path(doc_path).resolve()
    out_dir = doc.parent
    
    soffice = SOFFICE_PATH if os.path.exists(SOFFICE_PATH) else shutil.which("soffice")
    if not soffice: 
        return None
        
    try:
        # 1. 模拟 PADDING 逻辑，避免覆盖源文件
        padded = doc.with_name("PADDING_" + doc.name)
        if not padded.exists():
            doc.rename(padded)
            # 2. 调用 LibreOffice 转换 doc -> docx
            cmd = [soffice, "--headless", "--convert-to", "docx", "--outdir", str(out_dir), str(padded)]
            subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            # 3. 处理生成的文件名
            # LibreOffice 转换后的文件名通常是 PADDING_xxx.docx
            gen_docx = out_dir / (padded.stem + ".docx")
            final_docx = out_dir / (doc.stem + ".docx")
            
            if gen_docx.exists():
                gen_docx.rename(final_docx)
                return str(final_docx)
    except Exception as e:
        # print(f"doc转docx失败: {e}")
        pass
        
    return None

def parse_attachment_to_markdown(file_path, url):
    l=file_path.lower(); b=""
    if not os.path.exists(file_path):
        return f"# 附件来源：{url}\n\n文件下载失败或丢失。"
    try:
        if l.endswith(".pdf"): b=extract_pdf_text(file_path)
        elif l.endswith(".docx"): b=extract_docx_text(file_path)
        elif l.endswith(".xlsx"): b=extract_xlsx_text(file_path)
        elif l.endswith(".doc"): b=extract_doc_text(file_path)
        elif l.endswith(".xls"): 
             x=convert_xls_to_xlsx(file_path)
             if x: b=extract_xlsx_text(x)
    except: pass
    return f"# 附件来源：{url}\n\n本地文件：`{os.path.basename(file_path)}`\n\n{b}"

async def download_file_async(url, path, session):
    headers = {"User-Agent": "Mozilla/5.0", "Cookie": get_cookie_str_for_url(url)}
    if "i.hdu.edu.cn" in url: headers["Referer"] = "https://i.hdu.edu.cn/"
    try:
        async with session.get(url, headers=headers, timeout=30) as resp:
            if resp.status != 200: return False
            content = await resp.read()
            
            # 使用同步写，并强制 flush，确保数据写入硬盘
            with open(save_path, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno()) # <--- 关键：强制操作系统把缓冲区数据刷入硬盘
            
            return True
    except Exception as e:
        # print(f"下载失败 {url}: {e}")
        return False

# ============== 并发处理逻辑 ==============

async def process_one(crawler, item, config, session, sem, pbar, failed_list):
    """
    单个任务处理逻辑
    """
    url = item['url']
    path = item['file_path']
    old_title = item['title']

    async with sem: # 限制并发
        try:
            # 1. 爬取页面
            result = await crawler.arun(url, config=config)
            
            if not result.success:
                failed_list.append({"url": url, "path": path, "reason": f"Http Error {result.status_code}"})
                return

            md = result.markdown.raw_markdown if result.markdown else ""
            
            # 2. 验证内容是否有效
            if ("UsernamePassword" in md and "smsLogin" in md) or "统一身份认证" in md:
                failed_list.append({"url": url, "path": path, "reason": "Still Login Page"})
                return

            if len(md) < WORD_MIN:
                failed_list.append({"url": url, "path": path, "reason": "Content Too Short"})
                return

            # 3. 保存页面
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"# 来源：{url}\n# 标题：{old_title}\n# 修复时间：Refetched-Fast\n\n{md}")
            
            # 4. 处理附件
            links = result.links or {}
            all_links = links.get("internal", []) + links.get("external", [])
            
            for link in all_links:
                href = link.get("href")
                if not href: continue
                full_url = urljoin(url, href)
                
                if not is_attachment(full_url): continue
                
                # 计算路径
                cat = classify_url(full_url)
                cat_dir = os.path.join(ATTACH_DIR, cat)
                os.makedirs(cat_dir, exist_ok=True)
                file_hash = hashlib.md5(full_url.encode("utf-8")).hexdigest()
                ext = os.path.splitext(full_url)[1].lower()
                raw_path = os.path.join(cat_dir, file_hash + ext)
                md_path = os.path.join(cat_dir, file_hash + ".md")
                
                if os.path.exists(md_path): continue
                
                # 下载
                ok = await download_file_async(full_url, raw_path, session)
                if ok:
                    # 🛑 关键修复：下载完成后，稍微等一下，并检查文件完整性
                    retry_check = 0
                    while retry_check < 3:
                        if os.path.exists(raw_path) and os.path.getsize(raw_path) > 0:
                            break
                        await asyncio.sleep(0.5) # 等 0.5 秒
                        retry_check += 1

                    # 如果还是没文件，跳过
                    if not os.path.exists(raw_path):
                        failed_list.append({"url": full_url, "path": raw_path, "reason": "Download verified failed"})
                        continue

                    # 异步转同步调用解析，防止阻塞
                    # 注意：这里我们加一个 try-catch，如果解析失败不影响主流程
                    try:
                        md_content = await asyncio.to_thread(parse_attachment_to_markdown, raw_path, full_url)
                        with open(md_path, "w", encoding="utf-8") as f:
                            f.write(md_content)
                    except Exception as e:
                        # print(f"解析失败: {e}")
                        pass
            
        except Exception as e:
            failed_list.append({"url": url, "path": path, "reason": str(e)})
        finally:
            pbar.update(1)

async def main():
    if not os.path.exists(RETRY_LIST_FILE):
        print("❌ 未找到 retry_list.json")
        return

    with open(RETRY_LIST_FILE, "r", encoding="utf-8") as f:
        tasks = json.load(f)
    
    # 获取涉及的所有域名
    domains = set([urlparse(t['url']).netloc for t in tasks])
    print(f"🚀 准备并发修复 {len(tasks)} 个页面...")
    print(f"   涉及域名: {domains}")
    print(f"   并发数: {CONCURRENCY}")

    browser_cfg = BrowserConfig(headless=True)
    run_cfg = CrawlerRunConfig(
        scraping_strategy=LXMLWebScrapingStrategy(),
        word_count_threshold=WORD_MIN
    )

    # 注入 Cookie Hook
    async def on_ctx_created(page, context, **kwargs):
        # 1. 门户
        cas_cookies = parse_cookie_str_to_list(COOKIE_CAS, "i.hdu.edu.cn")
        if cas_cookies: await context.add_cookies(cas_cookies)
        # 2. 其他域名
        for d in domains:
            if "i.hdu.edu.cn" in d: continue
            js_cookies = parse_cookie_str_to_list(COOKIE_JSESSION, d)
            if js_cookies: await context.add_cookies(js_cookies)

    failed_list = [] # 记录失败
    sem = asyncio.Semaphore(CONCURRENCY) # 限制并发

    async with AsyncWebCrawler(config=browser_cfg) as crawler:
        crawler.crawler_strategy.set_hook("on_page_context_created", on_ctx_created)
        
        async with aiohttp.ClientSession() as session:
            pbar = tqdm(total=len(tasks), desc="修复进度", unit="页")
            
            # 创建任务列表
            coroutines = []
            for item in tasks:
                coroutines.append(process_one(crawler, item, run_cfg, session, sem, pbar, failed_list))
            
            # 执行所有任务
            await asyncio.gather(*coroutines)
            pbar.close()

    # 结算
    print(f"\n🎉 批量修复结束！")
    print(f"   成功: {len(tasks) - len(failed_list)}")
    print(f"   失败: {len(failed_list)}")

    if failed_list:
        with open(FAILED_LOG_FILE, "w", encoding="utf-8") as f:
            json.dump(failed_list, f, ensure_ascii=False, indent=2)
        print(f"⚠️ 失败记录已保存至: {FAILED_LOG_FILE}")
        print("   你可以检查该文件，看看是因为 Cookie 还是网络原因。")

    print("\n👉 完成后请运行 build_milvus_lite.py 更新索引！")

if __name__ == "__main__":
    asyncio.run(main())
