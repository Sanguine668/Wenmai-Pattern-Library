# 中华纹脉 · 起步数据集说明

## 内容

- `all_records.csv`：180 条真实文物记录，统一字段，含图片路径；
- `motif_seed.csv`：自动识别到纹样主题提示的子集，适合优先做人工复核与训练；
- `viewer.html`：浏览器双击即可逐条看图看图；
- `summary.md`：来源、载体、纹样类型分布统计。

图片实际存放在各采集脚本的输出目录（`crawler/met/starter_output/images/`、`crawler/open_museum/starter_cleveland/images/`），CSV 中的 `local_images` 记录的是相对项目根目录的路径，不要单独移动图片。

## 数据情况（2026-09-24）

- 记录数：180（Met 120、Cleveland 60）；
- 图片：322 张，总计约 487MB，路径校验无缺失；
- 授权：全部为 CC0 开放馆藏数据；
- 载体分布：玉器 73、织物 29、瓷器 28、漆器 26、金属器 22、其他器物 2；
- 纹样类型：自动提示 66 条（龙纹 28、花卉纹 27、缠枝/卷草纹 6、云纹 2、凤纹 2、几何纹 1），其余 114 条待人工标注。

## 下一步

1. 用 `viewer.html` 逐条复核 `motif_type`，把"待标注"改成 8 类之一；
2. 对整器照做纹样区域裁剪，形成分类训练集；
3. 把 `all_records.csv` 导入 MySQL 的 `raw_resource` 暂存表，再清洗到 `pattern` / `pattern_tag`；
4. 继续按分工补量：Met/Cleveland 换关键词、Commons、数字敦煌授权素材。

## 注意

- `motif_type` 目前是自动提示，**不能直接当训练标签**；
- 数据仅供课程非商业研究，保留 `source_url` 与 `license` 字段；
- 若要扩容，优先增加花卉、云纹、几何、文字等样本较少的类别，避免继续堆玉器。
