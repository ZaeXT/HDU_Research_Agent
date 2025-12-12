import os
import base64
from io import BytesIO
from pypdf import PdfReader
from docx import Document
from openai import OpenAI
from config import *
import re
import fitz  # PyMuPDF

class PaperReviewAgent:
    def __init__(self, openai_client):
        self.client = openai_client

    # ================= 1. 增强版文件解析器 =================
    def parse_file(self, uploaded_file):
        """将上传的文件对象转换为纯文本 (增强抗干扰能力)"""
        text = ""
        try:
            filename = uploaded_file.name.lower()
            
            # --- PDF 处理 (从 pypdf 换成 fitz) ---
            if filename.endswith('.pdf'):
                # 读取二进制流
                file_bytes = uploaded_file.read()
                doc = fitz.open(stream=file_bytes, filetype="pdf")
                
                for page in doc:
                    # 使用 sort=True 尝试按阅读顺序提取 (处理双栏)
                    page_text = page.get_text("text", sort=True)
                    text += page_text + "\n"
                
                # 关键：清洗 PDF 的怪异符号和页眉页脚
                text = self.clean_text(text)
                    
            # --- Word 处理 (保持不变) ---
            elif filename.endswith('.docx'):
                doc = Document(uploaded_file)
                for para in doc.paragraphs:
                    text += para.text + "\n"
            
            else:
                return None, "仅支持 PDF 或 DOCX 格式。"
                
            return text, None
        except Exception as e:
            return None, f"文件解析失败: {str(e)}"

    # ================= 1.5 文本清洗工 (关键步骤) =================
    def clean_text(self, text):
        """清洗 OCR/解析 产生的常见噪音"""
        # 1. 去除 IEEE 下载水印 (常见于页脚)
        text = re.sub(r"Authorized licensed use limited to:.*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"IEEE.*20\d\d", "", text) # 去除版权年份声明
        
        # 2. 修复常见连字符断行 (e.g., "com-\nputing" -> "computing")
        text = re.sub(r"(\w+)-\n(\w+)", r"\1\2", text)
        
        # 3. 修复换行造成的断句 (把多余换行变成空格，保留段落双换行)
        # 这一步比较激进，防止 AI 看到断裂的句子。
        # 逻辑：如果一行结尾不是标点(.?!:;)，大概率是断行，将其替换为空格
        lines = text.split('\n')
        cleaned_lines = []
        for line in lines:
            line = line.strip()
            if not line:
                continue # 跳过空行
            # 如果是页码（纯数字），跳过
            if line.isdigit():
                continue
            
            cleaned_lines.append(line)
            
        return "\n".join(cleaned_lines)

    # ================= 2. 核心：审稿诊断 (优化 Prompt) =================
    def review_paper(self, paper_text, target_style="IEEE"):
        # 截断
        safe_text = paper_text[:60000] 
        
        # 🔴 关键修改：告诉 AI 忽略解析造成的乱码
        prompt = f"""
        你是一位顶级期刊的**资深审稿人**。用户上传了一篇论文草稿。
        目标格式要求：**{target_style}**。
        
        【重要提示：文档由 PDF 解析而来，可能包含少量乱码（如 & 代替 C, 乱码符号等）或页眉页脚残留。请忽略这些技术性解析错误，专注于**内容的逻辑、结构和语言质量**。】
        
        请输出一份**结构化的审稿报告** (Markdown格式)：

        1. **📊 总体评价 (Score: X/10)**
           - 请根据 IEEE 标准评分。如果发现明显的解析乱码，请在这一段简要说明"检测到PDF解析干扰"，不要因此扣分。
        
        2. **🧱 结构诊断**
           - 检查摘要、Introduction、Method、Experiment 结构是否完整。
           - 检查图表引用逻辑（如是否按顺序引用）。
        
        3. **💡 逻辑缺陷**
           - 创新点是否突出？实验对比是否充分？
        
        4. **✍️ 语言润色 (Top 5)**
           - 找出 5 个表达不地道或中式英语的句子，给出修改建议。
           - **忽略**单词拼写错误（可能是解析造成的），只关注**语法和表达习惯**。
        
        论文内容：
        {safe_text}
        """

        return self.client.chat.completions.create(
            model=MODEL_MAP["PAPER_REVIEWER"],
            messages=[{"role": "user", "content": prompt}],
            stream=True
        )

    # ================= 🚀 新增：PDF 转图片列表 =================
    def pdf_to_base64_images(self, uploaded_file, max_pages=10):
        """将 PDF 页面渲染为 Base64 图片列表"""
        images_b64 = []
        try:
            # 读取二进制流
            file_bytes = uploaded_file.getvalue()
            doc = fitz.open(stream=file_bytes, filetype="pdf")
            
            # 遍历页面 (限制页数防止 Payload 爆炸，一般会议论文不超过10页)
            for i, page in enumerate(doc):
                if i >= max_pages: break
                
                # 渲染为图片 (matrix=fitz.Matrix(2, 2) 相当于 144 DPI，清晰度足够且体积适中)
                pix = page.get_pixmap(matrix=fitz.Matrix(4, 4)) 
                img_bytes = pix.tobytes("png")
                
                # 转 Base64
                b64_str = base64.b64encode(img_bytes).decode('utf-8')
                images_b64.append(b64_str)
                
            return images_b64, None
        except Exception as e:
            return None, f"图片渲染失败: {str(e)}"

    # ================= 👁️ 新增：视觉审稿 (Vision Mode) =================
    def review_paper_vision(self, images_b64, target_style="IEEE"):
        """
        使用多模态模型进行视觉审稿
        """
        # 1. 构造 Vision 消息体
        content_payload = [
            {
                "type": "text", 
                "text": f"""
                你是一位资深审稿人。请像人类一样“阅读”这篇论文的图片。
                目标格式：**{target_style}**。
                
                请利用你的视觉能力，重点检查：
                1. **排版格式**：双栏是否对齐？标题字体大小是否层级分明？图表是否模糊？公式排版是否美观？
                2. **结构完整性**：摘要、引言、结论是否齐全？
                3. **内容逻辑**：通过阅读文字内容，判断逻辑Gap和创新点。
                
                请输出 Markdown 格式的审稿报告，包含：
                - 👁️ 视觉排版检查 (指出具体哪一页、哪张图有问题)
                - 🧱 内容逻辑评估
                - ✍️ 修改建议
                """
            }
        ]
        
        # 将每一页作为一张图片加入 payload
        for img_b64 in images_b64:
            content_payload.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/png;base64,{img_b64}",
                    "detail": "high" # 开启高清模式
                }
            })

        # 2. 调用模型 (Gemini 1.5 Pro 或 GPT-4o)
        # 注意：这里需要在 config 或调用时指定支持 Vision 的模型 ID
        return self.client.chat.completions.create(
            model=MODEL_MAP["PAPER_VISION_REVIEW"],
            messages=[{"role": "user", "content": content_payload}],
            stream=True
        )
        
        
    # ================= 3. 局部润色 (针对某一段) =================
    def polish_paragraph(self, text_chunk, mode="学术化"):
        prompt = f"""
        请对以下学术文本进行润色。
        模式：{mode} (更加学术、精简、纠错、扩写)
        
        原文：
        {text_chunk}
        
        请直接输出润色后的文本，不需要解释。
        """
        return self.client.chat.completions.create(
            model=MODEL_MAP["PAPER_REVIEWER"],
            messages=[{"role": "user", "content": prompt}],
            stream=True
        )