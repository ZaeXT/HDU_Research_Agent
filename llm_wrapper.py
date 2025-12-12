# llm_wrapper.py
from openai import OpenAI
from config import *

class UnifiedChatClient:
    def __init__(self):
        # 1. 初始化 GPTGod 客户端 (主力)
        self.god_client = OpenAI(
            api_key=API_KEY, 
            base_url=BASE_URL
        )
        
        # 2. 初始化 OpenRouter 客户端 (特种/备用)
        self.router_client = OpenAI(
            api_key=OPENROUTER_API_KEY, 
            base_url=OPENROUTER_BASE_URL,
            # OpenRouter 建议加 Referer
            default_headers={
                "HTTP-Referer": "https://hdu-research-agent.com", 
                "X-Title": "HDU Research Agent"
            }
        )

    # 模拟 client.chat.completions.create 接口
    @property
    def chat(self):
        return self._ChatWrapper(self)

    @property
    def embeddings(self):
        # Embeddings 通常只需要用 GPTGod (text-embedding-3-small)
        return self.god_client.embeddings

    class _ChatWrapper:
        def __init__(self, parent):
            self.parent = parent
            self.completions = self._CompletionsWrapper(parent)

    class _CompletionsWrapper:
        def __init__(self, parent):
            self.parent = parent

        def create(self, model, messages, **kwargs):
            """
            智能路由核心逻辑：
            根据 model 名称自动选择客户端
            """
            # 1. 检查是否在 OpenRouter 指定列表中
            # 或者你可以添加逻辑：如果 GPTGod 报错，自动重试 OpenRouter
            if model in OPENROUTER_MODELS:
                client = self.parent.router_client
                # OpenRouter 有时需要完整的模型路径，如果 config 里已经是 full path 则不用改
                # print(f"🔀 Switching to OpenRouter for model: {model}")
            else:
                client = self.parent.god_client
            
            # 2. 发起请求
            return client.chat.completions.create(
                model=model, 
                messages=messages, 
                **kwargs
            )