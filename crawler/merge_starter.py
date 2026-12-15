#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并 Met / Cleveland 起步数据，统一路径、去重并生成汇总与图册。"""

import csv
import html
import pathlib
import sys
import urllib.parse
from collections import Counter

PROJECT = pathlib.Path(__file__).resolve().parent.parent
SOURCES = [
    (PROJECT / "crawler/met/starter_output/met_starter.csv", "crawler/met/"),
    (PROJECT / "crawler/open_museum/starter_cleveland/cleveland_starter.csv", "crawler/"),
]
OUT = PROJECT / "data_starter"
FIELDS = [
    "source", "source_id", "title", "date_text", "century", "dynasty",
    "carrier", "motif_type", "motif_hint", "description", "image_urls",
    "local_images", "license", "source_url", "annotator", "notes",
]


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    OUT.mkdir(parents=True, exist_ok=True)

    rows = []
    for csv_path, prefix in SOURCES:
        if not csv_path.exists():
            print(f"跳过缺失文件：{csv_path}")
            continue
        with csv_path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                images = []
                for p in (row.get("local_images") or "").split(" | "):
                    p = p.strip()
                    if not p:
                        continue
                    if not p.startswith("crawler/"):
                        p = prefix + p
                    images.append(p)
                row["local_images"] = " | ".join(images)
                rows.append({k: row.get(k, "") for k in FIELDS})

    # 去重（同一来源同一 id）
    dedup = {}
    for row in rows:
        dedup[(row["source"], row["source_id"])] = row
    rows = sorted(dedup.values(), key=lambda r: (r["source"], r["source_id"]))

    all_csv = OUT / "all_records.csv"
    with all_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    motif_rows = [r for r in rows if r["motif_hint"]]
    motif_csv = OUT / "motif_seed.csv"
    with motif_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(motif_rows)

    source_count = Counter(r["source"] for r in rows)
    carrier_count = Counter(r["carrier"] or "未知" for r in rows)
    motif_count = Counter(r["motif_type"] or "待标注" for r in rows)
    year_count = sum(1 for r in rows if r["century"] or r["date_text"])

    summary = [
        "# 起步数据集汇总",
        "",
        f"- 总记录：{len(rows)}",
        f"- 来源分布：" + "、".join(f"{k} {v}" for k, v in source_count.items()),
        f"- 载体分布：" + "、".join(f"{k} {v}" for k, v in carrier_count.most_common()),
        f"- 纹样类型分布：" + "、".join(f"{k} {v}" for k, v in motif_count.most_common()),
        f"- 有年代信息：{year_count} 条",
        f"- 自动识别到纹样提示的子集：{len(motif_rows)} 条（motif_seed.csv）",
        "",
        "> `motif_type` 为自动提示，需人工复核后才能用于训练。",
    ]

    # 图册
    cards = []
    for r in rows:
        first = (r["local_images"] or "").split(" | ")[0].strip()
        if not first:
            continue
        rel = pathlib.PurePosixPath("..") / pathlib.PurePosixPath(first)
        src = urllib.parse.quote(rel.as_posix())
        cards.append(
            f'<article><a href="{src}" target="_blank"><img loading="lazy" src="{src}"></a>'
            f'<h3>{html.escape(r["title"])}</h3>'
            f'<p>{html.escape(r["dynasty"] or r["date_text"])} · {html.escape(r["carrier"])} · '
            f'{html.escape(r["motif_type"])}</p>'
            f'<p><a href="{html.escape(r["source_url"])}" target="_blank">{html.escape(r["source"])}</a></p></article>'
        )
    viewer = OUT / "viewer.html"
    viewer.write_text(
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<style>body{font-family:'Microsoft YaHei';background:#f7f3ea;margin:20px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:14px}"
        "article{background:#fff;padding:10px;border-radius:8px}img{width:100%;height:200px;object-fit:contain}"
        "h3{font-size:14px;margin:8px 0}p{font-size:12px;margin:2px 0}</style></head><body>"
        f"<h1>中华纹脉 · 起步数据集（{len(rows)} 条）</h1><div class='grid'>"
        + "".join(cards) + "</div></body></html>",
        encoding="utf-8",
    )

    (OUT / "summary.md").write_text("\n".join(summary), encoding="utf-8")
    print("\n".join(summary))
    print(f"\nCSV：{all_csv}\n纹样子集：{motif_csv}\n图册：{viewer}\n汇总：{OUT / 'summary.md'}")


if __name__ == "__main__":
    main()
