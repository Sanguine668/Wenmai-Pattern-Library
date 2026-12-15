#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cleveland 起步数据：搜索 China + CC0 + 实物载体，并行下载图片。"""

import argparse
import csv
import html
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = pathlib.Path(__file__).resolve().parent / "starter_cleveland"
API = "https://openaccess-api.clevelandart.org/api/artworks/"
UA = "ZhonghuaWenmai-Course/0.1 (educational non-commercial)"

CARRIER_MAP = [
    (("porcelain", "ceramic", "stoneware", "celadon"), "瓷器"),
    (("bronze", "metal", "gilt"), "金属器"),
    (("lacquer",), "漆器"),
    (("silk", "textile", "embroidery", "tapestry", "costume"), "织物"),
    (("jade",), "玉器"),
    (("rubbing",), "拓片"),
]
MOTIF_MAP = [
    (("dragon",), "龙纹"),
    (("phoenix",), "凤纹"),
    (("lotus", "peony", "flower", "floral", "chrysanthemum", "plum"), "花卉纹"),
    (("scroll", "vine", "tendril"), "缠枝/卷草纹"),
    (("cloud",), "云纹"),
    (("geometric", "meander", "fret", "wave"), "几何纹"),
]


def detect(mapping, text: str) -> str:
    for keys, label in mapping:
        if any(k in text for k in keys):
            return label
    return ""


def get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def clean_html(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def collect_candidates(queries: list[str], limit: int) -> list[dict]:
    found: dict[str, dict] = {}
    for q in queries:
        print(f"搜索：{q}")
        for skip in (0, 50, 100):
            if len(found) >= limit:
                break
            params = {"q": q, "has_image": 1, "limit": 50, "skip": skip}
            try:
                data = get_json(API + "?" + urllib.parse.urlencode(params))
            except Exception as exc:  # noqa: BLE001
                print(f"  搜索失败：{exc}")
                break
            for item in data.get("data") or []:
                if len(found) >= limit:
                    break
                sid = str(item.get("id"))
                if sid in found:
                    continue
                if item.get("share_license_status") != "CC0":
                    continue
                if "china" not in str(item.get("culture") or "").lower():
                    continue
                block = " ".join(str(item.get(k) or "") for k in (
                    "title", "type", "technique", "description", "did_you_know",
                    "support_materials", "collection",
                )).lower()
                carrier = detect(CARRIER_MAP, block)
                if not carrier:
                    continue
                item["_carrier"] = carrier
                item["_motif"] = detect(MOTIF_MAP, block)
                found[sid] = item
            time.sleep(0.5)
    return list(found.values())


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser()
    parser.add_argument("--max", type=int, default=60)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    queries = ["jade", "lacquer", "silk", "textile", "bronze", "porcelain", "ceramic"]
    cands = collect_candidates(queries, args.max * 2)[: args.max]
    print(f"候选 {len(cands)} 条，开始并行下载图片")

    img_dir = ROOT / "images"
    meta_dir = ROOT / "meta"
    img_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)

    def process(item: dict) -> dict | None:
        sid = str(item["id"])
        images = item.get("images") or {}
        url = (images.get("print") or images.get("web") or {}).get("url")
        if not url:
            return None
        suffix = pathlib.Path(urllib.parse.urlparse(url).path).suffix or ".jpg"
        dest = img_dir / sid / f"00{suffix}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        local = ""
        try:
            if not dest.exists():
                dest.write_bytes(get_bytes(url))
            local = dest.relative_to(ROOT.parent.parent).as_posix()
        except Exception as exc:  # noqa: BLE001
            print(f"  图片失败 {sid}：{exc}")
        (meta_dir / f"{sid}.json").write_text(
            json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        culture = str(item.get("culture") or "")
        dynasty = ""
        for name in ("Tang", "Song", "Yuan", "Ming", "Qing", "Han", "Zhou", "Shang", "Qin", "Sui"):
            if name.lower() in culture.lower():
                dynasty = name
                break
        description = clean_html(item.get("description") or item.get("did_you_know") or "")
        if not description:
            description = "；".join(x for x in [
                str(item.get("type") or ""), str(item.get("technique") or ""),
                str(item.get("creation_date") or ""),
            ] if x)[:150]
        return {
            "source": "cleveland",
            "source_id": sid,
            "title": item.get("title") or "",
            "date_text": item.get("creation_date") or "",
            "century": "",
            "dynasty": dynasty,
            "carrier": item["_carrier"],
            "motif_type": item["_motif"] or "待标注",
            "motif_hint": item["_motif"],
            "description": description[:150],
            "image_urls": url,
            "local_images": local,
            "license": "CC0 (Cleveland Open Access)",
            "source_url": item.get("url") or "",
            "annotator": "auto",
            "notes": "motif_type 为自动提示，需人工复核",
        }

    rows = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(process, c) for c in cands]
        for fut in as_completed(futures):
            row = fut.result()
            if row:
                rows.append(row)
                print(f"[{len(rows)}] {row['title']}（{row['carrier']}）")

    csv_path = ROOT / "cleveland_starter.csv"
    fields = [
        "source", "source_id", "title", "date_text", "century", "dynasty",
        "carrier", "motif_type", "motif_hint", "description", "image_urls",
        "local_images", "license", "source_url", "annotator", "notes",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n完成：{len(rows)} 条\nCSV：{csv_path}\n图片：{img_dir}")


if __name__ == "__main__":
    main()
