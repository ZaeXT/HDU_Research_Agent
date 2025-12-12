import os
import subprocess
from pathlib import Path

import pdfplumber
from openpyxl import load_workbook

# 跟爬虫脚本保持一致
BASE_OUTPUT_DIR = "hdu_kb"
ATTACH_DIR = os.path.join(BASE_OUTPUT_DIR, "attachments")

SOFFICE_PATH = "/Applications/LibreOffice.app/Contents/MacOS/soffice"


def log(msg: str):
    print(msg)


def get_soffice_cmd() -> str | None:
    if SOFFICE_PATH and Path(SOFFICE_PATH).exists():
        return SOFFICE_PATH
    cmd = shutil.which("soffice")
    return cmd


def extract_pdf_text(path: str) -> str:
    text = ""
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            text += (page.extract_text() or "") + "\n"
    return text.strip()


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


def update_md_for_attachment(padded_file: Path, body: str):
    """
    根据 PADDING_ 文件名找到对应的 .md，并用真正解析到的 body 覆盖“占位内容”
    PADDING_<hash>.ext  ->  <hash>.md
    """
    stem = padded_file.stem  # e.g. PADDING_abc123
    if not stem.startswith("PADDING_"):
        log(f"⚠️ 非 PADDING_ 文件，跳过: {padded_file}")
        return

    file_hash = stem[len("PADDING_"):]  # 去掉前缀
    md_path = padded_file.parent / f"{file_hash}.md"

    if not md_path.exists():
        log(f"⚠️ 找不到对应的 markdown 文件: {md_path}")
        return

    # 读旧 md，把前两行“来源 / 本地文件”保留
    try:
        old = md_path.read_text(encoding="utf-8")
    except Exception as e:
        log(f"⚠️ 读取旧 md 失败: {md_path} | 原因: {e}")
        return

    lines = old.splitlines()
    header_lines = []

    for line in lines:
        header_lines.append(line)
        # 保留到第一段空行结束（大概率是原始头部）
        if line.strip() == "" and len(header_lines) > 1:
            break

    header = "\n".join(header_lines).strip()
    if not header:
        # 兜底
        header = f"# 附件\n\n本地文件：`{padded_file.name}`"

    new_md = header + "\n\n"
    if body.strip():
        new_md += body.strip()
    else:
        new_md += "（后处理仍未能成功解析正文内容。）"

    try:
        md_path.write_text(new_md, encoding="utf-8")
        log(f"✅ 已更新附件 markdown: {md_path}")
    except Exception as e:
        log(f"❌ 写入 md 失败: {md_path} | 原因: {e}")


def process_padding_xls(padded_xls: Path, soffice_cmd: str):
    """
    对 PADDING_*.xls:
      1) 用 LibreOffice 转成 xlsx
      2) 用 openpyxl 抽文本
      3) 更新对应 md
    """
    log(f"🔁 [XLS] 开始处理: {padded_xls}")

    out_dir = padded_xls.parent
    cmd = [
        soffice_cmd,
        "--headless",
        "--convert-to", "xlsx",
        "--outdir", str(out_dir),
        str(padded_xls),
    ]

    try:
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log(f"❌ LibreOffice 转 xlsx 失败: {padded_xls} | 原因: {e}")
        return

    xlsx_path = out_dir / (padded_xls.stem + ".xlsx")  # 注意: stem 包含 PADDING_
    if not xlsx_path.exists():
        log(f"⚠️ 转换后未找到 xlsx: {xlsx_path}")
        return

    try:
        body = extract_xlsx_text(str(xlsx_path))
    except Exception as e:
        log(f"⚠️ 解析 xlsx 失败: {xlsx_path} | 原因: {e}")
        body = ""

    update_md_for_attachment(padded_xls, body)


def process_padding_docx(padded_docx: Path, soffice_cmd: str):
    """
    对 PADDING_*.docx:
      1) 用 LibreOffice 转成 pdf
      2) 用 pdfplumber 抽文本
      3) 更新对应 md
    """
    log(f"🔁 [DOCX] 开始处理: {padded_docx}")

    out_dir = padded_docx.parent
    cmd = [
        soffice_cmd,
        "--headless",
        "--convert-to", "pdf",
        "--outdir", str(out_dir),
        str(padded_docx),
    ]

    try:
        subprocess.check_call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log(f"❌ LibreOffice 转 pdf 失败: {padded_docx} | 原因: {e}")
        return

    pdf_path = out_dir / (padded_docx.stem + ".pdf")
    if not pdf_path.exists():
        log(f"⚠️ 转换后未找到 pdf: {pdf_path}")
        return

    try:
        body = extract_pdf_text(str(pdf_path))
    except Exception as e:
        log(f"⚠️ 解析 pdf 失败: {pdf_path} | 原因: {e}")
        body = ""

    update_md_for_attachment(padded_docx, body)


def main():
    attach_root = Path(ATTACH_DIR)
    if not attach_root.exists():
        log(f"❌ 附件目录不存在: {attach_root}")
        return

    soffice_cmd = SOFFICE_PATH
    if not soffice_cmd or not Path(soffice_cmd).exists():
        soffice_cmd = shutil.which("soffice")

    if not soffice_cmd:
        log("❌ 找不到 soffice 可执行文件，请检查 SOFFICE_PATH 或 PATH")
        return

    log(f"✅ 使用 soffice: {soffice_cmd}")
    log(f"📁 开始扫描 PADDING_ 附件: {attach_root}")

    count_xls = count_docx = 0

    for padded in attach_root.rglob("PADDING_*"):
        if not padded.is_file():
            continue

        ext = padded.suffix.lower()
        if ext == ".xls":
            process_padding_xls(padded, soffice_cmd)
            count_xls += 1
        elif ext == ".docx":
            process_padding_docx(padded, soffice_cmd)
            count_docx += 1
        else:
            # 未来如果你还想标记别的类型，可以在这里扩展
            log(f"ℹ️ 目前不处理的 PADDING_ 类型: {padded}")

    log(f"\n🎉 后处理完成！")
    log(f"📊 处理 PADDING_.xls 数量：{count_xls}")
    log(f"📊 处理 PADDING_.docx 数量：{count_docx}")


if __name__ == "__main__":
    import shutil  # 用于 which
    main()