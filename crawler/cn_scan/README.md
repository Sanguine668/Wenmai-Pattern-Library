# 国内古籍图录爬虫（书格等静态图集页）

## 适用与不适用

- 适用：书格（shuge.org）图录文章页这类“一个页面里放多张高清扫描图”的静态页面；
- 不适用：故宫数字文物库等禁止系统抓取的站点；AI 生成纹样站；需要登录/付费的素材站。

## 用法

1. 把图录文章页地址一行一个写进 `pages.txt`，例如：

```text
https://www.shuge.org/xxx/
https://www.shuge.org/yyy/
```

2. 运行：

```bash
python cn_scan_crawler.py
```

3. 输出：

- `cn_scan_output/pages/{页面标识}/001.jpg...`：页面内的高清图；
- `cn_scan_output/records.csv`：页面地址、标题、图片地址、本地路径、大小、状态。

## 礼貌抓取参数

- `PAGE_DELAY = 10.0`：每页抓完等待 10 秒（书格 robots 明确要求 Crawl-delay: 10）；
- `IMAGE_DELAY = 1.0`：页面内图片间隔 1 秒；
- `MIN_BYTES = 20000`：小于该值的图视为图标丢弃；
- 不要并发运行多个实例；书格 `/dl/`、搜索页、后台路径按 robots 禁止抓取。

## 合规提醒

- 只抓公有领域古籍影像，保留 `page_title / page_url` 作为出处；
- 抓取结果仅用于课程非商业研究，不要把整个站点的图片打包公开分发；
- 抓到后仍需人工挑选含纹样的整页图，并裁剪纹样区域用于分类训练。
