# 海外开放馆藏爬虫（Cleveland / Art Institute of Chicago）

两个源都无需 API Key，返回 CC0 / 公有领域图片，适合组员一人一个源并行采集。

## 用法

```bash
# 芝加哥艺术博物馆（Art Institute of Chicago）
python open_museum_crawler.py --source artic --query "porcelain" --max 50

# 克利夫兰艺术博物馆（Cleveland Museum of Art），只要实物载体
python open_museum_crawler.py --source cleveland --query "porcelain" --terms pattern --types ceramic,porcelain,textile --max 50
```

常用参数：

- `--query`：检索词，如 `porcelain`、`textile`、`dragon`；
- `--culture china`：只保留包含 china 的记录（默认）；
- `--terms pattern`：要求记录里出现 pattern（可留空）；
- `--types`：只保留实物载体类型（默认 ceramic/porcelain/textile/silk/robe/lacquer/bronze 等），留空表示不限；
- `--max`：最多保存多少件；
- `--out`：输出目录（默认 `output/{source}`）。

`--culture china` 使用各馆的“culture / place_of_origin”字段严格匹配，不会因为材质里出现 "china" 一词而误收；想抓其他地区传 `--culture ""`。

## 输出

- `output/{source}/meta/{id}.json`：该馆的完整原始记录；
- `output/{source}/images/{id}/00.jpg`：主图；
- `output/{source}/records.csv`：与其他成员统一格式的汇总表。

## 注意

- 两个接口偶尔会因网络波动超时，脚本会自动重试；克利夫兰源如持续 DNS 失败，可让该组员换用 ArtIC 或 Commons；
- 每件默认只下载 1 张主图，先保证覆盖面；后续可用 `image_urls` 列补下多角度图；
- 所有记录保留 `license` 与 `source_url`，用于系统详情页展示来源。
