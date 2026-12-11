"""
OP.GG 斗魂竞技场数据采集器。

数据源：https://op.gg/lol/modes/arena/<slug>/build
    OP.GG 的 Arena 数据是服务端渲染进 HTML 的（没有可用的 JSON 接口，
    也没有 __NEXT_DATA__，RSC 载荷里只有页面骨架），所以只能解析 DOM 表格。
    每个英雄页一次请求约 700 KB，173 位英雄 4 并发约 20 秒。

相对国服 / ggez 的增量：
    - 装备带「胜率 + 场次 + 平均名次 + 第一名率」，国服装备榜已停更、
      ggez 的装备只有登场率；
    - 每个英雄都有「技能加点顺序」，其它两个源都没有；
    - 装备 id 与国服官方静态表通用（棱彩 42/42、鞋 7/7、核心 76/79 命中），
      因此中文名和图标可以直接复用官方资源。

口径说明：这里的 "Win rate" 是「进入前二名（6 队 3v3 里的 top 3）」的比例，
    不是传统胜率。实测 173 位英雄均值 49.88%，与 ggez 的 top3Rate 完全一致，
    两者可以交叉验证。

产出：data/raw/opgg.json
"""
import json
import re
import ssl
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RAW = DATA / "raw"

BASE = "https://op.gg/lol/modes/arena/{slug}/build"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://op.gg/",
    "Accept-Language": "en-US,en;q=0.9",
}

# 官方 alias 与 OP.GG 的 URL slug 不一致的英雄
SLUG_FIX = {
    "Nunu & Willump": "nunu", "Wukong": "monkeyking",
    "Renata Glasc": "renata", "K'Sante": "ksante", "Kai'Sa": "kaisa",
    "Bel'Veth": "belveth", "Cho'Gath": "chogath", "Kog'Maw": "kogmaw",
    "Rek'Sai": "reksai", "Vel'Koz": "velkoz", "Kha'Zix": "khazix",
    "Dr. Mundo": "drmundo", "Twisted Fate": "twistedfate",
    "Master Yi": "masteryi", "Miss Fortune": "missfortune",
    "Aurelion Sol": "aurelionsol", "Jarvan IV": "jarvaniv",
    "Lee Sin": "leesin", "Xin Zhao": "xinzhao", "Tahm Kench": "tahmkench",
}

# 核心套装里的占位符，渲染成「任意棱彩装备」
PLACEHOLDER_ITEM = "220007"

_SSL_CTX = None
TAG = re.compile(r"<[^>]+>")
ENTITIES = (("&#x27;", "'"), ("&#39;", "'"), ("&quot;", '"'),
            ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"))


def _ssl_ctx():
    """沿用 collect.py 的策略：部分网络会替换证书链，校验失败时退回不校验。"""
    global _SSL_CTX
    if _SSL_CTX is None:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        _SSL_CTX = ctx
    return _SSL_CTX


def slugify(alias):
    if alias in SLUG_FIX:
        return SLUG_FIX[alias]
    return re.sub(r"[^a-z0-9]", "", alias.lower())


def get(url, retries=2, timeout=45):
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"请求失败 {url}: {last}")


def unescape(s):
    for a, b in ENTITIES:
        s = s.replace(a, b)
    return s


def clean(s):
    s = TAG.sub(" ", s)
    return re.sub(r"\s+", " ", unescape(s)).strip()


def num(s):
    m = re.search(r"-?\d+(?:\.\d+)?", str(s or "").replace(",", ""))
    return float(m.group()) if m else None


def pct(s):
    return num(str(s or "").replace("%", ""))


def _games(cell):
    m = re.search(r"([\d,]+)\s*games", cell)
    return int(m.group(1).replace(",", "")) if m else 0


def parse_tables(html):
    """按 <caption> 切表，返回 {caption: [{cells, names, raw}]}。"""
    out = {}
    for m in re.finditer(r"<caption>(.*?)</caption>(.*?)</table>", html, re.S):
        cap = clean(m.group(1))
        rows = []
        for tr in re.finditer(r"<tr[^>]*>(.*?)</tr>", m.group(2), re.S):
            raw = tr.group(1)
            cells = [clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", raw, re.S)]
            if not cells:
                continue
            rows.append({
                "cells": cells,
                "names": re.findall(r'alt="([^"]*)"', raw),
                "raw": raw,
            })
        out[cap] = rows
    return out


def _item_ids(raw):
    """装备图标地址形如 .../item/447103.png，id 与国服静态表通用。"""
    return re.findall(r"item/(\d+)\.png", raw)


def _item_row(row):
    c = row["cells"]
    if len(c) < 2 or c[0] == "No data available.":
        return None
    name = c[0] or "|".join(unescape(n) for n in row["names"])
    return {
        "name": name,
        "ids": _item_ids(row["raw"]),
        "avgPlace": num(c[1]) if len(c) > 1 else None,
        "firstRate": pct(c[2]) if len(c) > 2 else None,
        "pickRate": pct(c[3].split()[0]) if len(c) > 3 else None,
        "games": _games(c[3]) if len(c) > 3 else 0,
        "winRate": pct(c[4]) if len(c) > 4 else None,
    }


def parse_hero(html):
    """把一个英雄页解析成结构化记录。缺表时对应字段为空。"""
    tabs = parse_tables(html)
    rec = {
        "champ": {}, "synergies": [], "augments": [],
        "items": {"starter": [], "boots": [], "prism": [], "core": []},
        "skill": None,
        "patch": None,
    }

    m = re.search(r"Patch\s+(\d+\.\d+)", clean(html))
    if m:
        rec["patch"] = m.group(1)

    for cap, rows in tabs.items():
        if cap == "Synergies":
            for r in rows:
                c = r["cells"]
                if len(c) >= 5:
                    rec["synergies"].append({
                        "name": c[0],
                        "avgPlace": num(c[1]),
                        "firstRate": pct(c[2]),
                        "pickRate": pct(c[3].split()[0]),
                        "games": _games(c[3]),
                        "winRate": pct(c[4]),
                        "ids": _item_ids(r["raw"]),   # 英雄头像不在此列，留空
                    })
        elif cap == "Augments":
            for r in rows:
                c = r["cells"]
                if len(c) >= 2:
                    rec["augments"].append({
                        "name": c[0],
                        "pickRate": pct(c[1].split()[0]),
                        "games": _games(c[1]),
                    })
        elif cap == "SkillOrder Table":
            if rows:
                c = rows[0]["cells"]
                if len(c) >= 3:
                    rec["skill"] = {
                        "order": c[0].split(),
                        "pickRate": pct(c[1].split()[0]),
                        "games": _games(c[1]),
                        "winRate": pct(c[2]),
                    }
        elif cap in ("Boots", "Prism items", "Core builds", "Starter items"):
            key = {"Boots": "boots", "Prism items": "prism",
                   "Core builds": "core", "Starter items": "starter"}[cap]
            for r in rows:
                it = _item_row(r)
                if it:
                    rec["items"][key].append(it)

    # 头部五项：Avg. place / 1st place / Ban rate / Win rate / Pick rate
    plain = clean(re.sub(r"<script.*?</script>", "", html, flags=re.S))
    for key, label in (("avgPlace", "Avg. place"), ("firstRate", "1st place"),
                       ("banRate", "Ban rate"), ("winRate", "Win rate"),
                       ("pickRate", "Pick rate")):
        mm = re.search(re.escape(label) + r"\s*([\d.]+%?)", plain)
        if mm:
            rec["champ"][key] = pct(mm.group(1)) if "%" in mm.group(1) else num(mm.group(1))
    mm = re.search(r"Arena Build & Augments\s*(\d+)\s*Tier", plain)
    if mm:
        rec["champ"]["tier"] = int(mm.group(1))
    return rec


def collect(heroes, workers=4, verbose=True, region="global"):
    """并发抓取全部英雄，返回 {heroId: record}。单个英雄失败只跳过。

    区域口径（2026-12 实测，安妮/伊泽瑞尔等 10 位英雄对比）：
      - 不带 region 参数 == region=global，即**全球服**，也是默认
      - region=kr 才是韩服，但斗魂样本只有全球的 9%~27%（核心套装尤其薄），
        安妮全球 87 场、韩服仅 14 场，30 场门槛下韩服几乎全被过滤
      - 所以默认抓 global；要韩服就显式传 region="kr"
    """
    def one(h):
        slug = slugify(h["alias"])
        try:
            url = BASE.format(slug=slug)
            if region and region != "global":
                url += "?region=%s" % region
            rec = parse_hero(get(url))
            rec.update({"heroId": h["heroId"], "alias": h["alias"], "slug": slug})
            return rec
        except Exception as e:  # noqa: BLE001
            if verbose:
                print(f"    ! {h['alias']}({slug}) 失败：{e}")
            return {"heroId": h["heroId"], "alias": h["alias"], "slug": slug,
                    "error": str(e)}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        records = list(pool.map(one, heroes))
    return {r["heroId"]: r for r in records}


def main():
    index = json.loads((DATA / "hero_index.json").read_text(encoding="utf-8"))
    print("=" * 56)
    print(f"OP.GG 斗魂竞技场采集：{len(index)} 位英雄")
    print("=" * 56)
    started = time.time()
    heroes = collect(index)
    ok = sum(1 for r in heroes.values() if "error" not in r)
    elapsed = time.time() - started
    print(f"  完成 {ok}/{len(index)} 位，用时 {elapsed:.1f} 秒")

    patch = next((r["patch"] for r in heroes.values() if r.get("patch")), None)
    payload = {
        "source": "op.gg",
        "region": region,
        "patch": patch,
        "fetchedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "heroes": heroes,
    }
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / "opgg.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  已写入 {RAW / 'opgg.json'}")
    return payload


if __name__ == "__main__":
    main()
