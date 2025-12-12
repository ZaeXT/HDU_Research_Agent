import crawl4ai
import pkgutil
import inspect

print("📦 crawl4ai 模块位置：", crawl4ai.__file__)
print("\n📁 crawl4ai 包内部模块列表：")
for module in pkgutil.iter_modules(crawl4ai.__path__):
    print(" -", module.name)

print("\n🔍 检查 crawl4ai 内所有类：")

for module in pkgutil.iter_modules(crawl4ai.__path__):
    mod_name = module.name
    try:
        mod = __import__(f"crawl4ai.{mod_name}", fromlist=["*"])
    except:
        continue

    print(f"\n📌 模块：crawl4ai.{mod_name}")
    for name, obj in inspect.getmembers(mod, inspect.isclass):
        if "crawl" in name.lower() or "crawler" in name.lower():
            print("  👉 发现类：", name)

print("\n🎯 推荐下一步：告诉我你看到的输出内容，我将为你生成完全兼容你版本的脚本。")