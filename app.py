import streamlit as st
import time
from openai import OpenAI
from agent_backend import SchoolAgent 
from general_agent import GeneralAgent 

# ================= 配置 =================
API_KEY = "sk-rPlT4r7wBVAXEphTawvcmHwfuztJhMNSE05LsL80ehivt7la" # 你的 Key
BASE_URL = "https://api.gptgod.online/v1"

st.set_page_config(page_title="杭电科研智能体 (Global Memory)", page_icon="🎓", layout="wide")

# CSS (保持不变)
st.markdown("""
<style>
    .stChatMessage { font-family: 'Helvetica Neue', sans-serif; }
    .status-badge { padding: 5px 10px; border-radius: 15px; font-size: 0.8em; font-weight: bold; display: inline-block; margin-bottom: 10px;}
    .badge-hdu { background-color: #e6f3ff; color: #0066cc; border: 1px solid #0066cc; }
    .badge-ai { background-color: #f0f9eb; color: #28a745; border: 1px solid #28a745; }
</style>
""", unsafe_allow_html=True)

# ================= 初始化 =================
if "school_agent" not in st.session_state:
    st.session_state.school_agent = SchoolAgent()
if "general_agent" not in st.session_state:
    st.session_state.general_agent = GeneralAgent(API_KEY, BASE_URL)
if "messages" not in st.session_state:
    st.session_state.messages = [{"role": "assistant", "content": "你好！我是全能科研助手。"}]

# ================= 路由判断 =================
def route_intent(query):
    # 简单的路由逻辑
    client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
    prompt = f"判断用户意图：1.【HDU】校内通知/政策/教务。2.【GEN】代码/闲聊/通用知识。问题：'{query}'。只回HDU或GEN。"
    try:
        resp = client.chat.completions.create(model="gpt-5-mini", messages=[{"role":"user", "content":prompt}], temperature=0)
        return resp.choices[0].message.content.strip()
    except: return "GEN"

# ================= 侧边栏 =================
with st.sidebar:
    st.title("🧠 大脑监控台")
    st.markdown("---")
    intent_box = st.empty()
    log_box = st.empty()
    if st.button("🗑️ 清空记忆"):
        st.session_state.messages = []
        st.rerun()

# ================= 主界面 =================
for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt := st.chat_input("请输入问题..."):
    # 1. 记录用户输入
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        message_placeholder = st.empty()
        full_response = ""
        
        # 准备全局历史（排除刚才最新的一条 prompt，因为 agent 会自己拼）
        # 或者 agent 内部处理。这里我们传所有历史（除了最新的 prompt，防止重复）
        global_history = st.session_state.messages[:-1]

        # 2. 路由
        with st.spinner("正在分析意图..."):
            intent = route_intent(prompt)
        
        if intent == "HDU":
            intent_box.markdown(f"<div class='status-badge badge-hdu'>🏫 路由目标：校内知识库</div>", unsafe_allow_html=True)
            st.session_state.school_agent.logs = []
            
            # --- 关键修改：传入全局历史进行重写 ---
            rewritten_q = st.session_state.school_agent.rewrite_query(prompt, global_history)
            log_box.text("\n".join(st.session_state.school_agent.logs))
            
            with st.spinner("正在检索校内通知..."):
                docs = st.session_state.school_agent.run_search_loop(rewritten_q)
                log_box.text("\n".join(st.session_state.school_agent.logs))
            
            if not docs:
                full_response = "校内知识库中未找到相关信息。"
                message_placeholder.markdown(full_response)
            else:
                # 构造 RAG Prompt
                context_str = ""
                for i, doc in enumerate(docs):
                    context_str += f"【资料{i+1}】{doc['title']}\n{doc['content']}\n\n"
                
                # --- 关键修改：传入全局历史给最终回答 ---
                msgs = [{"role":"system", "content":f"你是杭电科研助手。时间：{time.strftime('%Y-%m-%d')}。请综合资料回答。"}]
                msgs.extend(global_history[-4:]) # 放入历史
                msgs.append({"role":"user", "content":f"资料：\n{context_str}\n\n问题：{prompt}"})
                
                stream = st.session_state.school_agent.client.chat.completions.create(
                    model="gpt-5-mini", messages=msgs, stream=True
                )
                full_response = st.write_stream(stream)

        else:
            intent_box.markdown(f"<div class='status-badge badge-ai'>🤖 路由目标：通用科研 AI</div>", unsafe_allow_html=True)
            log_box.text("模式：通用对话\n记忆：已同步")
            
            # --- 关键修改：传入全局历史给通用 AI ---
            stream = st.session_state.general_agent.chat_stream(prompt, global_history)
            full_response = st.write_stream(stream)

    # 3. 记录助手回答
    st.session_state.messages.append({"role": "assistant", "content": full_response})
