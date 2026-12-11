"""
数据合并：把国服官方数据与外服数据按英雄 ID 对齐，生成前端可直接消费的视图。

国服字段（腾讯官方排行榜）：胜率、登场率、ban 率、梯队、排名
外服字段（ggez.gg / Riot API）：前三率、第一名率、平均名次、名次分布、伤害、治疗

产出（全部落在 页面/data/，页面用 <script src> 直接加载，无需后端）：
  页面/data/merged.json        全量（仅调试用，页面不加载）
  页面/data/search_index.js    英雄榜精简版（列表页用）
  页面/data/augments.js        符文榜（符文页用）
  页面/data/detail/<heroId>.js 单英雄详情（详情页用，按需加载）
"""
import datetime
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"                 # 输入：原始采集与索引
RAW = DATA / "raw"
OUT = ROOT.parent / "页面" / "data"  # 输出：页面直接加载的脚本
DETAIL = OUT / "detail"

ROLE_CN = {
    "fighter": "战士", "mage": "法师", "assassin": "刺客",
    "tank": "坦克", "marksman": "射手", "support": "辅助",
}

# 符文榜分类 → 稀有度兜底值（静态表查不到时用）
BOARD_RARITY = {"综合": None, "白银": 0, "黄金": 1, "棱彩": 2}
RARITY_CN = {0: "白银", 1: "黄金", 2: "棱彩", 4: "棱彩"}


def load(name):
    return json.loads((RAW / name).read_text(encoding="utf-8"))


def clean_desc(s):
    """清洗官方描述里的语义标签和未替换的模板占位符，保留标签内文字。"""
    if not s:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", s)
    # 官方文案里还有 <font color = '#f30c1a'> 这类带属性的标签，
    # 只匹配「无属性裸标签」会漏掉，这里一律按「尖括号到尖括号」剥除。
    s = re.sub(r"<[^>]*>", "", s)
    # 官方模板占位符：{{ Item_Keyword_OnHit }} 之类
    s = s.replace("{{ Item_Keyword_OnHit }}", "攻击特效")
    s = re.sub(r"\{\{\s*Cherry_[^}]*\}\}", "", s)  # 整段描述缺失的符文
    # %i:xxx% 形式的变量，后文通常已有对应名词，直接去掉
    s = s.replace("%i:Augment%", "强化符文")
    s = re.sub(r"%i:StatAnvil%", "", s)
    s = re.sub(r"%i:AugmentLevel%", "", s)
    s = re.sub(r"%i:[A-Za-z]+%", "", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _http_icon(url):
    """ggez 少数条目的 icon 字段不是 URL（实测是 "a" / "b"），兜底成空串，
    否则页面会按相对路径去加载一个叫 a.png 的图，静默 404。"""
    return url if str(url or "").startswith("http") else ""


def load_static():
    static = load("static.json")
    aug_meta = {int(a["id"]): a for a in static["augment"].get("list", [])}
    item_meta = {
        int(i["itemId"]): i
        for i in static["item"].get("items", [])
        if "斗魂竞技场" in (i.get("maps") or [])
    }
    return aug_meta, item_meta


# ---------------------------------------------------------------- OP.GG 装备
OPGG_PLACEHOLDER = "220007"
LOW_SAMPLE_GAMES = 30   # 低于这个场次的套装/装备在页面上打「样本少」灰标（不隐藏）   # 核心套装里的「任意棱彩装备」占位


def load_opgg():
    """OP.GG 采集结果；文件缺失时返回空字典，页面回退到 ggez 装备。"""
    path = RAW / "opgg.json"
    if not path.exists():
        print("  ! 未找到 opgg.json，装备与技能回退到 ggez")
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _catalog_put(catalog, item_meta, iid, fallback_name):
    """把一件装备的展示信息收进公共表，返回 (id 字符串, 中文名)。

    OP.GG 装备 id 与国服官方静态表通用，中文名 / 图标 / 描述都取自官方资源，
    外服英文名只作兜底。
    """
    key = str(iid)
    if key in catalog:
        return key, catalog[key]["name"]
    m = item_meta.get(int(key)) if key.isdigit() else None
    nm = (m or {}).get("name") or fallback_name or key
    catalog[key] = {
        "name": nm,
        "icon": (m or {}).get("iconPath") or "",
        "desc": clean_desc((m or {}).get("description", "")),
        "price": (m or {}).get("price", ""),
    }
    return key, nm


def build_opgg_items(rec, item_meta, catalog):
    """
    OP.GG 的装备分三组：棱彩 / 鞋 / 核心套装，都带胜率、场次、平均名次。
    前两组是单件，核心套装是 2-4 件的组合。占位符 220007 渲染成「任意棱彩装备」。
    """
    items, core = [], []
    for src_key, grp in (("prism", "prismatic"), ("boots", "boots"), ("starter", "starter")):
        for it in rec["items"].get(src_key) or []:
            if not it.get("ids"):
                continue
            key, nm = _catalog_put(catalog, item_meta, it["ids"][0], it.get("name"))
            items.append({
                "id": key, "name": nm, "grp": grp,
                "pickRate": it.get("pickRate"),
                "winRate": it.get("winRate"),
                "games": it.get("games"),
                "avgPlace": it.get("avgPlace"),
                "firstRate": it.get("firstRate"),
            })

    catalog.setdefault(OPGG_PLACEHOLDER, {
        "name": "任意棱彩装备", "icon": "", "desc": "", "price": "",
    })
    for b in rec["items"].get("core") or []:
        ids = b.get("ids") or []
        if not ids:
            continue
        names = (b.get("name") or "").split("|")
        pairs = []
        for idx, iid in enumerate(ids):
            fb = names[idx] if idx < len(names) else None
            pairs.append(_catalog_put(catalog, item_meta, iid, fb))
        core.append({
            "ids": [p[0] for p in pairs],
            "names": [p[1] for p in pairs],
            "pickRate": b.get("pickRate"),
            "winRate": b.get("winRate"),
            "games": b.get("games"),
            "avgPlace": b.get("avgPlace"),
            "firstRate": b.get("firstRate"),
        })
    return items, core


# ---------------------------------------------------------------- 英雄
def build_hero_view(aug_meta, item_meta, cn_duos, catalog, opgg):
    index = json.loads((DATA / "hero_index.json").read_text(encoding="utf-8"))
    cn = load("cn_arena.json")
    gl = load("global_arena.json")

    cn_by_id = {h["championid"]: h for h in cn["heroes"]}
    gl_regions = gl["regions"]
    gl_detail = gl["champions"]

    # 棱彩装备清单：官方 itype=prismatic 那 48 件。装备 id 两边不完全对齐
    # （外服 181 件里 154 件 id 与国服一致），所以再建一份名称索引兜底。
    prism_ids = {int(r["id"]) for r in cn["items"].get("棱彩", [])}
    prism_names = {item_meta[p]["name"] for p in prism_ids
                   if p in item_meta and item_meta[p].get("name")}
    name_meta = {}
    for m in item_meta.values():
        nm = m.get("name")
        if nm and nm not in name_meta:
            name_meta[nm] = m

    # 国服拍档按英雄分组。传进来的 cn_duos 必须已去重：接口对同一组合会在
    # 双方的榜单里各返回一次，不先去重就会在详情页出现两条一模一样的拍档。
    cn_pairs = {}
    for d in cn_duos:
        a, b = str(d["championid1"]), str(d["championid2"])
        cn_pairs.setdefault(a, []).append((b, d))
        cn_pairs.setdefault(b, []).append((a, d))

    heroes = []
    for h in index:
        hid = h["heroId"]
        cnrow = cn_by_id.get(hid, {})
        detail = gl_detail.get(hid, {})
        grow = detail.get("row", {})

        item = {
            "heroId": hid,
            "name": h["name"],
            "title": h["title"],
            "alias": h["alias"],
            "avatar": h["avatar"],
            "roles": h["roles"],
            "rolesCn": [ROLE_CN.get(r, r) for r in h["roles"]],
            "nicknames": h["nicknames"],
            "keywords": h["keywords"],
        }

        if cnrow:
            item["cn"] = {
                "winRate": round(cnrow["winrate"] * 100, 2),
                "pickRate": round(cnrow["userate"] * 100, 2),
                "banRate": round(cnrow["banrate"] * 100, 2),
                "tier": cnrow["hero_tier"],
                "rank": cnrow["irank"],
            }

        if grow:
            item["global"] = {
                "top3Rate": round(grow["top3Rate"], 2),
                "firstRate": round(grow["firstRate"], 2),
                "avgPlace": round(grow["avgPlace"], 2),
                "pickRate": round(grow["pickRate"], 2),
                "banRate": round(grow["banRate"], 2),
                "avgDamage": round(grow["avgDamage"]),
                "avgHealing": round(grow["avgHealing"]),
                "tier": grow["tier"],
                "games": grow["games"],
                "places": grow["places"],
            }

        regional = {}
        for region, node in gl_regions.items():
            for row in node.get("rows", []):
                if str(row["id"]) == hid:
                    regional[region] = round(row["top3Rate"], 2)
                    break
        if regional:
            item["regional"] = regional

        # 外服英雄专属符文：图标优先用国服静态资源（国内可访问）
        if detail.get("augments"):
            augs = []
            for a in detail["augments"]:
                m = aug_meta.get(a["id"], {})
                augs.append({
                    "id": a["id"],
                    "name": m.get("name") or a["name"],
                    "icon": m.get("icon_large") or _http_icon(a["icon"]),
                    "rarity": int(m["rarity"]) if m.get("rarity") is not None else a["rarity"],
                    "desc": clean_desc(m.get("desc", "")),
                    "pickShare": round(a["pickShare"], 2),
                })
            item["augments"] = augs

        # 出装推荐：优先 OP.GG（唯一带胜率 + 场次的源），缺失时回退 ggez 的登场率列表。
        og = opgg.get(hid)
        if og and og.get("items") and any(og["items"].values()):
            its, core = build_opgg_items(og, item_meta, catalog)
            # OP.GG 的斗魂页只列棱彩与鞋，普通装备补 ggez 的登场率列表
            # （只有出场率、没有胜率，页面按条降级显示，不混算）
            seen = {i["id"] for i in its}
            p_extra, n_extra = [], []
            for i in detail.get("items", []):
                gid = int(i["id"])
                key = str(gid)
                if key in seen:
                    continue
                m = item_meta.get(gid) or name_meta.get(i["name"]) or {}
                nm = m.get("name") or i["name"]
                is_prism = gid in prism_ids or nm in prism_names
                seen.add(key)
                if key not in catalog:
                    catalog[key] = {
                        "name": nm,
                        "icon": m.get("iconPath") or _http_icon(i["icon"]),
                        "desc": clean_desc(m.get("description", "")),
                        "price": m.get("price", ""),
                    }
                row = {
                    "id": key,
                    "name": nm,
                    "grp": "prismatic" if is_prism else "normal",
                    "pickShare": round(i.get("pickShare") or 0, 2),
                    "games": i.get("games", 0),
                }
                (p_extra if is_prism else n_extra).append(row)
            # OP.GG 每位英雄只给 5 件棱彩，而 ggez 的棱彩池有 15-31 件（出场率 ≥1%），
            # 用 ggez 的登场率补足；页面按登场率统一排序，缺胜率的条目只显示登场率。
            p_extra.sort(key=lambda x: -(x.get("pickShare") or 0))
            its.extend(p_extra[:15])
            its.extend(n_extra[:12])
            if its:
                item["items"] = its
                item["itemSrc"] = "opgg"
            if core:
                item["coreBuilds"] = core
        elif detail.get("items"):
            # 兜底：ggez 的装备只有登场率，棱彩靠国服装备榜的 id / 名称判定
            # （外服 181 件里 154 件 id 与国服一致，48 件棱彩名称全部能命中）。
            its = []
            for i in detail["items"]:
                gid = int(i["id"])
                m = item_meta.get(gid) or name_meta.get(i["name"]) or {}
                nm = m.get("name") or i["name"]
                is_prism = gid in prism_ids or nm in prism_names
                # 装备的图标/描述/价格按 id 收进公共表：同一件装备会出现在
                # 几十个英雄的推荐里，逐条内联会把详情包撑大一倍多。
                key = str(gid)
                if key not in catalog:
                    catalog[key] = {
                        "name": nm,
                        "icon": m.get("iconPath") or _http_icon(i["icon"]),
                        "desc": clean_desc(m.get("description", "")),
                        "price": m.get("price", ""),
                    }
                its.append({
                    "id": key,
                    "name": nm,
                    "pickShare": round(i.get("pickShare") or 0, 2),
                    "rarity": "prismatic" if is_prism else "normal",
                })
            item["items"] = its
            item["itemSrc"] = "ggez"

        # 技能加点顺序：三个数据源里只有 OP.GG 有
        if og and og.get("skill"):
            item["skill"] = og["skill"]

        # 外服拍档。ggez 的 pairs 不分样本量：实测 13% 的组合不足 30 场，
        # 最高的 84% 前三率只来自 57 场，直接按前三率排会把噪声顶到最前面。
        # 这里保留全部，用 reliable 标出 ≥100 场的组合，排序在页面侧做。
        if detail.get("pairs"):
            pairs = sorted(detail["pairs"],
                           key=lambda p: (-(p["games"] >= 100), -p["top3Rate"]))
            item["pairs"] = [{
                "ids": p["ids"], "games": p["games"],
                "top3Rate": round(p["top3Rate"], 2),
                "firstRate": round(p["firstRate"], 2),
                "avgPlace": round(p["avgPlace"], 2),
                "reliable": p["games"] >= 100,
            } for p in pairs]

        # 国服拍档（口径存疑，单独标注）
        if hid in cn_pairs:
            cn_duos = []
            for other, d in cn_pairs[hid]:
                cn_duos.append({
                    "id": other,
                    "winRate": round(d["douwinrate"] * 100, 2),
                    "pickRate": round(d["iratepct"] * 100, 2),
                    "rank": d["irank"],
                })
            cn_duos.sort(key=lambda x: -x["winRate"])
            item["cnPairs"] = cn_duos[:20]

        heroes.append(item)

    heroes.sort(key=lambda x: x.get("cn", {}).get("rank", 9999))
    return heroes


# ---------------------------------------------------------------- 符文
def build_augment_view(aug_meta):
    """国服符文榜 + 官方元数据（图标、稀有度、说明）。

    稀有度一律以官方静态表 fighting_rune.js 为准，不照抄接口的分榜归类：
    id 177「套娃」静态表标 rarity=2（棱彩），官方接口却把它放进黄金榜，
    照抄榜名会出现「棱彩符文躺在黄金筛选里」的自相矛盾。
    做法：综合榜按静态表标注；三档分榜只收静态表稀有度与本档一致的行，
    再把综合榜里属于本档却漏掉的补进来，保证三档合计等于综合榜、不重不漏。
    """
    cn = load("cn_arena.json")
    runes = cn["runes"]

    def row_of(r, rarity):
        m = aug_meta.get(r["id"], {})
        return {
            "id": r["id"],
            "name": m.get("name", ""),
            "apiName": m.get("api_name", ""),
            "icon": m.get("icon_large", ""),
            "rarity": rarity,
            "rarityCn": RARITY_CN.get(rarity, "未知"),
            "desc": clean_desc(m.get("desc", "")),
            "useRate": round(r["use_rate"] * 100, 2),
            "useRank": r["use_rank"],
            "useRankDelta": r["use_rank_delta"],
            "winRate": round(r["win_rate"] * 100, 2),
            "winRank": r["win_rank"],
            "winRankDelta": r["win_rank_delta"],
        }

    def static_rarity(m):
        return int(m["rarity"]) if m.get("rarity") is not None else None

    # 综合榜 = 基座
    base, offline = {}, 0
    for r in runes.get("综合", []):
        m = aug_meta.get(r["id"])
        if not m:
            offline += 1
            continue  # 静态表查不到 = 已下线旧符文
        base[r["id"]] = row_of(r, static_rarity(m))
    if offline:
        print(f"    [综合] 过滤 {offline} 条已下线符文")

    out = {"综合": sorted(base.values(), key=lambda x: x["useRank"])}

    for label in ("白银", "黄金", "棱彩"):
        want = BOARD_RARITY[label]
        got = {}
        for r in runes.get(label, []):
            m = aug_meta.get(r["id"])
            if not m:
                continue
            if static_rarity(m) != want:
                continue  # 接口分榜归类与官方元数据冲突，以元数据为准
            got[r["id"]] = row_of(r, want)
        added = 0
        for rid, it in base.items():
            if it["rarity"] == want and rid not in got:
                got[rid] = it
                added += 1
        if added:
            print(f"    [{label}] 按官方稀有度补入 {added} 条")
        out[label] = sorted(got.values(), key=lambda x: x["useRank"])
    return out


# ---------------------------------------------------------------- 装备
def build_item_view(item_meta, hero_by_id):
    """
    装备榜。接口数据日期明显滞后（实测 2026-05-14），仅作展示，不用于推荐。
    分类沿用官方 itype：综合 / 初始 / 棱彩 / 任务 / 传说。
    """
    cn = load("cn_arena.json")
    out = {}
    for label, rows in cn["items"].items():
        items = []
        for r in rows:
            m = item_meta.get(r["id"], {})
            # 适配英雄：接口给的是 heroId 列表，换成可渲染的 {id,name,avatar}
            hs = []
            for hid in (r.get("heroes") or [])[:10]:
                h = hero_by_id.get(str(hid))
                if h:
                    hs.append({"id": h["heroId"], "name": h["name"],
                               "avatar": h["avatar"]})
            items.append({
                "id": r["id"],
                "name": m.get("name", ""),
                "icon": m.get("iconPath", ""),
                "price": m.get("price", ""),
                "types": m.get("types") or [],
                "desc": (clean_desc(m.get("description", ""))
                         or clean_desc(m.get("plaintext", ""))),
                "useRate": round(r["use_rate"] * 100, 2),
                "useRank": r["use_rank"],
                "useDelta": r.get("use_rank_delta", 0),
                "winRate": round(r["win_rate"] * 100, 2),
                "winRank": r["win_rank"],
                "winDelta": r.get("win_rank_delta", 0),
                "heroes": hs,
                # 场次太少时官方给 0% 胜率，直接显示会被当成"最差装备"
                "lowSample": r["win_rate"] <= 0.02,
            })
        items.sort(key=lambda x: -x["winRate"])
        out[label] = items
    return out


# ---------------------------------------------------------------- 拍档
def build_duo_view(hero_by_id, cn_duos):
    """国服拍档榜 + 外服平均名次。cn_duos 已在上游按无序英雄对去重。"""
    gl = load("global_arena.json")

    gl_pairs = {}
    for hid, detail in gl["champions"].items():
        for p in detail.get("pairs", []):
            key = tuple(sorted(str(x) for x in p["ids"]))
            if key not in gl_pairs or p["games"] > gl_pairs[key]["games"]:
                gl_pairs[key] = p

    duos = []
    for d in cn_duos:
        key = tuple(sorted([str(d["championid1"]), str(d["championid2"])]))

        h1, h2 = hero_by_id.get(key[0], {}), hero_by_id.get(key[1], {})
        item = {
            "id1": key[0], "id2": key[1],
            "name1": h1.get("name", ""), "name2": h2.get("name", ""),
            "avatar1": h1.get("avatar", ""), "avatar2": h2.get("avatar", ""),
            "cnWinRate": round(d["douwinrate"] * 100, 2),
            "cnPickRate": round(d["iratepct"] * 100, 2),
            "cnBanRate1": round(d["banrate1"] * 100, 2),
            "cnBanRate2": round(d["banrate2"] * 100, 2),
        }
        g = gl_pairs.get(key)
        if g:
            item["globalTop3Rate"] = round(g["top3Rate"], 2)
            item["globalAvgPlace"] = round(g["avgPlace"], 2)
            item["globalGames"] = g["games"]
        duos.append(item)

    duos.sort(key=lambda x: -x["cnWinRate"])
    return duos


def dedupe_duos(rows):
    """按无序英雄对去重。接口对同一组合会在双方各自的榜单里各返回一次，
    不去重就会在详情页出现两条一模一样的拍档。"""
    seen, out = set(), []
    for d in rows:
        key = tuple(sorted([str(d["championid1"]), str(d["championid2"])]))
        if key in seen:
            continue
        seen.add(key)
        out.append(d)
    return out


# ---------------------------------------------------------------- 输出
def write_js(path, var, obj):
    compact = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    path.write_text(f"window.{var}={compact};\n", encoding="utf-8")


def main():
    aug_meta, item_meta = load_static()
    OUT.mkdir(parents=True, exist_ok=True)

    raw_duos = load("cn_arena.json")["duos"]
    cn_duos = dedupe_duos(raw_duos)
    print(f"国服拍档去重：{len(raw_duos)} → {len(cn_duos)} 组")

    out = {}
    item_catalog = {}
    opgg_payload = load_opgg()
    opgg = opgg_payload.get("heroes", {})
    if opgg:
        print(f"  OP.GG 英雄页：{len(opgg)} 位")
    print("生成英雄视图…")
    out["heroes"] = build_hero_view(aug_meta, item_meta, cn_duos, item_catalog, opgg)
    print(f"  {len(out['heroes'])} 位英雄，{len(item_catalog)} 件装备入公共表")

    print("生成符文视图…")
    out["augments"] = build_augment_view(aug_meta)
    print("  " + " / ".join(f"{k}:{len(v)}" for k, v in out["augments"].items()))

    hero_by_id = {h["heroId"]: h for h in out["heroes"]}

    print("生成装备视图…")
    out["items"] = build_item_view(item_meta, hero_by_id)
    print("  " + " / ".join(f"{k}:{len(v)}" for k, v in out["items"].items()))

    print("生成拍档视图…")
    out["duos"] = build_duo_view(hero_by_id, cn_duos)
    print(f"  {len(out['duos'])} 组")

    cn = load("cn_arena.json")
    gl = load("global_arena.json")
    out["meta"] = {
        "cnDate": cn["date"],
        "cnItemDate": cn.get("itemDate", ""),
        # 综合榜原始条数 − 过滤后条数 = 静态表查不到的已下线符文
        "augmentOffline": (len(cn["runes"].get("综合", []))
                           - len(out["augments"].get("综合", []))),
        "globalPatch": gl["regions"].get("all", {}).get("patch"),
        "globalMatches": gl["regions"].get("all", {}).get("matches"),
        # 装备与技能来自 OP.GG；缺失时页面回退 ggez
        "opggPatch": opgg_payload.get("patch"),
        "opggRegion": opgg_payload.get("region", "global"),
        "opggHeroes": len(opgg),
        "lowSampleGames": LOW_SAMPLE_GAMES,
        "regions": list(gl["regions"].keys()),
        "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
    }

    (OUT / "merged.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入 {OUT / 'merged.json'}（调试用，页面不加载）")

    # 英雄榜精简版
    slim = {
        "meta": out["meta"],
        "heroes": [
            {k: h.get(k) for k in ("heroId", "name", "title", "alias", "avatar",
                                   "rolesCn", "nicknames", "keywords", "cn", "global")}
            for h in out["heroes"]
        ],
    }
    # 装备公共表：详情页按 id 查图标/描述/价格，避免每个英雄重复内联
    write_js(OUT / "item_meta.js", "__ITEM_META__", item_catalog)
    print(f"已写入 {OUT / 'item_meta.js'}")

    write_js(OUT / "search_index.js", "__ARENA_SEARCH__", slim)
    print(f"已写入 {OUT / 'search_index.js'}")

    # 符文榜
    write_js(OUT / "augments.js", "__ARENA_AUGMENTS__",
             {"meta": out["meta"], "augments": out["augments"]})
    print(f"已写入 {OUT / 'augments.js'}")

    # 单英雄详情，按需加载
    DETAIL.mkdir(exist_ok=True)
    for old in DETAIL.glob("*.js"):
        old.unlink()
    for h in out["heroes"]:
        write_js(DETAIL / f"{h['heroId']}.js", "__HERO_DETAIL__", h)
    print(f"已写入 {DETAIL}/ （{len(out['heroes'])} 个详情文件）")

    both = sum(1 for h in out["heroes"] if "cn" in h and "global" in h)
    cn_only = sum(1 for h in out["heroes"] if "cn" in h and "global" not in h)
    gl_only = sum(1 for h in out["heroes"] if "cn" not in h and "global" in h)
    print(f"覆盖：国服+外服 {both} 位，仅国服 {cn_only} 位，仅外服 {gl_only} 位")


if __name__ == "__main__":
    main()
