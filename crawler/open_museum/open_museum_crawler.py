#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
海外开放馆藏爬虫（Cleveland Museum of Art / Art Institute of Chicago）

两个源都无需 API Key，均提供 CC0 / 公有领域图片与结构化元数据。
组员可一人跑一个源，输出统一格式，最后合并入库。

用法示例：
python open_museum_crawler.py --source artic --query "porcelain" --max 50
python open_museum_crawler.py --source cleveland --query "porcelain" --terms pattern --max 50
"""

import argparse
import csv
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
USER_AGENT = "ZhonghuaWenmai-Course/0.1 (educational non-commercial)"


def get_json(url: str, retries: int = 3) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"  请求失败（{attempt}/{retries}）：{exc}")
            if attempt < retries:
                time.sleep(3 * attempt)
    raise RuntimeError(f"请求连续失败：{url}")


def get_bytes(url: str, retries: int = 3) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            print(f"  图片下载失败（{attempt}/{retries}）：{exc}")
            if attempt < retries:
                time.sleep(2 * attempt)
    raise RuntimeError(f"图片连续失败：{url}")


def text_of(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return " | ".join(text_of(v) for v in value)
    if isinstance(value, dict):
        return " | ".join(text_of(v) for v in value.values())
    return str(value)


def matches(item: dict, culture_text: str, culture: str,
            terms: list[str], carriers: list[str]) -> bool:
    block = text_of(item).lower()
    if culture and culture.lower() not in culture_text.lower():
        return False
    if not all(t.lower() in block for t in terms):
        return False
    if carriers and not any(c.lower() in block for c in carriers):
        return False
    return True


# ---------------- Cleveland Museum of Art ----------------

def search_cleveland(query: str, culture: str, terms: list[str], carriers: list[str],
                     max_items: int, sleep: float):
    base = "https://openaccess-api.clevelandart.org/api/artworks/"
    skip = 0
    kept = 0
    while kept < max_items and skip < 2000:
        params = {"q": query, "has_image": 1, "limit": 50, "skip": skip}
        data = get_json(base + "?" + urllib.parse.urlencode(params))
        rows = data.get("data") or []
        if not rows:
            break
        for item in rows:
            if kept >= max_items:
                break
            if item.get("share_license_status") != "CC0":
                continue
            culture_text = text_of(item.get("culture"))
            if not matches(item, culture_text, culture, terms, carriers):
                continue
            images = item.get("images") or {}
            urls = []
            for key in ("print", "web", "full"):
                url = (images.get(key) or {}).get("url")
                if url:
                    urls.append(url)
            if not urls:
                continue
            yield item["id"], item, urls
            kept += 1
        skip += 50
        time.sleep(sleep)


# ---------------- Art Institute of Chicago ----------------

FIELDS = (
    "id,title,image_id,is_public_domain,department_title,classification_title,"
    "medium_display,date_display,place_of_origin,term_titles,description"
)


def search_artic(query: str, culture: str, terms: list[str], carriers: list[str],
                 max_items: int, sleep: float):
    base = "https://api.artic.edu/api/v1/artworks/search"
    page = 1
    kept = 0
    while kept < max_items and page <= 40:
        params = {"q": query, "page": page, "limit": 50, "fields": FIELDS}
        data = get_json(base + "?" + urllib.parse.urlencode(params))
        rows = data.get("data") or []
        if not rows:
            break
        for item in rows:
            if kept >= max_items:
                break
            if not item.get("is_public_domain") or not item.get("image_id"):
                continue
            culture_text = text_of(item.get("place_of_origin"))
            if not matches(item, culture_text, culture, terms, carriers):
                continue
            iiif = f"https://www.artic.edu/iiif/2/{item['image_id']}/full/1686,/0/default.jpg"
            yield item["id"], item, [iiif]
            kept += 1
        pagination = data.get("pagination") or {}
        if page >= (pagination.get("total_pages") or 1):
            break
        page += 1
        time.sleep(sleep)


SOURCES = {
    "cleveland": {
        "search": search_cleveland,
        "culture": lambda item: text_of(item.get("culture")),
        "title": lambda item: text_of(item.get("title")),
        "date": lambda item: text_of(item.get("creation_date")),
        "type": lambda item: text_of(item.get("type")),
        "medium": lambda item: text_of(item.get("technique")) or text_of(item.get("support_materials")),
        "desc": lambda item: text_of(item.get("description")) or text_of(item.get("did_you_know")),
        "url": lambda item: text_of(item.get("url")),
        "license": "CC0",
    },
    "artic": {
        "search": search_artic,
        "culture": lambda item: text_of(item.get("place_of_origin")),
        "title": lambda item: text_of(item.get("title")),
        "date": lambda item: text_of(item.get("date_display")),
        "type": lambda item: text_of(item.get("classification_title")),
        "medium": lambda item: text_of(item.get("medium_display")),
        "desc": lambda item: text_of(item.get("term_titles")) or text_of(item.get("description")),
        "url": lambda item: f"https://www.artic.edu/artworks/{item.get('id')}",
        "license": "CC0 (public domain)",
    },
}


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="海外开放馆藏爬虫（CC0）")
    parser.add_argument("--source", required=True, choices=sorted(SOURCES))
    parser.add_argument("--query", required=True, help="搜索关键词，如 porcelain、textile")
    parser.add_argument("--max", type=int, default=50, help="最多保存多少件")
    parser.add_argument("--culture", default="china", help="地域限制词，留空表示不限")
    parser.add_argument("--terms", default="", help="必须出现的词，空格分隔，如 pattern")
    parser.add_argument(
        "--types",
        default="porcelain,ceramic,stoneware,textile,silk,robe,lacquer,bronze,metalwork,jade,glass,rubbing",
        help="实物载体类型过滤（逗号分隔），留空表示不限",
    )
    parser.add_argument("--out", default="", help="输出目录，默认 output/{source}")
    parser.add_argument("--sleep", type=float, default=1.2, help="请求间隔秒数")
    args = parser.parse_args()

    cfg = SOURCES[args.source]
    out_dir = pathlib.Path(args.out) if args.out else ROOT / "output" / args.source
    img_base = out_dir / "images"
    meta_dir = out_dir / "meta"
    img_base.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "records.csv"
    terms = [t for t in args.terms.split() if t]
    carriers = [t.strip() for t in args.types.split(",") if t.strip()]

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

    print(f"源：{args.source}；关键词：{args.query}；地域：{args.culture}；"
          f"必须包含：{terms or '无'}；实物载体：{carriers or '不限'}；上限：{args.max}")
    saved = 0
    try:
        try:
            for source_id, item, urls in cfg["search"](
                args.query, args.culture, terms, carriers, args.max, args.sleep
            ):
                try:
                    sid = str(source_id)
                    (meta_dir / f"{sid}.json").write_text(
                        json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                    local_images = []
                    for i, url in enumerate(urls[:1]):  # 默认每件只下 1 张主图
                        suffix = pathlib.Path(urllib.parse.urlparse(url).path).suffix or ".jpg"
                        dest = img_base / sid / f"{i:02d}{suffix}"
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        if dest.exists() or _try_download(url, dest):
                            local_images.append(dest.relative_to(ROOT).as_posix())
                        time.sleep(args.sleep)
                    writer.writerow({
                        "source": args.source,
                        "source_id": sid,
                        "title": cfg["title"](item),
                        "culture": cfg["culture"](item),
                        "date": cfg["date"](item),
                        "artifact_type": cfg["type"](item),
                        "medium": cfg["medium"](item),
                        "description_or_tags": cfg["desc"](item),
                        "image_urls": " | ".join(urls),
                        "local_images": " | ".join(local_images),
                        "license": cfg["license"],
                        "source_url": cfg["url"](item),
                        "crawled_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    })
                    saved += 1
                    print(f"[{saved}] {cfg['title'](item)}")
                except Exception as exc:  # noqa: BLE001
                    print(f"  单件处理失败，跳过：{exc}")
        except Exception as exc:  # noqa: BLE001
            print(f"搜索阶段失败（可能是网络/接口波动）：{exc}")
    finally:
        csv_file.close()
    print(f"\n完成：{saved} 件\n元数据：{meta_dir}\n图片：{img_base}\n汇总：{csv_path}")


def _try_download(url: str, dest: pathlib.Path) -> bool:
    try:
        dest.write_bytes(get_bytes(url))
        return True
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    main()
