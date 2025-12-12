#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
单文件 .xls 解析测试脚本

用法：
    python test_xls_parse.py /path/to/file.xls
"""

import sys
import os
import struct
import subprocess
import shutil
from pathlib import Path

# ===== 可选：如果装了 LibreOffice，改成你机器上的路径 =====
SOFFICE_PATH = "/Applications/LibreOffice.app/Contents/MacOS/soffice"


def log(title, msg=""):
    print(f"\n=== {title} ===")
    if msg:
        print(msg)


def detect_header(path: Path):
    with open(path, "rb") as f:
        header = f.read(8)
    print("前 8 字节（hex）:", header.hex())
    if header.startswith(b"PK\x03\x04"):
        print("→ 这是一个 ZIP 头，看起来更像 xlsx/压缩包 而不是传统 xls。")
    elif header.startswith(b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"):
        print("→ 检测到 OLE2 头，应该是传统 .xls（二进制 Excel）。")
    else:
        print("→ 不是典型的 xls 头，可能是别的格式改了后缀。")


def try_xlrd(path: Path):
    log("步骤 1：尝试用 xlrd 直接解析 .xls")
    try:
        import xlrd
    except ImportError:
        print("未安装 xlrd，请先执行：pip install 'xlrd==1.2.0'")
        return ""

    try:
        book = xlrd.open_workbook(str(path))
        print("xlrd 打开成功，工作表数量:", book.nsheets)
        lines = []
        for sheet in book.sheets():
            print(f"- 工作表: {sheet.name} 行数: {sheet.nrows}, 列数: {sheet.ncols}")
            lines.append(f"# 工作表: {sheet.name}")
            max_rows = min(sheet.nrows, 20)  # 只看前 20 行
            for r in range(max_rows):
                row = sheet.row_values(r)
                cells = [str(c).strip() for c in row if str(c).strip() != ""]
                if cells:
                    line = " | ".join(cells)
                    lines.append(line)
        text = "\n".join(lines).strip()
        print("\n[xlrd 抽取预览前 20 行]:")
        print(text[:1000] or "（没有抽到任何文本）")
        return text
    except Exception as e:
        print("xlrd 解析失败：", repr(e))
        return ""


def convert_xls_to_xlsx(path: Path) -> Path | None:
    log("步骤 2：尝试用 LibreOffice 将 xls 转为 xlsx")

    soffice_cmd = None
    if SOFFICE_PATH and Path(SOFFICE_PATH).exists():
        soffice_cmd = SOFFICE_PATH
    else:
        soffice_cmd = shutil.which("soffice")

    if not soffice_cmd:
        print("找不到 soffice 可执行文件，跳过 xls -> xlsx 转换")
        return None

    out_dir = path.parent
    cmd = [
        soffice_cmd,
        "--headless",
        "--convert-to", "xlsx",
        "--outdir", str(out_dir),
        str(path),
    ]
    print("执行命令:", " ".join(cmd))
    try:
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print("LibreOffice 转换失败：", repr(e))
        return None

    xlsx_path = out_dir / (path.stem + ".xlsx")
    if xlsx_path.exists():
        print("转换成功，生成文件:", xlsx_path)
        return xlsx_path
    else:
        print("转换后未找到 xlsx 文件:", xlsx_path)
        return None


def try_openpyxl_xlsx(path: Path):
    log("步骤 3：尝试用 openpyxl 解析 xlsx")
    try:
        from openpyxl import load_workbook
    except ImportError:
        print("未安装 openpyxl，请先执行：pip install openpyxl")
        return ""

    try:
        wb = load_workbook(str(path), data_only=True)
        print("openpyxl 打开成功，工作表数量:", len(wb.worksheets))
        lines = []
        for sheet in wb.worksheets:
            print(f"- 工作表: {sheet.title}")
            lines.append(f"# 工作表: {sheet.title}")
            max_rows = 0
            for i, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                if i > 20:
                    break
                cells = [str(c) for c in row if c not in (None, "")]
                if cells:
                    lines.append(" | ".join(cells))
                    max_rows += 1
            if max_rows == 0:
                lines.append("（该表前 20 行没有非空单元格）")
        text = "\n".join(lines).strip()
        print("\n[openpyxl 抽取预览前 20 行]:")
        print(text[:1000] or "（没有抽到任何文本）")
        return text
    except Exception as e:
        print("openpyxl 解析失败：", repr(e))
        return ""


def convert_xls_to_pdf(path: Path) -> Path | None:
    log("步骤 4：尝试用 LibreOffice 将 xls 转为 pdf")

    soffice_cmd = None
    if SOFFICE_PATH and Path(SOFFICE_PATH).exists():
        soffice_cmd = SOFFICE_PATH
    else:
        soffice_cmd = shutil.which("soffice")

    if not soffice_cmd:
        print("找不到 soffice 可执行文件，跳过 xls -> pdf 转换")
        return None

    out_dir = path.parent
    cmd = [
        soffice_cmd,
        "--headless",
        "--convert-to", "pdf",
        "--outdir", str(out_dir),
        str(path),
    ]
    print("执行命令:", " ".join(cmd))
    try:
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print("LibreOffice 转换 pdf 失败：", repr(e))
        return None

    pdf_path = out_dir / (path.stem + ".pdf")
    if pdf_path.exists():
        print("转换成功，生成文件:", pdf_path)
        return pdf_path
    else:
        print("转换后未找到 pdf 文件:", pdf_path)
        return None


def try_pdfplumber(path: Path):
    log("步骤 5：尝试用 pdfplumber 解析 pdf")
    try:
        import pdfplumber
    except ImportError:
        print("未安装 pdfplumber，请先执行：pip install pdfplumber")
        return ""

    try:
        text = ""
        with pdfplumber.open(str(path)) as pdf:
            print("pdf 页数:", len(pdf.pages))
            for i, page in enumerate(pdf.pages):
                if i >= 3:  # 只看前 3 页
                    break
                page_text = page.extract_text() or ""
                text += page_text + "\n"
        text = text.strip()
        print("\n[pdfplumber 抽取预览前几页文本]:")
        print(text[:1000] or "（没有抽到任何文本）")
        return text
    except Exception as e:
        print("pdfplumber 解析失败：", repr(e))
        return ""


def main():
    if len(sys.argv) < 2:
        print("用法：python test_xls_parse.py /path/to/file.xls")
        sys.exit(1)

    path = Path(sys.argv[1]).expanduser().resolve()
    if not path.exists():
        print("文件不存在：", path)
        sys.exit(1)

    log("目标文件", str(path))

    # 0. 看一下文件头
    detect_header(path)

    # 1. xlrd 直接读
    text_xlrd = try_xlrd(path)

    # 2. LibreOffice -> xlsx -> openpyxl
    text_xlsx = ""
    xlsx_path = convert_xls_to_xlsx(path)
    if xlsx_path:
        text_xlsx = try_openpyxl_xlsx(xlsx_path)

    # 3. LibreOffice -> pdf -> pdfplumber
    text_pdf = ""
    pdf_path = convert_xls_to_pdf(path)
    if pdf_path:
        text_pdf = try_pdfplumber(pdf_path)

    log("总结")
    print("xlrd 抽到的文本长度:", len(text_xlrd))
    print("xlsx(openpyxl) 抽到的文本长度:", len(text_xlsx))
    print("pdf(pdfplumber) 抽到的文本长度:", len(text_pdf))

    print("\n如果三个长度都是 0 或很小，很可能：")
    print("- 这个 xls 本身几乎没有纯文本（可能是图片/图形/复杂对象）")
    print("- 或者是加密/损坏/非常古老的特殊格式，需要人工打开查看。")


if __name__ == "__main__":
    main()