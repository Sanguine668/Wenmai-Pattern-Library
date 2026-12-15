#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Wikimedia Commons 图片采集脚本（真实博物馆器物照片/拓片，逐文件授权）

用法：
python commons_crawler.py --query "Chinese porcelain dragon" --max 50
python commons_crawler.py --query "Chinese rubbing bronze" --max 30

输出：output/commons/meta/{pageid}.json、output/commons/images/{pageid}/00.jpg、output/commons/records.csv
"""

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

ROOT = pathlib.Path(__file__).resolve().parent
API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "ZhonghuaWenmai-Course/0.1 (educational non-commercial)"


def api(params: dict) -> dict:
    params = {**params, "format": "json"}
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"  请求失败（{attempt}/3）：{exc}")
            time.sleep(3 * attempt)
    raise RuntimeError(f"请求连续失败：{url}")


def download(url: str, dest: pathlib.Path) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            dest.write_bytes(resp.read())
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"  图片下载失败：{exc}")
        return False


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def search_titles(query: str, offset: int, limit: int) -> list[str]:
    data = api({
        "action": "query",
        "list": "search",
        "srsearch": query + " filetype:bitmap",
        "srnamespace": 6,
        "srlimit": limit,
        "sroffset": offset,
    })
    return [item["title"] for item in (data.get("query", {}).get("search") or [])]


def image_info(titles: list[str]) -> list[dict]:
    data = api({
        "action": "query",
        "titles": "|".join(titles),
        "prop": "imageinfo",
        "iiprop": "url|size|extmetadata",
        "iiurlwidth": 1600,
    })
    return list((data.get("query", {}).get("pages") or {}).values())


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Wikimedia Commons 采集脚本")
    parser.add_argument("--query", required=True, help="检索词，如 Chinese porcelain dragon")
    parser.add_argument("--max", type=int, default=50, help="最多保存多少张")
    parser.add_argument("--min-width", type=int, default=800, help="最小图片宽度")
    parser.add_argument("--sleep", type=float, default=1.0, help="请求间隔秒数")
    parser.add_argument("--out", default="", help="输出目录，默认 output/commons")
    args = parser.parse_args()

    out_dir = pathlib.Path(args.out) if args.out else ROOT / "output" / "commons"
    meta_dir = out_dir / "meta"
    img_dir = out_dir / "images"
    meta_dir.mkdir(parents=True, exist_ok=True)
    img_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "records.csv"

    need_header = not csv_path.exists()
    csv_file = csv_path.open("a", encoding="utf-8-sig", newline="")
    writer = csv.DictWriter(
        csv_file,
        fieldnames=[
            "source", "source_id", "title", "culture", "date", "artifact_type",
            "medium", "description_or_tags", "image_urls", "local_images",
            "license", "source_url", "crawled_at",
        ],
    )
    if need_header:
        writer.writeheader()

    print(f"检索：{args.query}；上限：{args.max}；最小宽度：{args.min_width}")
    saved = 0
    offset = 0
    try:
        while saved < args.max and offset < 1000:
            titles = search_titles(args.query, offset, 50)
            if not titles:
                break
            for page in image_info(titles):
                if saved >= args.max:
                    break
                info = (page.get("imageinfo") or [{}])[0]
                width = info.get("width") or 0
                if width < args.min_width:
                    continue
                meta = info.get("extmetadata") or {}
                license_name = clean((meta.get("LicenseShortName") or {}).get("value", ""))
                artist = clean((meta.get("Artist") or {}).get("value", ""))
                description = clean((meta.get("ImageDescription") or {}).get("value", ""))
                date = clean((meta.get("DateTimeOriginal") or {}).get("value", ""))
                categories = clean((meta.get("Categories") or {}).get("value", ""))
                img_url = info.get("thumburl") or info.get("url")
                if not img_url:
                    continue

                page_id = str(page.get("pageid"))
                title = clean(page.get("title", "")).replace("File:", "")
                (meta_dir / f"{page_id}.json").write_text(
                    json.dumps(page, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                suffix = pathlib.Path(urllib.parse.urlparse(img_url).path).suffix or ".jpg"
                dest = img_dir / page_id / f"00{suffix}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                local = ""
                if not dest.exists() and download(img_url, dest):
                    local = dest.relative_to(ROOT).as_posix()
                elif dest.exists():
                    local = dest.relative_to(ROOT).as_posix()

                writer.writerow({
                    "source": "commons",
                    "source_id": page_id,
                    "title": title,
                    "culture": "",
                    "date": date,
                    "artifact_type": categories,
                    "medium": "",
                    "description_or_tags": (description + " | " + categories).strip(" |"),
                    "image_urls": img_url,
                    "local_images": local,
                    "license": license_name,
                    "source_url": "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(page.get("title", "")),
                    "crawled_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
                saved += 1
                print(f"[{saved}] {title}（{license_name}）")
                time.sleep(args.sleep)
            offset += 50
            time.sleep(args.sleep)
    finally:
        csv_file.close()

    print(f"\n完成：{saved} 张\n元数据：{meta_dir}\n图片：{img_dir}\n汇总：{csv_path}")


if __name__ == "__main__":
    main()
