"""
斗魂竞技场数据采集器
同时采集国服官方接口 + 外服数据站，生成合并数据集与英雄搜索索引。

国服数据源：腾讯英雄联盟官网排行榜（mlol.qt.qq.com）
外服数据源：ggez.gg（SvelteKit 内嵌 JSON，Riot 官方 API 的韩/欧/美/巴西/台湾数据）
静态元数据：腾讯官方英雄列表、符文、装备
"""
import json
import re
import ssl
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from jsliteral import loads as js_loads, JSLiteralError
import opgg as opgg_src

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RAW = DATA / "raw"
RAW.mkdir(parents=True, exist_ok=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

CN_BASE = "https://mlol.qt.qq.com/go/battle_info/odp_proxy"
CN_HEADERS = {"Referer": "https://lol.qq.com/", "User-Agent": UA}
GZ_HEADERS = {"User-Agent": UA}

STATIC = {
    "hero_list": "https://game.gtimg.cn/images/lol/act/img/js/heroList/hero_list.js",
    "augment": "https://game.gtimg.cn/images/lol/act/img/js/fighting_rune/fighting_rune.js",
    "item": "https://game.gtimg.cn/images/lol/act/img/js/items/items.js",
}

# 国服装备榜分类：综合 / 初始 / 棱彩 / 任务 / 传说
EQUIP_TYPES = {"255": "综合", "initial": "初始", "prismatic": "棱彩",
               "augment": "任务", "legend": "传说"}
# 国服符文榜分类：综合 / 白银 / 黄金 / 棱彩
RUNE_TYPES = {"255": "综合", "0": "白银", "1": "黄金", "2": "棱彩"}
# 外服区域
REGIONS = ["all", "kr", "euw", "na", "br", "tw"]


_SSL_CTX = None


def _ssl_ctx():
    """部分公司网络会替换证书链，校验失败时退回不校验（本工具仅读公开榜单）。"""
    global _SSL_CTX
    if _SSL_CTX is None:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        _SSL_CTX = ctx
    return _SSL_CTX


class Resp:
    """urllib 响应的极简包装，保留 .text / .json() 两个接口。"""

    def __init__(self, body, charset):
        self.content = body
        self.text = body.decode(charset or "utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


def get(url, headers, retries=3, timeout=30):
    """带重试的 GET，只用标准库，不依赖 requests/httpx。"""
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout,
                                        context=_ssl_ctx()) as r:
                return Resp(r.read(), r.headers.get_content_charset())
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"请求失败 {url}: {last}")


# ---------------------------------------------------------------- 静态元数据

def fetch_static():
    """英雄、符文、装备的静态信息。"""
    out = {}
    for key, url in STATIC.items():
        r = get(url, {"User-Agent": UA})
        out[key] = r.json()
        print(f"  [静态] {key}: OK")
    (RAW / "static.json").write_text(
        json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


# ---------------------------------------------------------------- 国服数据

def cn_latest_date():
    """从符文榜接口探测最新数据日期（紧凑格式 YYYYMMDD）。"""
    r = get(f"{CN_BASE}/douhun_rune_rank?itype=255", CN_HEADERS)
    raw = r.json()["data"]["_fieldValues"]["R11514"]
    m = re.search(r'dtstatdate\\?":\\?"(\d{8})', raw)
    if not m:
        raise RuntimeError("无法解析国服数据日期")
    return m.group(1)


def parse_stat_list(payload):
    """
    解析下划线分隔的统计串。
    每段格式：id_登场率_登场排名_登场排名变化_胜率_胜率排名_胜率排名变化[_适配英雄ID列表]
    """
    rows = []
    for seg in payload.split("#"):
        if not seg.strip():
            continue
        parts = seg.split("_")
        if len(parts) < 7:
            continue
        try:
            row = {
                "id": int(parts[0]),
                "use_rate": float(parts[1]),
                "use_rank": int(parts[2]),
                "use_rank_delta": int(parts[3]),
                "win_rate": float(parts[4]),
                "win_rank": int(parts[5]),
                "win_rank_delta": int(parts[6]),
            }
        except ValueError:
            continue
        if len(parts) > 7 and parts[7]:
            row["heroes"] = [int(x) for x in parts[7].split("&") if x.isdigit()]
        rows.append(row)
    return rows


def fetch_cn_duos(date, hero_ids, workers=4):
    """
    逐英雄拉取「最佳拍档」后合并去重。

    为什么不直接翻页：该接口每页固定 30 条（pagesize 无效），pageindex>30 返回空，
    全局排序最多只能取到 930 组，而 irank 实际到 7000+，覆盖率只有约 12%，
    导致长尾英雄（如卡蜜尔）只剩 1 个拍档。对 championid 查询返回的是该英雄
    自己的前 30 组，逐英雄拉取后合并，覆盖率接近 100%。
    """
    def one(hid):
        # pagesize/pageindex 必须显式带上：缺了接口返回 code=2003 + 空数组，
        # 不会报错，只会静默少数据。pagesize 本身无效（固定 30 条）。
        q = (f"{CN_BASE}/get1700_rank_double?date={date}&championid={hid}"
             f"&role1=&role2=&pagesize=100&pageindex=0"
             f"&item=douwinrate&order=desc")
        try:
            d = get(q, CN_HEADERS).json()
        except RuntimeError as e:  # noqa: BLE001
            print(f"    ! championid={hid} 拉取失败：{e}")
            return []
        if d.get("code", 0) != 0:
            print(f"    ! championid={hid} 返回 code={d['code']}")
            return []
        return d.get("data") or []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        batches = list(pool.map(one, hero_ids))

    seen, duos = set(), []
    for batch in batches:
        for d in batch:
            key = tuple(sorted([str(d["championid1"]), str(d["championid2"])]))
            if key in seen:
                continue
            seen.add(key)
            duos.append(d)
    duos.sort(key=lambda d: d["irank"])
    return duos


def fetch_cn(date):
    """采集国服竞技场全量榜单。"""
    result = {"date": date, "heroes": [], "duos": [],
              "runes": {}, "items": {}}

    # 英雄强度榜。符文榜的日期可能比英雄榜领先一天，这里先按探测日期取，
    # 不足 170 条再退回「不传 date（接口默认最新）」，仍然不足就中止，
    # 绝不把空表当成功——否则页面会静默退化成 173 张「暂无数据」。
    heroes = []
    for d in (date, ""):
        q = (f"{CN_BASE}/douhun_hero_overview?item=winrate&order=desc"
             f"&role=&championid=")
        if d:
            q += f"&date={d}"
        d = get(q, CN_HEADERS).json()
        heroes = (d.get("data") or []) if d.get("code", 0) == 0 else []
        if len(heroes) >= 170:
            break
        print(f"  ! 英雄榜 date={d or '最新'} 仅 {len(heroes)} 条，换一种口径重试")
    if len(heroes) < 170:
        raise RuntimeError(f"英雄榜只取到 {len(heroes)} 条（预期 ≥170），"
                           f"接口可能未更新，已中止以免产出空榜")
    result["heroes"] = heroes
    print(f"  [国服] 英雄榜: {len(heroes)} 位")

    # 队内双人组合榜：逐英雄取后合并去重（见 fetch_cn_duos 注释）
    duos = fetch_cn_duos(date, [str(h["championid"]) for h in heroes])
    result["duos"] = duos
    print(f"  [国服] 拍档榜: {len(duos)} 组（{len(heroes)} 位英雄合并去重）")

    # 符文榜（各稀有度）
    for itype, label in RUNE_TYPES.items():
        r = get(f"{CN_BASE}/douhun_rune_rank?itype={itype}", CN_HEADERS)
        raw = r.json().get("data", {}).get("_fieldValues", {}).get("R11514", "")
        try:
            payload = json.loads(raw)["augmentlist"]
        except (json.JSONDecodeError, TypeError, KeyError):
            result["runes"][label] = []
            continue
        rows = parse_stat_list(payload)
        result["runes"][label] = rows
        print(f"  [国服] 符文榜[{label}]: {len(rows)} 条")

    # 装备榜（各类型）
    item_date = ""
    for itype, label in EQUIP_TYPES.items():
        r = get(f"{CN_BASE}/douhun_equip_rank?itype={itype}", CN_HEADERS)
        raw = r.json().get("data", {}).get("_fieldValues", {}).get("R11513", "")
        try:
            parsed = json.loads(raw)
            payload = parsed["itemlist"]
            item_date = parsed.get("dtstatdate", item_date)
        except (json.JSONDecodeError, TypeError, KeyError):
            result["items"][label] = []
            continue
        rows = parse_stat_list(payload)
        result["items"][label] = rows
        print(f"  [国服] 装备榜[{label}]: {len(rows)} 条")
    result["itemDate"] = item_date
    if item_date and item_date != date:
        print(f"  ⚠ 装备榜数据日期 {item_date} 与英雄榜 {date} 不一致，"
              f"装备数据可能已停更")

    text = json.dumps(result, ensure_ascii=False, indent=1)
    # 同时保留「最新」和「按日期归档」两份：接口只给当日快照，
    # 覆盖写会让历史数据永久丢失，出了问题无法回溯。
    (RAW / "cn_arena.json").write_text(text, encoding="utf-8")
    (RAW / f"cn_arena_{date}.json").write_text(text, encoding="utf-8")
    return result


# ---------------------------------------------------------------- 外服数据

def parse_ggez(html):
    """
    从 ggez.gg 页面提取 SvelteKit 内嵌的数据节点。
    数据是 JS 对象字面量（键名无引号），需用 jsliteral 解析。
    """
    i = html.find("data: [{type:")
    if i < 0:
        return []
    seg = html[i:]
    nodes = []
    for m in re.finditer(r'\{type:"data",data:', seg):
        start = m.end()
        end = match_brace(seg, start)
        if end < 0:
            continue
        body = seg[start:end + 1]
        try:
            nodes.append(js_loads(body))
        except (JSLiteralError, ValueError, IndexError):
            continue
    return nodes


def match_brace(s, start):
    """从 start 处的 { 开始扫描，返回配对 } 的下标（跳过字符串内容）。"""
    depth, i, n = 0, start, len(s)
    while i < n:
        c = s[i]
        if c in "\"'`":
            quote, i = c, i + 1
            while i < n and s[i] != quote:
                if s[i] == "\\":
                    i += 1
                i += 1
            i += 1
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def fetch_ggez_tierlist(region):
    """外服梯队榜。数据在节点的 list 键下。"""
    r = get(f"https://ggez.gg/zh/tierlist/arena?region={region}", GZ_HEADERS)
    for node in parse_ggez(r.text):
        if not isinstance(node, dict):
            continue
        if "list" in node and isinstance(node["list"], dict):
            return node["list"]
        if "rows" in node:
            return node
    return {}


def fetch_ggez_champion(alias, region):
    """外服英雄详情：强度、符文、装备、搭档。"""
    r = get(f"https://ggez.gg/zh/champion/{alias}/arena?region={region}",
            GZ_HEADERS)
    for node in parse_ggez(r.text):
        if isinstance(node, dict) and "row" in node:
            return node
    return {}


def fetch_global(champions):
    """采集外服梯队榜 + 每英雄详情。"""
    result = {"regions": {}, "champions": {}}

    for region in REGIONS:
        node = fetch_ggez_tierlist(region)
        result["regions"][region] = node
        rows = node.get("rows", [])
        print(f"  [外服] 梯队榜[{region}]: {len(rows)} 位 "
              f"版本 {node.get('patch')} 对局 {node.get('matches')}")

    # 英雄详情只采 all 区域（含符文、装备、搭档）。
    # 173 个页面串行要 5-10 分钟，改为 4 并发；失败只跳过该英雄，不中断整体。
    def one(ch):
        try:
            return ch, fetch_ggez_champion(ch["alias"], "all")
        except RuntimeError as e:  # noqa: BLE001
            print(f"    ! {ch['alias']} 详情失败：{e}")
            return ch, {}

    with ThreadPoolExecutor(max_workers=4) as pool:
        fetched = list(pool.map(one, champions))

    for ch, node in fetched:
        if not node:
            continue
        result["champions"][str(ch["heroId"])] = {
            "alias": ch["alias"],
            "patch": node.get("patch"),
            "rank": node.get("rank"),
            "total": node.get("total"),
            "row": node.get("row", {}),
            "augments": node.get("augments", []),
            "items": node.get("items", []),
            "pairs": node.get("pairs", []),
        }
    print(f"  [外服] 英雄详情: {len(result['champions'])}/{len(champions)}")

    (RAW / "global_arena.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


# ---------------------------------------------------------------- OP.GG

def fetch_opgg(heroes, region="global"):
    """
    OP.GG 全英雄页：装备带胜率/场次/平均名次，另有技能加点顺序。
    这是唯一能补上「装备胜率」的源（国服装备榜停更、ggez 装备只有登场率）。
    抓取失败不影响其它数据源：页面侧会回退到 ggez 的装备列表。

    region 默认 global（全球服）。韩服要传 "kr"，但斗魂样本只有全球的 1/10 左右。
    """
    try:
        records = opgg_src.collect(heroes, region=region)
    except Exception as e:  # noqa: BLE001
        print(f"  ! OP.GG 采集整体失败，跳过：{e}")
        return None

    ok = sum(1 for r in records.values() if "error" not in r)
    patch = next((r.get("patch") for r in records.values() if r.get("patch")), None)
    print(f"  [OP.GG] 英雄页: {ok}/{len(heroes)}，版本 {patch}")
    payload = {
        "source": "op.gg",
        "region": region,   # 实测：不带参数 == global（全球服），不是「All Servers」的模糊口径
        "patch": patch,
        "fetchedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "heroes": records,
    }
    (RAW / "opgg.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


# ---------------------------------------------------------------- 搜索索引

def build_search_index(static, extra_path):
    """
    生成英雄搜索索引。
    检索字段：中文名、称号、英文名、拼音、拼音首字母、官方简称、社区外号。
    """
    extra = {}
    if extra_path.exists():
        extra = json.loads(extra_path.read_text(encoding="utf-8"))
        extra = {k: v for k, v in extra.items() if not k.startswith("_")}

    index = []
    for h in static["hero_list"]["hero"]:
        hid = str(h["heroId"])
        kw = [k for k in h.get("keywords", "").split(",") if k]
        nick = extra.get(hid, [])
        index.append({
            "heroId": hid,
            "name": h["title"],          # 中文名，如「亚索」
            "title": h["name"],          # 称号，如「疾风剑豪」
            "alias": h["alias"],         # 英文标识
            "roles": h.get("roles", []),
            "keywords": kw,              # 官方简称 + 拼音
            "nicknames": nick,           # 社区外号（补充）
            "avatar": f"https://game.gtimg.cn/images/lol/act/img/champion/{h['alias']}.png",
        })

    (DATA / "hero_index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")

    total_kw = sum(len(x["keywords"]) for x in index)
    total_nick = sum(len(x["nicknames"]) for x in index)
    print(f"  [索引] {len(index)} 位英雄，官方关键词 {total_kw} 个，"
          f"社区外号 {total_nick} 个")
    return index


# ---------------------------------------------------------------- 主流程

def main(argv=None):
    argv = sys.argv if argv is None else argv
    only = argv[1].lstrip("-") if len(argv) > 1 else ""
    if only not in ("", "cn", "global", "opgg"):
        raise SystemExit("用法: python collect.py [--cn | --global | --opgg]")

    print("=" * 56)
    print("斗魂竞技场数据采集")
    print("=" * 56)

    static = fetch_static()

    if only in ("", "cn"):
        print("\n[1/4] 英雄搜索索引")
        build_search_index(static, DATA / "hero_nicknames_extra.json")

        print("\n[2/4] 国服数据")
        date = cn_latest_date()
        print(f"  数据日期: {date}")
        fetch_cn(date)

    if only in ("", "global"):
        print("\n[3/4] 外服数据（ggez，173 位英雄，约需 2-4 分钟）")
        fetch_global(static["hero_list"]["hero"])

    if only in ("", "opgg"):
        print("\n[4/4] OP.GG 数据（173 位英雄，约需 20 秒）")
        fetch_opgg(static["hero_list"]["hero"])

    print("\n" + "=" * 56)
    print(f"完成，输出目录: {DATA}")
    print("=" * 56)


if __name__ == "__main__":
    main()
