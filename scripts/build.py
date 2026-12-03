#!/usr/bin/env python3
"""data/items.json を index.template.html に埋め込み、dist/index.html を作る。"""
import json
import os
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

with open(os.path.join(ROOT, "data", "items.json"), encoding="utf-8") as f:
    items = json.load(f)
with open(os.path.join(ROOT, "index.template.html"), encoding="utf-8") as f:
    html = f.read()

# </script> が本文に入っても壊れないようにする
data = json.dumps(items, ensure_ascii=False).replace("</", "<\\/")
jst = timezone(timedelta(hours=9))
updated = datetime.now(jst).strftime("%Y年%-m月%-d日")

assert "__ITEMS_JSON__" in html and "__UPDATED__" in html
html = html.replace("__ITEMS_JSON__", data).replace("__UPDATED__", updated)

os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
with open(os.path.join(ROOT, "dist", "index.html"), "w", encoding="utf-8") as f:
    f.write(html)
print(f"dist/index.html を作成しました({len(items)}件, {updated})")
