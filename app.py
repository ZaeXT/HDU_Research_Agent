import base64
import streamlit as st
import time
import json
from openai import OpenAI
from agent_backend import SchoolAgent 
from general_agent import GeneralAgent 
from research_backend import MultiSourceResearchAgent
from paper_review_backend import PaperReviewAgent
from config import *

# ================= 页面配置 =================
st.set_page_config(page_title="杭电科研智能体 (Global Memory)", page_icon="🎓", layout="wide")

st.markdown("""
<style>
    .stChatMessage { font-family: 'Helvetica Neue', sans-serif; }
    .status-badge { padding: 5px 10px; border-radius: 15px; font-size: 0.8em; font-weight: bold; display: inline-block; margin-bottom: 10px;}
    .badge-hdu { background-color: #e6f3ff; color: #0066cc; border: 1px solid #0066cc; }
    .badge-ai { background-color: #f0f9eb; color: #28a745; border: 1px solid #28a745; }
    .badge-research { background-color: #fff3cd; color: #856404; border: 1px solid #ffeeba; }
</style>
""", unsafe_allow_html=True)

# ================= 初始化 =================
if "school_agent" not in st.session_state:
    st.session_state.school_agent = SchoolAgent()
if "general_agent" not in st.session_state:
    st.session_state.general_agent = GeneralAgent(API_KEY, BASE_URL)
if "messages" not in st.session_state:
    st.session_state.messages = [{"role": "assistant", "content": "你好！我是全能科研助手。"}]

# 初始化科研代理 (放入 session_state 避免重复初始化)
if "research_agent" not in st.session_state:
    st.session_state.research_agent = MultiSourceResearchAgent(
        openai_client=st.session_state.general_agent.client,
        tavily_key=TAVILY_API_KEY
    )

if "paper_agent" not in st.session_state:
    st.session_state.paper_agent = PaperReviewAgent(
        openai_client=st.session_state.general_agent.client
    )
# ================= 辅助函数 =================
def smart_router(user_query, history_messages):
    # ... (你的 smart_router 代码保持不变) ...
    # 为了节省篇幅，这里略去，直接复用你上面的代码即可
    total_chars = sum([len(str(m)) for m in history_messages]) + len(user_query)
    if total_chars > LONG_CONTEXT_THRESHOLD:
        return MODEL_MAP["LONG_CONTEXT"], "🔥 长文本模式 (Gemini)"

    client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
    router_prompt = """
    你是一个流量分发网关。请分析用户的输入，将其归类为以下 4 种意图之一。
    类别：CODE_GEN, CODE_DEBUG, CS_KNOWLEDGE, GENERAL
    用户输入："{query}"
    只输出类别代码。
    """
    try:
        resp = client.chat.completions.create(
            model=MODEL_MAP["ROUTER"],
            messages=[{"role": "user", "content": router_prompt.format(query=user_query)}],
            temperature=0, max_tokens=10
        )
        intent = resp.choices[0].message.content.strip()
    except: intent = "GENERAL"

    selected_model = MODEL_MAP.get(intent, MODEL_MAP["GENERAL"])
    label_map = {
        "CODE_GEN": "💻 代码生成 (Claude/GPT)", "CODE_DEBUG": "🐞 代码调试 (GPT)",
        "CS_KNOWLEDGE": "🖥️ 计科专家 (Claude)", "GENERAL": "🧠 通用助手 (Mini)"
    }
    return selected_model, label_map.get(intent, "通用助手")

def route_intent(query):
    # ... (你的 route_intent 代码保持不变) ...
    client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
    prompt = f"判断用户意图：1.【HDU】校内通知/政策/教务。2.【GEN】代码/闲聊/通用知识。问题：'{query}'。只回HDU或GEN。"
    try:
        resp = client.chat.completions.create(model=MODEL_MAP["ROUTER"], messages=[{"role":"user", "content":prompt}], temperature=0)
        return resp.choices[0].message.content.strip()
    except: return "GEN"

# ================= 侧边栏与模式选择 =================
with st.sidebar:
    st.title("🗂️ 工作台")
    
    # --- [新增] 模式切换 ---
    st.markdown("### 🛠️ 功能模式")
    app_mode = st.radio(
        "选择工作流",
        ["💬 智能问答 (自动路由)", "🌍 深度科研 (文献综述)", "📄 论文诊断"],
        index=0,
        captions=["校内+通用AI (快)", "联网搜索+深度报告 (慢)", "论文格式与逻辑诊断"]
    )
    
    st.markdown("---")
    intent_box = st.empty()
    log_box = st.empty()
    
    if st.button("🗑️ 清空记忆"):
        st.session_state.messages = []
        st.rerun()
        

# ================= 逻辑分支 =================

# ----------------- 分支 A: 深度科研模式 -----------------
if app_mode == "🌍 深度科研 (文献综述)":
    st.header("🌍 DeepResearch Agent")
    st.caption("流程：意图理解 -> 关键词拆解 -> 多轮并行搜索 -> 结果反思 -> 自动补搜")
    
    research_query = st.chat_input("请输入研究课题 (例如: RAG在垂直领域的幻觉抑制策略)")
    
    if research_query:
        with st.chat_message("user"):
            st.markdown(research_query)
        
        with st.chat_message("assistant"):
            # 使用 container 和 status 结合
            status_container = st.status("🧠 Agent 启动中...", expanded=True)
            
            def update_status(msg):
                status_container.write(msg)
                # 稍微 sleep 一下让用户能看清字（可选）
                time.sleep(0.1)

            # 1. 启动多轮自主搜索
            try:
                raw_docs = st.session_state.research_agent.agentic_search_loop(
                    research_query, 
                    max_turns=3, # 最多搜3轮
                    status_callback=update_status
                )
                
                status_container.update(label=f"✅ 检索完成，共收集 {len(raw_docs)} 篇原始文献", state="running")
                
                if not raw_docs:
                    status_container.update(label="❌ 未找到有效信息，请尝试更具体的关键词", state="error")
                    st.stop()

                # 2. AI 优选 (Rerank)
                status_container.write("---")
                status_container.write("⚖️ 正在进行相关性打分与去噪...")
                best_docs = st.session_state.research_agent.rerank_and_select_best(research_query, raw_docs, top_k=8)
                
                # 3. 展示结果列表 (放在 status 里面或者外面都可以)
                status_container.write(f"🏆 **最终入选 Top-{len(best_docs)}：**")
                for doc in best_docs:
                    status_container.markdown(f"- [{doc['source']}] [{doc['title']}]({doc['url']})")
                
                status_container.update(label="🎉 准备就绪，正在撰写综述...", state="complete")

                # 4. 生成报告
                st.markdown("### 📝 深度综述报告")
                stream = st.session_state.research_agent.generate_comprehensive_report(research_query, best_docs)
                st.write_stream(stream)
                
            except Exception as e:
                status_container.update(label="❌ 发生运行时错误", state="error")
                st.error(f"详细错误: {str(e)}")

# ----------------- 分支 B: 智能问答模式 (原逻辑) -----------------
elif app_mode == "💬 智能问答 (自动路由)":
    # 显示历史消息
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    if prompt := st.chat_input("请输入问题..."):
        # 记录用户输入
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            message_placeholder = st.empty()
            full_response = ""
            global_history = st.session_state.messages[:-1]

            # 路由判断
            with st.spinner("正在分析意图..."):
                intent = route_intent(prompt)
            
            # --- 子分支 B1: 校内知识库 ---
            if intent == "HDU":
                intent_box.markdown(f"<div class='status-badge badge-hdu'>🏫 路由目标：校内知识库</div>", unsafe_allow_html=True)
                st.session_state.school_agent.logs = []
                
                rewritten_q = st.session_state.school_agent.rewrite_query(prompt, global_history)
                log_box.text("\n".join(st.session_state.school_agent.logs))
                
                with st.spinner("正在检索校内通知..."):
                    docs = st.session_state.school_agent.run_search_loop(rewritten_q)
                    log_box.text("\n".join(st.session_state.school_agent.logs))
                
                if not docs:
                    full_response = "校内知识库中未找到相关信息。"
                    message_placeholder.markdown(full_response)
                else:
                    context_str = ""
                    for i, doc in enumerate(docs):
                        status = "⚠️已过期" if doc.get('is_expired') else "✅生效中"
                        domain = doc.get('domain', '未知领域')
                        doc_type = doc.get('doc_type', '文档')
                        url = doc.get('url', '无链接')
                        
                        context_str += (
                            f"【资料 {i+1}】\n"
                            f"标题：{doc['title']}\n"
                            f"标签：[{domain} | {doc_type} | {status}]\n"
                            f"来源链接：{url}\n"
                            f"正文内容：\n{doc['content']}\n"
                            f"-----------------------------------\n"
                        )
                    
                    system_prompt = f"""
                    你是杭电科研智能助手。当前日期：{time.strftime('%Y-%m-%d')}。
                    任务：基于资料回答。必须引用来源链接。如果资料已过期需提醒。
                    """
                    msgs = [{"role": "system", "content": system_prompt}]
                    msgs.extend(global_history[-4:])
                    msgs.append({"role": "user", "content": f"已知资料：\n{context_str}\n\n用户问题：{prompt}"})
                    
                    stream = st.session_state.school_agent.client.chat.completions.create(
                        model="gpt-5-mini", messages=msgs, stream=True
                    )
                    full_response = st.write_stream(stream)

            # --- 子分支 B2: 通用 AI (多模型路由) ---
            else:
                with st.spinner("🤖 正在调度最强大脑..."):
                    target_model, route_label = smart_router(prompt, global_history)
                
                intent_box.markdown(f"<div class='status-badge badge-ai'>{route_label}</div>", unsafe_allow_html=True)
                log_box.text(f"模式：通用对话\n模型：{target_model}\n上下文：{len(str(global_history))} chars")
                
                stream = st.session_state.general_agent.chat_stream(
                    prompt, 
                    global_history, 
                    model_id=target_model
                )
                full_response = st.write_stream(stream)

        # 记录助手回答
        st.session_state.messages.append({"role": "assistant", "content": full_response})
# ----------------- 分支 C: 论文诊断模式 -----------------
elif app_mode == "📄 论文诊断":
    st.header("📄 AI 论文审稿与排版顾问")
    st.caption("上传 Draft，AI 将模拟审稿人视角，提供排版、逻辑、语言的全面诊断报告。")

    col1, col2 = st.columns([1, 2])
    
    with col1:
        uploaded_file = st.file_uploader("上传论文 (PDF/Word)", type=['pdf', 'docx'])
        target_style = st.selectbox("目标排版风格", ["IEEE Standard", "APA 7th", "ACM", "Nature/Science", "General Academic"])
        
        mode_switch = st.radio("分析模式", ["👁️ 视觉渲染 (Gemini)", "📝 纯文本解析 (GPT-4o)"], 
                               captions=["无乱码，看排版 (推荐)", "速度快，看内容"])
        
        analyze_btn = st.button("开始全面诊断", type="primary", use_container_width=True)
    
    with col2:
        if uploaded_file and analyze_btn:
            # === 模式 A: 视觉渲染 (Vision) ===
            if "视觉" in mode_switch:
                with st.status("🖼️ 正在渲染 PDF 页面...", expanded=True) as status:
                    # 1. PDF 转图片
                    images, err = st.session_state.paper_agent.pdf_to_base64_images(uploaded_file)
                    
                    if err:
                        status.update(label="❌ 渲染失败", state="error")
                        st.error(err)
                        st.stop()
                    
                    st.info(f"成功渲染 {len(images)} 页。正在上传至 Gemini 视觉大脑...")
                    
                    # 展示第一页缩略图给用户看
                    if images:
                        preview_img = base64.b64decode(images[0])
                        st.image(preview_img, caption="论文第一页预览 (Vision Input)", width=300)


                    # 2. 调用 Vision API
                    # 临时切换模型为 Gemini (或你在 config 里定义的 Vision 模型)
                    # 注意：GPTGod 等中转商通常会自动处理 OpenAI 格式的 image_url 到 Gemini 的映射
                    stream = st.session_state.paper_agent.review_paper_vision(images, target_style)
                    
                    status.update(label="✅ 分析完成，正在生成报告...", state="complete")
                    
                    st.markdown("### 👁️ 视觉审稿报告")
                    st.write_stream(stream)
            
            # === 模式 B: 纯文本 (Text) ===
            else:
                with st.status("🔍 正在解析并阅读论文...", expanded=True) as status:
                    # 1. 解析文件
                    text, err = st.session_state.paper_agent.parse_file(uploaded_file)
                    if err:
                        status.update(label="❌ 文件解析失败", state="error")
                        st.error(err)
                        st.stop()
                    
                    word_count = len(text.split())
                    st.info(f"成功读取 {word_count} 词。正在进行深度分析...")
                    
                    # 2. 调用 AI
                    stream = st.session_state.paper_agent.review_paper(text, target_style)
                    
                    status.update(label="✅ 诊断完成，正在生成报告...", state="complete")
                    
                    # 3. 输出报告
                    st.markdown("### 📋 审稿诊断报告")
                    st.write_stream(stream)

    st.divider()
    
    # === 附加小功能：局部润色 ===
    st.subheader("✍️ 局部段落润色工具")
    col_input, col_output = st.columns(2)
    with col_input:
        raw_text = st.text_area("粘贴需要润色的段落/摘要...", height=200)
        polish_mode = st.radio("润色目标", ["更学术(Academic)", "更地道(Native)", "降重(Paraphrase)"], horizontal=True)
        do_polish = st.button("⚡ 立即润色")
        
    with col_output:
        if raw_text and do_polish:
            with st.spinner("Writing..."):
                stream = st.session_state.paper_agent.polish_paragraph(raw_text, polish_mode)
                st.write_stream(stream)