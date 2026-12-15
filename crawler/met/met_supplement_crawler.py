#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 Met 开放数据中补充采集低样本类别（云纹/缠枝卷草/文字/凤纹/几何纹）。"""

import argparse
import collections
import csv
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

PROJECT = pathlib.Path(__file__).resolve().parent.parent.parent
CSV_PATH = PROJECT / "crawler/met/cache/MetObjects.csv"
MASTER = PROJECT / "data_master/all_records_master.csv"
OUT = PROJECT / "crawler/met/supplement_output"
API = "https://collectionapi.metmuseum.org/public/collection/v1/objects/"
UA = "ZhonghuaWenmai-Course/0.1 (educational non-commercial)"

TARGETS = [
    ("云纹", ("cloud", "ruyi cloud", "云")),
    ("缠枝/卷草纹", ("scroll", "vine", "arabesque", "tendril", "foliage", "卷草", "缠枝")),
    ("文字纹", ("longevity", "shou", "fu ", "character", "inscription", "寿", "福", "囍")),
    ("凤纹", ("phoenix", "fenghuang", "凤")),
    ("几何纹", ("geometric", "fret", "meander", "diaper", "wave", "diamond", "菱", "回纹", "锦")),
]
CARRIER_MAP = [
    (("porcelain", "ceramic", "stoneware"), "瓷器"),
    (("bronze", "metalwork", "cloisonne"), "金属器"),
    (("lacquer",), "漆器"),
    (("silk", "textile", "robe", "embroidery", "costume", "garment"), "织物"),
    (("jade",), "玉器"),
    (("rubbing",), "拓片"),
]
EXCLUDE = ("painting", "calligraphy", "album", "handscroll", "hanging scroll", "fan", "seal")


def detect(mapping, text):
    for keys, label in mapping:
        if any(k in text for k in keys):
            return label
    return ""


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_bytes(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser()
    parser.add_argument("--per-class", type=int, default=60)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    existing = set()
    if MASTER.exists():
        for r in csv.DictReader(MASTER.open(encoding="utf-8-sig")):
            if r["source"] == "met":
                existing.add(str(r["source_id"]))

    picked = collections.defaultdict(list)
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if (row.get("Is Public Domain") or "").lower() != "true":
                continue
            if "china" not in (row.get("Culture") or "").lower():
                continue
            oid = (row.get("Object ID") or "").strip()
            if not oid or oid in existing:
                continue
            block = " ".join((row.get(k) or "") for k in
                             ("Title", "Object Name", "Classification", "Medium", "Tags")).lower()
            if any(t in block for t in EXCLUDE):
                continue
            carrier = detect(CARRIER_MAP, block)
            if not carrier:
                continue
            for label, keys in TARGETS:
                if len(picked[label]) >= args.per_class:
                    continue
                if any(k in block for k in keys):
                    item = dict(row)
                    item["_label"] = label
                    item["_carrier"] = carrier
                    picked[label].append(item)
                    break

    items = [x for v in picked.values() for x in v]
    print("候选：", {k: len(v) for k, v in picked.items()}, "合计", len(items))
    img_dir = OUT / "images"
    meta_dir = OUT / "meta"
    img_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)

    def process(item):
        oid = str(item["Object ID"]).strip()
        try:
            d = get_json(API + oid)
        except Exception as exc:  # noqa: BLE001
            print("  meta fail", oid, exc)
            return None
        urls = [d.get("primaryImage")] + (d.get("additionalImages") or [])
        urls = [u for u in urls if u][:2]
        if not urls:
            return None
        (meta_dir / f"{oid}.json").write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        local = []
        for i, url in enumerate(urls):
            suffix = pathlib.Path(urllib.parse.urlparse(url).path).suffix or ".jpg"
            dest = img_dir / oid / f"{i:02d}{suffix}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                if not dest.exists():
                    dest.write_bytes(get_bytes(url))
                local.append(dest.relative_to(PROJECT).as_posix())
            except Exception as exc:  # noqa: BLE001
                print("  img fail", oid, exc)
            time.sleep(0.2)
        return {
            "source": "met", "source_id": oid,
            "title": d.get("title") or item.get("Title") or "",
            "date_text": d.get("objectDate") or item.get("Object Date") or "",
            "century": "", "dynasty": d.get("dynasty") or d.get("period") or "",
            "carrier": item["_carrier"], "motif_type": "", "motif_hint": item["_label"],
            "description": "；".join(x for x in [d.get("objectName") or "", d.get("medium") or "",
                                                  d.get("period") or ""] if x)[:150],
            "image_urls": " | ".join(urls), "local_images": " | ".join(local),
            "license": "CC0 (Met Open Access)", "source_url": d.get("objectURL") or "",
            "annotator": "待复核", "notes": "补充采集：低样本类别",
            "status": "pending", "motif_type_secondary": "", "note": "",
        }

    rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(process, it) for it in items]
        for fut in as_completed(futures):
            r = fut.result()
            if r:
                rows.append(r)
                print(f"[{len(rows)}] {r['motif_hint']} | {r['title'][:50]}")

    fields = ["source", "source_id", "title", "date_text", "century", "dynasty", "carrier",
              "motif_type", "motif_hint", "description", "image_urls", "local_images",
              "license", "source_url", "annotator", "notes", "status",
              "motif_type_secondary", "note"]
    out_csv = OUT / "met_supplement.csv"
    rows.sort(key=lambda r: (r["motif_hint"], r["source_id"]))
    with out_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print("完成：", collections.Counter(r["motif_hint"] for r in rows))
    print("输出：", out_csv)


if __name__ == "__main__":
    main()
