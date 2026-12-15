#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Met 批量起步数据采集：自动发现 China + 实物载体的 CC0 文物

用法：
python met_bulk_crawler.py --max 60 --sleep 0.8

输出：starter_output/met_starter.csv、images/{id}/00.jpg、meta/{id}.json、viewer.html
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

ROOT = pathlib.Path(__file__).resolve().parent
BASE = "https://collectionapi.metmuseum.org/public/collection/v1"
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
    (("lotus", "peony", "flower", "floral", "chrysanthemum", "plum blossom"), "花卉纹"),
    (("scroll", "vine", "tendril"), "缠枝/卷草纹"),
    (("cloud",), "云纹"),
    (("geometric", "meander", "diaper", "fret", "wave"), "几何纹"),
    (("longevity", "shou", "fu", "character"), "文字纹"),
]


def get_json(url: str, retries: int = 3) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"  请求失败（{attempt}/{retries}）：{exc}")
            time.sleep(2 * attempt)
    raise RuntimeError(f"请求失败：{url}")


def get_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def detect(mapping, text_block: str) -> str:
    for keys, label in mapping:
        if any(k in text_block for k in keys):
            return label
    return ""


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Met 批量起步数据采集")
    parser.add_argument("--max", type=int, default=60, help="目标保存条数")
    parser.add_argument("--sleep", type=float, default=0.8, help="请求间隔秒数")
    parser.add_argument("--scan-limit", type=int, default=3000, help="最多扫描多少件候选")
    args = parser.parse_args()

    out = ROOT / "starter_output"
    img_dir = out / "images"
    meta_dir = out / "meta"
    img_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out / "met_starter.csv"

    print("获取 Met 亚洲艺术候选 ID …")
    ids = get_json(f"{BASE}/objects?departmentIds=6&hasImages=true").get("objectIDs") or []
    print(f"候选 {len(ids)} 件，开始扫描，目标 {args.max} 件")

    fields = [
        "source", "source_id", "title", "date_text", "century", "dynasty",
        "carrier", "motif_type", "motif_hint", "description", "image_urls",
        "local_images", "license", "source_url", "annotator", "notes",
    ]
    csv_file = csv_path.open("w", encoding="utf-8-sig", newline="")
    writer = csv.DictWriter(csv_file, fieldnames=fields)
    writer.writeheader()

    saved = 0
    scanned = 0
    try:
        for oid in ids:
            if saved >= args.max or scanned >= args.scan_limit:
                break
            scanned += 1
            try:
                d = get_json(f"{BASE}/objects/{oid}")
            except Exception:
                continue
            culture = str(d.get("culture") or "")
            if "china" not in culture.lower():
                time.sleep(args.sleep)
                continue
            if not d.get("isPublicDomain") or not d.get("primaryImage"):
                time.sleep(args.sleep)
                continue

            text_block = " ".join(str(d.get(k) or "") for k in (
                "title", "objectName", "classification", "medium", "department",
            )).lower()
            text_block += " " + " ".join(t.get("term", "") for t in (d.get("tags") or [])).lower()
            if any(t in text_block for t in EXCLUDE_TERMS):
                time.sleep(args.sleep)
                continue
            carrier = detect(CARRIER_MAP, text_block)
            if not carrier:
                time.sleep(args.sleep)
                continue

            motif_hint = detect(MOTIF_MAP, text_block)
            (meta_dir / f"{oid}.json").write_text(
                json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            urls = [d.get("primaryImage")] + (d.get("additionalImages") or [])
            urls = [u for u in urls if u][:3]  # 最多 3 张，控制体积
            local = []
            for i, url in enumerate(urls):
                suffix = pathlib.Path(urllib.parse.urlparse(url).path).suffix or ".jpg"
                dest = img_dir / str(oid) / f"{i:02d}{suffix}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    local.append(dest.relative_to(ROOT).as_posix())
                    continue
                try:
                    dest.write_bytes(get_bytes(url))
                    local.append(dest.relative_to(ROOT).as_posix())
                except Exception as exc:  # noqa: BLE001
                    print(f"  图片失败 {oid}：{exc}")
                time.sleep(args.sleep)

            tags = " | ".join(t.get("term", "") for t in (d.get("tags") or []))
            description = "；".join(x for x in [
                str(d.get("objectName") or ""),
                str(d.get("medium") or ""),
                str(d.get("period") or ""),
                str(d.get("dynasty") or ""),
                tags,
            ] if x)
            writer.writerow({
                "source": "met",
                "source_id": oid,
                "title": d.get("title") or "",
                "date_text": d.get("objectDate") or "",
                "century": "",
                "dynasty": d.get("dynasty") or d.get("period") or "",
                "carrier": carrier,
                "motif_type": motif_hint or "待标注",
                "motif_hint": motif_hint,
                "description": description,
                "image_urls": " | ".join(urls),
                "local_images": " | ".join(local),
                "license": "CC0 (Met Open Access)",
                "source_url": d.get("objectURL") or "",
                "annotator": "auto",
                "notes": "motif_type 为自动提示，需人工复核",
            })
            saved += 1
            print(f"[{saved}] {d.get('title')}（{carrier}{' / ' + motif_hint if motif_hint else ''}）")
            time.sleep(args.sleep)
    finally:
        csv_file.close()

    print(f"\n完成：扫描 {scanned} 件，保存 {saved} 条")
    print(f"CSV：{csv_path}\n图片：{img_dir}\n元数据：{meta_dir}")


if __name__ == "__main__":
    main()
