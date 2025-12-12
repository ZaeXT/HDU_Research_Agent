import asyncio
from crawl4ai.browser_profiler import BrowserProfiler

async def main():
    profiler = BrowserProfiler()
    # 会弹出一个浏览器，让你登录
    profile_path = await profiler.create_profile(
        profile_name="hdu-portal"  # 可以换成你喜欢的名字
    )
    print("✅ Profile 已保存，路径是：", profile_path)

if __name__ == "__main__":
    asyncio.run(main())