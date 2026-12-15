# 中华纹脉 · ER 图文字描述（照着画即可）

## 一、画法建议

用 draw.io、ProcessOn 或 Visio 画均可，建议从左到右分三栏：

- 左栏（用户与行为）：USER、FAVORITE、BROWSE_LOG、USER_UPLOAD、GENERATION_TASK；
- 中栏（纹样资源）：PATTERN、PATTERN_IMAGE、PATTERN_TAG、PATTERN_COLOR；
- 右栏（标签与知识）：TAG、TRADITIONAL_COLOR、KNOWLEDGE_CHUNK、RAW_RESOURCE。

矩形表示实体，椭圆表示属性（主键加下划线，外键标注 FK），菱形表示联系，连线两端标注 1、N、M。

## 二、实体与属性

1. **USER 用户**：id（PK）、username、password_hash、nickname、avatar、role、status、created_at。
2. **TAG 标签**：id（PK）、parent_id（FK→TAG.id，自关联，实现两级标签）、dimension（motif_type/dynasty/artifact_type/style/theme）、name、description、sort_no。
3. **PATTERN 纹样**：id（PK）、name、main_motif_id（FK→TAG.id）、summary、description、cultural_meaning、source、license、cover_image、status、view_count、favorite_count、created_at、updated_at。
4. **PATTERN_IMAGE 纹样图片**：id（PK）、pattern_id（FK→PATTERN.id）、image_path、caption、width、height、is_cover、created_at。
5. **PATTERN_TAG 纹样-标签关联**：id（PK）、pattern_id（FK→PATTERN.id）、tag_id（FK→TAG.id）、is_primary。（PATTERN 与 TAG 的多对多联系实体）
6. **FAVORITE 收藏**：id（PK）、user_id（FK→USER.id）、pattern_id（FK→PATTERN.id）、created_at；user_id + pattern_id 唯一。（USER 与 PATTERN 的多对多联系实体）
7. **BROWSE_LOG 行为流水**：id（PK）、user_id（FK→USER.id，可空表示游客）、pattern_id（FK→PATTERN.id）、action（view/favorite/search/download）、weight、created_at。
8. **USER_UPLOAD 上传识别**：id（PK）、user_id（FK→USER.id）、image_path、predict_type_id（FK→TAG.id，预测标签）、top3_json、model_version、admin_status、correct_type_id（FK→TAG.id，人工确认标签）、created_at。
9. **GENERATION_TASK 生成任务**：id（PK）、user_id（FK→USER.id）、mode（basic/wallpaper/product）、prompt、params_json、result_path、self_check_json、model、status、created_at。
10. **RAW_RESOURCE 原始资源暂存**：id（PK）、source_site、source_id、source_url（唯一）、title、raw_json、image_url、image_local_path、sha256、license_note、pattern_id（FK→PATTERN.id，可空）、fetched_at、status。
11. **KNOWLEDGE_CHUNK 知识片段**：id（PK）、source_type、source_title、related_pattern_id（FK→PATTERN.id，可空）、section、chunk_text、vector_id、created_at。
12. **TRADITIONAL_COLOR 传统色**：id（PK）、name_cn（唯一）、hex、rgb_json、description、source。
13. **PATTERN_COLOR 纹样配色**：id（PK）、pattern_id（FK→PATTERN.id）、hex、color_ref_id（FK→TRADITIONAL_COLOR.id，可空）、name_cn、rank、ratio、method、created_at。

## 三、联系与基数

| 联系 | 参与实体 | 基数 | 说明 |
|---|---|---|---|
| 收藏 | USER — PATTERN | M:N（经 FAVORITE） | 一个用户收藏多个纹样，一个纹样被多个用户收藏 |
| 浏览 | USER — PATTERN | 1:N / M:N（经 BROWSE_LOG） | 记录每次浏览、搜索、下载行为，含权重与时间 |
| 上传识别 | USER — USER_UPLOAD | 1:N | 一个用户可上传多张图片 |
| 预测标签 | TAG — USER_UPLOAD | 1:N | predict_type_id 指向预测纹样类型 |
| 确认标签 | TAG — USER_UPLOAD | 1:N | correct_type_id 指向人工确认类型 |
| 生成任务 | USER — GENERATION_TASK | 1:N | 一个用户有多个生成任务 |
| 纹样图片 | PATTERN — PATTERN_IMAGE | 1:N | 一个纹样可有多张图片 |
| 纹样标签 | PATTERN — TAG | M:N（经 PATTERN_TAG） | 一个纹样可有多个标签，一个标签可用于多个纹样 |
| 主类型 | TAG — PATTERN | 1:N（main_motif_id） | 每个纹样有一个主纹样类型标签 |
| 标签层级 | TAG — TAG | 1:N（parent_id） | 标签字典自关联，支持大类/细类 |
| 配色 | PATTERN — PATTERN_COLOR | 1:N | 一个纹样有多组主色 |
| 色名匹配 | TRADITIONAL_COLOR — PATTERN_COLOR | 1:N | 提取色匹配到传统色字典，可空 |
| 知识片段 | PATTERN — KNOWLEDGE_CHUNK | 1:N（可空） | 知识片段可关联某个纹样 |
| 原始溯源 | RAW_RESOURCE — PATTERN | N:1（可空） | 清洗后原始记录对应到正式纹样 |

## 四、可直接写进文档的文字描述

系统以 PATTERN（纹样）为核心实体。USER 通过 FAVORITE 与 PATTERN 形成多对多收藏联系，通过 BROWSE_LOG 记录浏览、搜索等行为；USER 还拥有 USER_UPLOAD（上传识别）与 GENERATION_TASK（生成任务）。PATTERN 与 TAG 通过 PATTERN_TAG 形成多对多联系，标签分为纹样类型、朝代、文物类型、风格等维度，并支持两级自关联；PATTERN 通过 main_motif_id 指向主纹样类型标签。PATTERN 与 PATTERN_IMAGE 是一对多联系，与 PATTERN_COLOR、KNOWLEDGE_CHUNK 也是一对多联系。PATTERN_COLOR 可关联 TRADITIONAL_COLOR 传统色字典。RAW_RESOURCE 暂存爬虫原始数据，清洗后以可空的 pattern_id 关联到正式纹样，保证来源可追溯。

## 五、与其他数据库的对应

- MySQL：上述 ER 图对应的关系模型；
- MongoDB：raw_artifacts（爬虫原始文档）、annotations（标注进度）两个集合，通过 source + source_id 与 MySQL 对应；
- Neo4j：Pattern、Tag、Dynasty、ArtifactType、Meaning、Source 节点，以及 HAS_TAG、RELATED_TO、SYMBOLIZES、APPEARS_ON、SOURCED_FROM 等关系。
