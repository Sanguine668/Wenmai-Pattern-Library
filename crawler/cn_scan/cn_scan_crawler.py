#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
国内古籍图录/文章图集页图片爬虫（书格等静态图集页适用）

用途：抓取公有领域古籍扫描中的器物图、纹样图，保存整页高清图与来源记录。
注意：只抓允许抓取的站点；默认页面间隔 10 秒（尊重书格 robots 的 Crawl-delay）。

用法：
1. 把图录文章页 URL 一行一个写进 pages.txt；
2. python cn_scan_crawler.py
输出：cn_scan_output/pages/{页面标识}/ 下的图片 + cn_scan_output/records.csv
"""

import csv
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

# ================= 可修改参数 =================

PAGE_DELAY = 10.0     # 每抓完一个页面后的等待秒数（书格 robots 要求 10 秒）
IMAGE_DELAY = 1.0     # 页面内每张图片之间的等待秒数
MIN_BYTES = 20_000    # 小于该字节数的图片视为图标/加载图，丢弃
USER_AGENT = "ZhonghuaWenmai-Course/0.1 (educational non-commercial)"

# ================= 以下一般不用改 =================

ROOT = pathlib.Path(__file__).resolve().parent
PAGES_FILE = ROOT / "pages.txt"
OUT_DIR = ROOT / "cn_scan_output"
PAGE_DIR = OUT_DIR / "pages"
CSV_FILE = OUT_DIR / "records.csv"
PAGE_DIR.mkdir(parents=True, exist_ok=True)

IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
EXCLUDE_HINTS = ("logo", "icon", "avatar", "favicon", "spacer", "banner", "qr", "loading")

IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)
SRC_RE = re.compile(
    r'(?:data-src|data-original|data-lazy-src|data-actualsrc|src)\s*=\s*["\']([^"\']+)["\']',
    re.I,
)
SRCSET_RE = re.compile(r'srcset\s*=\s*["\']([^"\']+)["\']', re.I)
A_HREF_RE = re.compile(
    r'<a\b[^>]*href\s*=\s*["\']([^"\']+\.(?:jpe?g|png|webp|gif))["\']', re.I
)
OG_IMAGE_RE = re.compile(
    r'<meta[^>]+property\s*=\s*["\']og:image["\'][^>]+content\s*=\s*["\']([^"\']+)["\']',
    re.I,
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def fetch(url: str, retries: int = 3) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            print(f"  请求失败（{attempt}/{retries}）：{url}\n    {exc}")
            if attempt < retries:
                time.sleep(5 * attempt)
    raise RuntimeError(f"请求连续失败：{url}")


def decode(raw: bytes) -> str:
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def page_slug(url: str) -> str:
    path = urllib.parse.urlparse(url).path.rstrip("/")
    name = path.split("/")[-1] or "index"
    return re.sub(r"[^0-9A-Za-z_-]+", "_", name)[:60] or "page"


def extract_image_urls(doc: str, base_url: str) -> list[str]:
    urls: list[str] = []

    for tag in IMG_TAG_RE.findall(doc):
        m = SRC_RE.search(tag)
        if m:
            urls.append(m.group(1))
        ms = SRCSET_RE.search(tag)
        if ms:
            first = ms.group(1).split(",")[0].strip().split(" ")[0]
            if first:
                urls.append(first)

    urls.extend(A_HREF_RE.findall(doc))
    urls.extend(OG_IMAGE_RE.findall(doc))

    result: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        if not raw or raw.startswith("data:"):
            continue
        url = urllib.parse.urljoin(base_url, raw.strip())
        lower = url.lower()
        if not lower.split("?")[0].endswith(IMG_EXT):
            continue
        if any(hint in lower for hint in EXCLUDE_HINTS):
            continue
        if url not in seen:
            result.append(url)
            seen.add(url)
    return result


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if not PAGES_FILE.exists():
        print(f"没有找到 {PAGES_FILE}，请把图集页 URL 一行一个写进去。")
        return
    pages = [
        line.strip()
        for line in PAGES_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and line.strip().startswith("http")
    ]
    if not pages:
        print("pages.txt 里没有有效 URL。")
        return

    need_header = not CSV_FILE.exists()
    csv_file = CSV_FILE.open("a", encoding="utf-8-sig", newline="")
    writer = csv.DictWriter(
        csv_file,
        fieldnames=["page_url", "page_title", "image_url", "local_path", "bytes", "status"],
    )
    if need_header:
        writer.writeheader()

    print(f"共 {len(pages)} 个页面，页面间隔 {PAGE_DELAY}s，图片间隔 {IMAGE_DELAY}s")
    try:
        for idx, page_url in enumerate(pages, 1):
            print(f"\n[{idx}/{len(pages)}] {page_url}")
            try:
                doc = decode(fetch(page_url))
            except Exception as exc:  # noqa: BLE001
                print(f"  页面抓取失败：{exc}")
                writer.writerow({"page_url": page_url, "status": "page_failed"})
                time.sleep(PAGE_DELAY)
                continue

            title_match = TITLE_RE.search(doc)
            title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else ""
            slug = page_slug(page_url)
            img_urls = extract_image_urls(doc, page_url)
            print(f"  标题：{title}\n  候选图片：{len(img_urls)} 张")

            for i, img_url in enumerate(img_urls, 1):
                ext = pathlib.Path(urllib.parse.urlparse(img_url).path).suffix.lower() or ".jpg"
                dest = PAGE_DIR / slug / f"{i:03d}{ext}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                status = "ok"
                size = 0
                try:
                    raw = fetch(img_url)
                    size = len(raw)
                    if size < MIN_BYTES:
                        status = "too_small"
                    else:
                        dest.write_bytes(raw)
                except Exception as exc:  # noqa: BLE001
                    status = f"failed:{exc}"
                    print(f"    图片失败：{img_url}\n      {exc}")

                writer.writerow({
                    "page_url": page_url,
                    "page_title": title,
                    "image_url": img_url,
                    "local_path": dest.relative_to(ROOT).as_posix() if status == "ok" else "",
                    "bytes": size,
                    "status": status,
                })
                time.sleep(IMAGE_DELAY)
            time.sleep(PAGE_DELAY)
    finally:
        csv_file.close()

    print(f"\n完成。图片目录：{PAGE_DIR}")
    print(f"记录表：{CSV_FILE}")


if __name__ == "__main__":
    main()
