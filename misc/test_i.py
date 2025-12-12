#!/usr/bin/env python
# -*- coding: utf-8 -*-

import json
import requests
from urllib.parse import urlparse, parse_qs, unquote

# 和 crawl_hdu.py 保持一致，记得换成当前有效的 cookie
COOKIE_STR_IHDU = """
route=64cbfac9de24c8ffe6d8d1e2a222a0e7; mnews=DD15D71D89B483C4D5A4D657ADE07FD2; language=; _sop_session_=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIiLCJpYXQiOjE3NjU0MTg0MjQsInVpZCI6IjI1MjAwMjI4IiwiaGlkIjowLCJhbGlhcyI6IiIsImNuIjoiIiwidGlja2V0IjoiNzdjYmI0NzIyYmQ3YjIyNTJkNTcyMjczZGZhOGUyMzAiLCJleHRyYSI6IiIsImV4cCI6MTc2NTQyMjAyNCwiZ3JvdXBOYW1lcyI6IiJ9.eG6zCXgoaf71S10PHQjZK4HNEnQS8huJnI21sk5SNRg; sudyLoginToken=BAoKAyM9mgIAAAAAAJOWNwubAQAAAC6TAgAAAAABSxQAAAAJ5byg6ZGr55CzCDI1MjAwMjI4JGU2NmI3MmY5LWU5MDQtNGEwMS05MmRhLTczNWUxNzZjODJlMQ%3D%3D_K%2Fa2pJxfhs3UOCTAJuUJ4w%3D%3D
""".strip()

PORTAL_API_URL = "https://i.hdu.edu.cn/mnews/_web/customized/getPortalArticleList16ByUser.jsp"


def get_headers():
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
      http://i.hdu.edu.cn/mnews/_web/_apps/visit/api/recordArtVisit.mo?articleId=48052&columnId=14%2C50&linkUrl=...

    真实页面在 linkUrl 这个参数里（URL 编码过）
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


def main():
    params = {
        "siteId": 2,
        "columnId": 50,          # 50 = “全部信息”
        "beginIndex": 0,
        "pageSize": 20,          # 可以后面调大，比如 100
        "title": "",
        "imgLogo": "",
        "scope": 0,
        "createOrgName": "",
        "beginTime": "",
        "endTime": "",
        "createOrgId": "",
        "reloadOtherArticle": "1765420110366",
        "_p": "YXM9MiZ0PTEmcD0xJm09TiY_",   # 原样照抄即可
    }

    resp = requests.get(PORTAL_API_URL, params=params, headers=get_headers(), timeout=20)
    resp.raise_for_status()
    data = resp.json()

    print("result =", data.get("result"), "reason =", data.get("reason"))
    total = data.get("data", {}).get("count")
    print("总条数 count =", total)

    arts = data.get("data", {}).get("articles", [])
    print("本页返回条数 =", len(arts))

    for i, art in enumerate(arts, start=1):
        title = art.get("title")
        from_dep = art.get("from")
        summary = (art.get("summary") or "").replace("\u00a0", " ")
        wrapper_url = art.get("linkUrl") or art.get("articleUrl") or ""
        real_url = extract_real_page_url(wrapper_url)

        print(f"\n--- 第 {i} 条 ---")
        print("标题:", title)
        print("部门:", from_dep)
        print("摘要:", summary[:120] + ("..." if len(summary) > 120 else ""))
        print("记录访问 URL:", wrapper_url)
        print("真实页面 URL:", real_url)


if __name__ == "__main__":
    main()