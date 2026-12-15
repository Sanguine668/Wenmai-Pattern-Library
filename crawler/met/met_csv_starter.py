#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
用 Met 官方开放数据 CSV 快速筛选，再按命中对象取图片，生成起步数据集。

用法：
python met_csv_starter.py --max 120

输出：crawler/met/starter_output/met_starter.csv、images/、meta/、viewer.html
"""

import argparse
import csv
import html
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent
CSV_PATH = ROOT / "cache" / "MetObjects.csv"
API = "https://collectionapi.metmuseum.org/public/collection/v1/objects/"
UA = "ZhonghuaWenmai-Course/0.1 (educational non-commercial)"

CARRIER_MAP = [
    (("porcelain", "ceramic", "stoneware"), "瓷器"),
    (("bronze", "metalwork", "cloisonne"), "金属器"),
    (("lacquer",), "漆器"),
    (("silk", "textile", "robe", "embroidery", "costume", "garment"), "织物"),
    (("jade",), "玉器"),
    (("rubbing",), "拓片"),
    (("glass",), "玻璃器"),
    (("box", "mirror", "vessel", "ewer", "plate", "dish", "bowl", "jar", "vase"), "其他器物"),
]
EXCLUDE_TERMS = ("painting", "calligraphy", "album", "handscroll", "hanging scroll", "fan", "seal")
MOTIF_MAP = [
    (("dragon",), "龙纹"),
    (("phoenix", "fenghuang"), "凤纹"),
    (("lotus", "peony", "flower", "floral", "chrysanthemum", "plum"), "花卉纹"),
    (("scroll", "vine", "tendril"), "缠枝/卷草纹"),
    (("cloud",), "云纹"),
    (("geometric", "meander", "diaper", "fret", "wave"), "几何纹"),
    (("longevity", "shou", "fu", "character"), "文字纹"),
]


def detect(mapping, text_block: str) -> str:
    for keys, label in mapping:
        if any(k in text_block for k in keys):
            return label
    return ""


def century_of(begin: str) -> str:
    try:
        year = int(begin)
    except (TypeError, ValueError):
        return ""
    if year <= 0:
        return ""
    return f"{((year - 1) // 100) + 1}世纪"


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_bytes(url: str, retries: int = 3) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except Exception:
            if attempt < retries:
                time.sleep(2 * attempt)
    raise RuntimeError("image failed")


def scan_candidates(limit: int) -> list[dict]:
    print(f"扫描 {CSV_PATH.name} …")
    cands = []
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if len(cands) >= limit:
                break
            if (row.get("Is Public Domain") or "").strip().lower() != "true":
                continue
            if "china" not in (row.get("Culture") or "").lower():
                continue
            block = " ".join(
                (row.get(k) or "") for k in ("Title", "Object Name", "Classification", "Medium", "Tags")
            ).lower()
            if any(t in block for t in EXCLUDE_TERMS):
                continue
            carrier = detect(CARRIER_MAP, block)
            if not carrier:
                continue
            cands.append({
                "id": (row.get("Object ID") or "").strip(),
                "title": row.get("Title") or "",
                "object_name": row.get("Object Name") or "",
                "culture": row.get("Culture") or "",
                "period": row.get("Period") or "",
                "dynasty": row.get("Dynasty") or "",
                "date_text": row.get("Object Date") or "",
                "century": century_of(row.get("Object Begin Date") or ""),
                "medium": row.get("Medium") or "",
                "classification": row.get("Classification") or "",
                "dimensions": row.get("Dimensions") or "",
                "link": row.get("Link Resource") or "",
                "tags": row.get("Tags") or "",
                "carrier": carrier,
                "motif_hint": detect(MOTIF_MAP, block),
            })
    print(f"候选命中 {len(cands)} 条")
    return cands


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser()
    parser.add_argument("--max", type=int, default=120, help="保存条数")
    parser.add_argument("--sleep", type=float, default=0.3, help="每个请求间隔")
    parser.add_argument("--workers", type=int, default=4, help="图片下载并发")
    args = parser.parse_args()

    if not CSV_PATH.exists():
        print(f"缺少 {CSV_PATH}，请先下载 MetObjects.csv")
        return

    out = ROOT / "starter_output"
    img_dir = out / "images"
    meta_dir = out / "meta"
    img_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)
    csv_out = out / "met_starter.csv"

    cands = scan_candidates(args.max * 4)[: args.max]
    fields = [
        "source", "source_id", "title", "date_text", "century", "dynasty",
        "carrier", "motif_type", "motif_hint", "description", "image_urls",
        "local_images", "license", "source_url", "annotator", "notes",
    ]
    rows = []

    def process(item: dict) -> dict | None:
        try:
            d = get_json(API + item["id"])
        except Exception as exc:  # noqa: BLE001
            print(f"  详情失败 {item['id']}：{exc}")
            return None
        urls = [d.get("primaryImage")] + (d.get("additionalImages") or [])
        urls = [u for u in urls if u][:3]
        if not urls:
            return None
        (meta_dir / f"{item['id']}.json").write_text(
            json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        local = []
        for i, url in enumerate(urls):
            suffix = pathlib.Path(urllib.parse.urlparse(url).path).suffix or ".jpg"
            dest = img_dir / item["id"] / f"{i:02d}{suffix}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                if not dest.exists():
                    dest.write_bytes(get_bytes(url))
                local.append(dest.relative_to(ROOT).as_posix())
            except Exception as exc:  # noqa: BLE001
                print(f"  图片失败 {item['id']}：{exc}")
            time.sleep(args.sleep)
        tags = " | ".join(t.get("term", "") for t in (d.get("tags") or []))
        description = "；".join(x for x in [
            d.get("objectName") or item["object_name"],
            item["medium"],
            item["dimensions"],
            item["period"] or item["dynasty"],
            tags,
        ] if x)[:150]
        return {
            "source": "met",
            "source_id": item["id"],
            "title": d.get("title") or item["title"],
            "date_text": d.get("objectDate") or item["date_text"],
            "century": item["century"],
            "dynasty": d.get("dynasty") or item["dynasty"] or d.get("period") or item["period"],
            "carrier": item["carrier"],
            "motif_type": item["motif_hint"] or "待标注",
            "motif_hint": item["motif_hint"],
            "description": description,
            "image_urls": " | ".join(urls),
            "local_images": " | ".join(local),
            "license": "CC0 (Met Open Access)",
            "source_url": d.get("objectURL") or item["link"],
            "annotator": "auto",
            "notes": "motif_type 为自动提示，需人工复核",
        }

    print(f"开始处理 {len(cands)} 条（并发 {args.workers}）…")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(process, c): c for c in cands}
        for fut in as_completed(futures):
            row = fut.result()
            if row:
                rows.append(row)
                print(f"[{len(rows)}] {row['title']}（{row['carrier']}）")

    rows.sort(key=lambda r: int(r["source_id"]))
    with csv_out.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    # 简易图册
    cards = []
    for r in rows:
        first = (r["local_images"] or "").split(" | ")[0]
        img = ""
        if first:
            rel = pathlib.PurePosixPath(first)
            if rel.parts and rel.parts[0] == "starter_output":
                rel = pathlib.PurePosixPath(*rel.parts[1:])
            src = urllib.parse.quote(rel.as_posix())
            img = f'<a href="{src}" target="_blank"><img src="{src}"></a>'
        cards.append(
            f'<article>{img}<h3>{html.escape(r["title"])}</h3>'
            f'<p>{html.escape(r["dynasty"])} · {html.escape(r["carrier"])} · '
            f'{html.escape(r["motif_type"])}</p>'
            f'<p><a href="{html.escape(r["source_url"])}" target="_blank">Met 原页面</a></p></article>'
        )
    viewer = out / "viewer.html"
    viewer.write_text(
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<style>body{font-family:'Microsoft YaHei';background:#f7f3ea;margin:20px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}"
        "article{background:#fff;padding:10px;border-radius:8px}img{width:100%;height:200px;object-fit:contain}</style>"
        f"</head><body><h1>Met 起步数据集（{len(rows)} 条）</h1><div class='grid'>"
        + "".join(cards) + "</div></body></html>",
        encoding="utf-8",
    )

    print(f"\n完成：{len(rows)} 条\nCSV：{csv_out}\n图片：{img_dir}\n图册：{viewer}")


if __name__ == "__main__":
    main()
