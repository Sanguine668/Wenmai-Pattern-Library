# 主数据集合并统计

- 唯一记录：1346 条（有本地图片 1171 条）
- 来源分布：met 595、cleveland 359、commons 244、artic 100、dunhuang 48
- 状态分布：pending 828、confirmed 319、no_image 101、discarded 98
- 已确认标签分布：其他 117、花卉纹 64、龙纹 49、缠枝/卷草纹 27、凤纹 27、几何纹 17、云纹 10、文字纹 3、花卉纹/缠枝卷草纹 2、缠枝卷草纹 1、龙纹/花卉纹 1、龙纹/凤纹 1
- 待处理/无图复核：929 条（review_queue.csv）

> 数据来源：我方起步集、罗云祥 Cleveland/ArtIC、欧阳宇康 Met；按 (source, source_id) 去重。
> status=pending 表示标签未人工确认；no_image 表示暂无本地图片。