"""
英雄搜索：支持中文名、称号、英文名、拼音、拼音首字母、官方简称、社区外号。

匹配优先级（得分从高到低）：
  100  精确匹配中文名 / 社区外号
   90  精确匹配称号 / 英文名
   80  精确匹配官方简称
   60  前缀匹配以上任意字段
   40  拼音或拼音首字母匹配
   20  子串包含
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX_PATH = ROOT / "data" / "hero_index.json"

_index_cache = None


def load_index(path=None):
    """加载英雄索引，带缓存。"""
    global _index_cache
    if path is None:
        if _index_cache is not None:
            return _index_cache
        path = INDEX_PATH
        _index_cache = json.loads(Path(path).read_text(encoding="utf-8"))
        return _index_cache
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _score(hero, q, q_lower):
    """计算单个英雄与查询词的匹配得分，0 表示不匹配。"""
    name = hero["name"]                # 中文名，如「亚索」
    title = hero["title"]              # 称号，如「疾风剑豪」
    alias = hero["alias"]              # 英文标识
    nicknames = hero.get("nicknames", [])
    keywords = hero.get("keywords", [])

    # 精确匹配
    if q == name or q in nicknames:
        return 100, "外号" if q in nicknames and q != name else "名称"
    if q == title or q_lower == alias.lower():
        return 90, "称号" if q == title else "英文名"
    if q in keywords or q_lower in [k.lower() for k in keywords]:
        return 80, "简称"

    # 前缀匹配
    for value, label in [(name, "名称"), (title, "称号"),
                         (alias, "英文名")]:
        if value.lower().startswith(q_lower):
            return 60, label
    for k in keywords:
        if k.lower().startswith(q_lower):
            return 60, "简称"
    for n in nicknames:
        if n.lower().startswith(q_lower):
            return 60, "外号"

    # 拼音 / 首字母（keywords 里含全拼与首字母）
    for k in keywords:
        if q_lower in k.lower():
            return 40, "拼音"

    # 子串
    for value, label in [(name, "名称"), (title, "称号"),
                         (alias, "英文名")]:
        if q_lower in value.lower():
            return 20, label
    for n in nicknames:
        if q_lower in n.lower():
            return 20, "外号"

    return 0, ""


def search(query, limit=20, index=None):
    """
    搜索英雄。
    返回按得分降序排列的列表，每项为英雄信息加 _score 与 _matched。
    """
    if not query or not query.strip():
        return []
    q = query.strip()
    q_lower = q.lower()
    heroes = index if index is not None else load_index()

    results = []
    for hero in heroes:
        score, label = _score(hero, q, q_lower)
        if score > 0:
            item = dict(hero)
            item["_score"] = score
            item["_matched"] = label
            results.append(item)

    results.sort(key=lambda x: (-x["_score"], x["name"]))
    return results[:limit]


if __name__ == "__main__":
    tests = ["刀妹", "大虫子", "大眼睛", "托儿索", "儿童劫", "小学僧",
             "亚索", "疾风剑豪", "yasuo", "ys", "jfjh", "石头人",
             "滑板鞋", "无E烦", "坤坤", "腰子", "女枪", "小法"]
    for t in tests:
        hits = search(t, limit=3)
        if hits:
            h = hits[0]
            print(f"{t:8s} → {h['name']}（{h['title']}）"
                  f" 匹配方式={h['_matched']} 得分={h['_score']}"
                  f"  候选={[x['name'] for x in hits[1:]]}")
        else:
            print(f"{t:8s} → 无结果")
