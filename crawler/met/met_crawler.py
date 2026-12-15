#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Met（大都会艺术博物馆）官方开放数据爬虫 —— 无需 API Key

两种用法（任选其一）：
1. 把你筛选好的文物 ID 填进 ids.txt（每行一个数字），脚本优先使用这些 ID；
2. ids.txt 为空时，脚本用顶部 SEARCH_KEYWORDS 自动搜索指定数量的文物。

运行：python met_crawler.py
"""

import csv
import html
import json
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# ================= 每次运行前，只需要修改这一块 =================

DEPARTMENT_ID = 6                # 6 = Asian Art（亚洲艺术），可改成 None 表示不限
SEARCH_KEYWORDS = "Chinese porcelain"  # 搜索关键词；想要 pattern 限制就改成 "Chinese porcelain pattern"
MAX_OBJECTS = 30                 # 最多抓取多少件（搜索模式下为“最多检查多少件”）
MIN_SLEEP = 1.2                  # 两次请求之间的最小间隔（秒），礼貌起见请勿低于 1

CULTURE_KEEP = "china"           # 地域限制：culture 含该词才保留；留空 "" 表示不限
# 二次文本过滤：默认关闭。因为你在 Met 网页已经筛过 "pattern"，
# 这里留 [] 可避免误杀；若想再按标题/材质/标签等复核，改为 ["pattern"]
REQUIRED_TEXT_TERMS: list[str] = []

# 实物载体过滤：只保留“器物/织物/漆器/金属器”等载体上的纹样，
# 过滤掉纯书画、拓片等不利于纹样提取的对象；留空 [] 表示不限。
CARRIER_TERMS = [
    "porcelain", "ceramic", "stoneware", "vase", "jar", "bowl", "dish",
    "plate", "cup", "ewer", "bottle", "textile", "silk", "robe", "costume",
    "embroidery", "lacquer", "bronze", "metalwork", "mirror", "box",
    "screen", "furniture", "tile", "cloisonne", "jade", "glass", "rubbing",
]

# 想在 CSV/本地图册中保留哪些字段？直接增删下面列表即可
# 例如不想要 culture、dimensions，就把它们从列表里删掉（默认已删）
INCLUDE_FIELDS = [
    "objectID",
    "title",
    "objectDate",
    "period",
    "dynasty",
    "medium",
    "classification",
    "department",
    "tags",
    "objectURL",
    "creditLine",
    "local_images",
]

# ================= 以下一般不用改 =================

BASE_URL = "https://collectionapi.metmuseum.org/public/collection/v1"
USER_AGENT = "ZhonghuaWenmai-Course/0.2 (educational non-commercial)"

DEFAULT_CSV_FIELDS = [
    "objectID", "title", "objectDate", "culture", "period",
    "dynasty", "medium", "dimensions", "classification",
    "department", "tags", "objectURL", "creditLine", "local_images",
]
CSV_FIELDS = INCLUDE_FIELDS or DEFAULT_CSV_FIELDS

FIELD_LABELS = {
    "objectID": "Met 编号",
    "title": "名称",
    "objectDate": "年代",
    "culture": "地域",
    "period": "时期",
    "dynasty": "朝代",
    "medium": "材质/工艺",
    "dimensions": "尺寸",
    "classification": "分类",
    "department": "部门",
    "tags": "主题标签",
    "objectURL": "Met 原页面",
    "creditLine": "来源说明",
    "local_images": "本地图片",
}

ROOT = pathlib.Path(__file__).resolve().parent
IDS_FILE = ROOT / "ids.txt"
RAW_DIR = ROOT / "met_output" / "raw_json"
IMG_DIR = ROOT / "met_output" / "images"
CSV_FILE = ROOT / "met_output" / "met_records.csv"
RAW_DIR.mkdir(parents=True, exist_ok=True)
IMG_DIR.mkdir(parents=True, exist_ok=True)


def _open(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def get_json(url: str, retries: int = 3) -> dict:
    """带重试的 GET JSON"""
    for attempt in range(1, retries + 1):
        try:
            return json.loads(_open(url).decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 记录后重试
            print(f"  请求失败（第 {attempt}/{retries} 次）：{url}\n    {exc}")
            if attempt < retries:
                time.sleep(3 * attempt)
    raise RuntimeError(f"请求连续失败：{url}")


def download(url: str, dest: pathlib.Path, retries: int = 3) -> bool:
    """下载单个图片文件"""
    for attempt in range(1, retries + 1):
        try:
            dest.write_bytes(_open(url))
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"  图片下载失败（第 {attempt}/{retries} 次）：{url}\n    {exc}")
            if attempt < retries:
                time.sleep(2 * attempt)
    return False


def load_ids_from_file() -> list[str]:
    """读取 ids.txt 中的手动选择 ID（优先于关键词搜索）"""
    if not IDS_FILE.exists():
        return []
    ids: list[str] = []
    seen: set[str] = set()
    for line in IDS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.isdigit() and line not in seen:
            ids.append(line)
            seen.add(line)
    return ids


def search_ids(keywords: str, department_id: int | None, limit: int) -> list[str]:
    """使用 Met 官方搜索接口获取 objectID 列表"""
    params = {
        "q": keywords,
        "hasImages": "true",
        "isPublicDomain": "true",
    }
    if department_id:
        params["departmentId"] = str(department_id)
    url = f"{BASE_URL}/search?{urllib.parse.urlencode(params)}"
    print(f"搜索：{keywords}（部门 ID={department_id}）")
    data = get_json(url)
    ids = data.get("objectIDs") or []
    print(f"搜索到 {len(ids)} 件，本次最多取 {limit} 件")
    return [str(x) for x in ids[:limit]]


def text(value) -> str:
    """把 API 里的各种类型统一成 CSV 可写的字符串"""
    if value is None:
        return ""
    if isinstance(value, list):
        return " | ".join(text(v) for v in value)
    return str(value)


def searchable_text(data: dict) -> str:
    """把用于关键词/地域过滤的文本拼在一起"""
    parts = [
        data.get("title"),
        data.get("objectName"),
        data.get("culture"),
        data.get("classification"),
        data.get("medium"),
        data.get("department"),
        " | ".join(t.get("term", "") for t in (data.get("tags") or [])),
    ]
    return " ".join(text(p) for p in parts).lower()


def keep_by_culture(data: dict) -> bool:
    if not CULTURE_KEEP:
        return True
    block = text(data.get("culture")) + " " + text(data.get("geography"))
    return CULTURE_KEEP.lower() in block.lower()


def keep_by_required_terms(data: dict) -> bool:
    if not REQUIRED_TEXT_TERMS:
        return True
    block = searchable_text(data)
    return all(term.lower() in block for term in REQUIRED_TEXT_TERMS)


def keep_by_carrier(data: dict) -> bool:
    """要求元数据里出现“实物载体”类词汇，避免抓到纯书画/拓片"""
    if not CARRIER_TERMS:
        return True
    block = searchable_text(data)
    return any(term.lower() in block for term in CARRIER_TERMS)


def field_value(data: dict, field: str, local_images: list[str]) -> str:
    """按 INCLUDE_FIELDS 取 CSV 字段值"""
    if field == "local_images":
        return " | ".join(local_images)
    if field == "tags":
        return " | ".join(t.get("term", "") for t in (data.get("tags") or []))
    return text(data.get(field))


def read_csv_records() -> list[dict]:
    """读取汇总 CSV，按 objectID 去重（重复运行只保留最后一条）"""
    if not CSV_FILE.exists():
        return []
    rows: dict[str, dict] = {}
    with CSV_FILE.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            oid = (row.get("objectID") or "").strip()
            if oid:
                rows[oid] = row
    return list(rows.values())


def write_viewer(records: list[dict]) -> pathlib.Path:
    """生成一个可双击打开、逐件浏览图片与所选字段的本地图册"""
    viewer_dir = CSV_FILE.parent
    viewer_path = viewer_dir / "viewer.html"
    cards = []

    for row in records:
        title = row.get("title") or row.get("objectID") or "未命名"
        object_url = row.get("objectURL") or ""

        image_rel = ""
        first_img = (row.get("local_images") or "").split(" | ")[0].strip()
        if first_img:
            try:
                abs_path = (ROOT / first_img).resolve()
                image_rel = abs_path.relative_to(viewer_dir.resolve()).as_posix()
            except ValueError:
                image_rel = ""

        fields_html = []
        for field in CSV_FIELDS:
            value = (row.get(field) or "").strip()
            if not value or field in ("objectID", "local_images"):
                continue
            label = FIELD_LABELS.get(field, field)
            if field == "objectURL":
                value_html = f'<a href="{html.escape(value)}" target="_blank">打开 Met 原页面 ↗</a>'
            else:
                value_html = html.escape(value)
            fields_html.append(
                f'<dt>{html.escape(label)}</dt><dd>{value_html}</dd>'
            )

        img_html = ""
        if image_rel:
            img_html = (
                f'<a href="{urllib.parse.quote(image_rel)}" target="_blank">'
                f'<img loading="lazy" src="{urllib.parse.quote(image_rel)}" alt="{html.escape(title)}">'
                f"</a>"
            )
        else:
            img_html = '<div class="noimg">无图片</div>'

        cards.append(
            "<article>"
            f"{img_html}"
            f"<h3>{html.escape(title)}</h3>"
            f"<dl>{''.join(fields_html)}</dl>"
            "</article>"
        )

    page = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>中华纹脉 · Met 采集图册</title>
<style>
body{font-family:'Microsoft YaHei',sans-serif;background:#f7f3ea;color:#2b2118;margin:24px}
h1{text-align:center}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:18px;max-width:1600px;margin:0 auto}
article{background:#fff;border:1px solid #ddd;border-radius:10px;padding:14px;box-shadow:0 2px 6px rgba(0,0,0,.08)}
img{width:100%;height:220px;object-fit:contain;background:#fff;border:1px solid #eee;border-radius:6px}
.noimg{height:220px;display:flex;align-items:center;justify-content:center;background:#eee;border-radius:6px;color:#888}
h3{margin:10px 0 6px;font-size:16px}
dl{margin:0;font-size:13px}
dt{color:#8a6d3b;font-weight:bold;margin-top:6px}
dd{margin:0 0 2px 6px}
</style></head><body>
<h1>中华纹脉 · Met 采集图册（共 __COUNT__ 件）</h1>
<div class="grid">__CARDS__</div>
</body></html>
"""
    page = page.replace("__COUNT__", str(len(records)))
    page = page.replace("__CARDS__", "".join(cards))

    viewer_path.write_text(page, encoding="utf-8")
    return viewer_path


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print("=== Met 官方开放数据爬虫（无需 API Key）===")
    print(f"筛选：地域含 '{CULTURE_KEEP}'，文本必须含 {REQUIRED_TEXT_TERMS}")
    print(f"实物载体过滤：{'开启（' + str(len(CARRIER_TERMS)) + ' 个载体词）' if CARRIER_TERMS else '关闭'}")

    ids = load_ids_from_file()
    source = "ids.txt（手动筛选）"
    if not ids:
        ids = search_ids(SEARCH_KEYWORDS, DEPARTMENT_ID, MAX_OBJECTS)
        source = f"关键词搜索：{SEARCH_KEYWORDS}"
    print(f"来源：{source}，共 {len(ids)} 件待抓取\n")

    csv_need_header = not CSV_FILE.exists()
    csv_file = CSV_FILE.open("a", encoding="utf-8-sig", newline="")
    writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS)
    if csv_need_header:
        writer.writeheader()

    saved = 0
    skipped = 0
    try:
        for oid in ids:
            meta_path = RAW_DIR / f"{oid}.json"
            if meta_path.exists():
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                print(f"[缓存] {oid}")
            else:
                print(f"[抓取] objectID={oid}")
                data = get_json(f"{BASE_URL}/objects/{oid}")
                meta_path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

            # 只要公有领域且带主图的记录（CC0，可自由用于课程）
            if not data.get("isPublicDomain") or not data.get("primaryImage"):
                print(f"  跳过：非公有领域或无主图（objectID={oid}）")
                skipped += 1
                continue

            if not keep_by_culture(data):
                print(f"  跳过：地域不含 {CULTURE_KEEP}（objectID={oid}）")
                skipped += 1
                continue
            if not keep_by_required_terms(data):
                print(f"  跳过：文本不含 {REQUIRED_TEXT_TERMS}（objectID={oid}）")
                skipped += 1
                continue
            if not keep_by_carrier(data):
                print(f"  跳过：未命中实物载体词（objectID={oid}）")
                skipped += 1
                continue

            img_urls = [data.get("primaryImage")]
            img_urls += data.get("additionalImages") or []
            local_images = []
            for idx, url in enumerate(img_urls):
                if not url:
                    continue
                suffix = pathlib.Path(url.split("?")[0]).suffix or ".jpg"
                dest = IMG_DIR / oid / f"{idx:02d}{suffix}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() or download(url, dest):
                    local_images.append(dest.relative_to(ROOT).as_posix())
                time.sleep(MIN_SLEEP)

            writer.writerow({
                field: field_value(data, field, local_images)
                for field in CSV_FIELDS
            })
            saved += 1
            print(f"  已保存：{data.get('title', '')}（共 {len(local_images)} 张图）\n")
            time.sleep(MIN_SLEEP)
    finally:
        csv_file.close()

    viewer_path = write_viewer(read_csv_records())
    print(f"完成：成功 {saved} 件，跳过 {skipped} 件")
    print(f"详情 JSON：{RAW_DIR}")
    print(f"图片目录：{IMG_DIR}")
    print(f"汇总表格：{CSV_FILE}")
    print(f"本地图册（浏览器双击打开）：{viewer_path}")


if __name__ == "__main__":
    main()
