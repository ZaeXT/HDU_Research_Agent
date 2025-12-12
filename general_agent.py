from openai import OpenAI

class GeneralAgent:
    def __init__(self, api_key, base_url):
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        # self.history = []  <-- 删掉这一行，不再需要私有记忆

    def chat_stream(self, user_query, global_history): # <-- 新增参数
        system_prompt = """
        你是一个专业的 AI 科研辅助助手。
        你的强项是：代码生成与调试、论文润色、通用知识解答。
        请用专业、学术的口吻回答。
        """
        
        # 1. 构建消息链：System + Global History + Current Query
        messages = [{"role": "system", "content": system_prompt}]
        
        # 转换 Streamlit 历史格式 -> OpenAI 格式
        # st.session_state.messages 里的 content 可能是 markdown，直接用即可
        # 只取最近 4 轮对话，防止上下文太长
        recent_history = global_history[-8:] 
        messages.extend(recent_history)
        
        messages.append({"role": "user", "content": user_query})
        
        try:
            stream = self.client.chat.completions.create(
                model="gpt-5-mini",
                messages=messages,
                stream=True
            )
            
            for chunk in stream:
                if chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
            
        except Exception as e:
            yield f"Error: {e}"
