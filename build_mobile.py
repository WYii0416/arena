#!/usr/bin/env python
"""把整套页面打成一个单文件 mobile.html，方便直接发到手机打开。

用法：
    python build_mobile.py

产物：页面/mobile.html（约 5 MB，零依赖，不需要服务器）
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(ROOT, "页面")
DATA = os.path.join(PAGE, "data")
OUT = os.path.join(PAGE, "mobile.html")


def read_js(path):
    """从 window.__X__={...}; 里取出 JSON 文本，顺手把 </script> 转义掉。"""
    with open(path, encoding="utf-8") as f:
        s = f.read()
    body = s[s.index("=") + 1:].strip()
    if body.endswith(";"):
        body = body[:-1]
    try:
        json.loads(body)
    except ValueError as e:
        raise SystemExit(f"{os.path.basename(path)} 不是合法 JSON：{e}")
    return body.replace("</", "<\\/")


def main():
    search = read_js(os.path.join(DATA, "search_index.js"))
    augs = read_js(os.path.join(DATA, "augments.js"))
    try:
        itemmeta = read_js(os.path.join(DATA, "item_meta.js"))
    except (OSError, ValueError):
        itemmeta = "{}"

    detail_dir = os.path.join(DATA, "detail")
    names = [n for n in os.listdir(detail_dir) if n.endswith(".js")]
    names.sort(key=lambda n: int(n[:-3]))
    chunks = []
    for n in names:
        hid = n[:-3]
        chunks.append(f'"{hid}":{read_js(os.path.join(detail_dir, n))}')
    details = "{" + ",".join(chunks) + "}"

    tpl_path = os.path.join(ROOT, "mobile_template.html")
    if not os.path.exists(tpl_path):
        raise SystemExit(f"缺少模板：{tpl_path}")
    with open(tpl_path, encoding="utf-8") as f:
        out = f.read()
    out = (out.replace("@@SEARCH@@", search)
              .replace("@@AUGS@@", augs)
              .replace("@@DETAILS@@", details)
              .replace("@@ITEMMETA@@", itemmeta))

    with open(OUT, "w", encoding="utf-8") as f:
        f.write(out)

    size = os.path.getsize(OUT) / 1024 / 1024
    print(f"已生成 {OUT}")
    print(f"  {size:.1f} MB，内联 {len(names)} 个英雄详情")
    return 0


if __name__ == "__main__":
    sys.exit(main())
