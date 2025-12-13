from openai import OpenAI
from config import *

class GeneralAgent:
    def __init__(self,API_KEY=API_KEY,BASE_URL=BASE_URL): 
        self.client = OpenAI(api_key=API_KEY,base_url=BASE_URL)

    # 新增 model 参数
    def chat_stream(self, user_query, global_history, model_id): 
        
        # 根据模型不同，可以微调 System Prompt (可选)
        if "claude" in model_id:
            sys_msg = "你是 Claude，一位计算机科学与代码专家。请提供简洁、高效、最佳实践的代码方案。"
        elif "gemini" in model_id:
            sys_msg = "你是 Gemini，一位擅长处理超长上下文的专家。请综合所有历史信息回答。"
        else:
            sys_msg = "你是 GPT 助手，回答请准确、亲切。"

        messages = [{"role": "system", "content": sys_msg}]
        
        # 注意：如果是 Gemini，可以放入更多历史；如果是其他，可能需要截断
        if "gemini" in model_id:
            messages.extend(global_history) # Gemini 吃全量历史
        else:
            messages.extend(global_history[-10:]) # 其他模型吃最近 10 条
            
        messages.append({"role": "user", "content": user_query})
        
        try:
            stream = self.client.chat.completions.create(
                model=model_id, # <--- 关键：使用动态传入的模型 ID
                messages=messages,
                stream=True
            )
            for chunk in stream:
                if chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
        except Exception as e:
            yield f"❌ 模型调用失败 ({model_id}): {e}"
