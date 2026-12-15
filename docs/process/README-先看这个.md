# 中华纹脉 · 组员采集任务说明（先看这个）

## 一、我们要做什么

一周内为"中华纹脉"系统采集真实文物载体上的纹样数据：**每条记录至少 1 张真实图片**，并附名称、年代/世纪、朝代、载体、纹样类型、文物介绍、来源与授权信息。拓片也算有效数据。

**不要使用 AI 生成/再设计图**（Wényàng、纹藏等），也不要去爬明确禁止抓取的站点（故宫数字文物库、纹明等）。

## 二、成员分工与命令

### 欧阳宇康：Met（目标 350～400 条，兼汇总）

1. 在 Met 官网筛好文物（Asian Art / China / 有图 / Open Access），用 F12 控制台一次性复制文物 ID 到 `脚本/met/ids.txt`；
2. 运行：

```bash
python 脚本/met/met_crawler.py
```

3. 结果在 `脚本/met/met_output/`：图片、原始 JSON、`met_records.csv`、`viewer.html`；
4. 第 5～7 天负责合并三人的 CSV、去重与统计。

### 罗云祥：Cleveland + ArtIC（目标 300～350 条）

```bash
python 脚本/open_museum/open_museum_crawler.py --source cleveland --query porcelain --types ceramic,porcelain,textile,lacquer,bronze --max 150
python 脚本/open_museum/open_museum_crawler.py --source cleveland --query "silk textile" --types textile,silk,robe --max 100
python 脚本/open_museum/open_museum_crawler.py --source artic --query porcelain --types ceramic,porcelain,textile --max 100
```

ArtIC 图片若出现 403，只保留元数据（`image_urls` 已记录），图片配额转给 Cleveland。

### 马军：Commons + 数字敦煌 + 国内补充（目标 250～300 条）

```bash
python 脚本/commons/commons_crawler.py --query "Chinese porcelain dragon" --max 100
python 脚本/commons/commons_crawler.py --query "Chinese robe textile cloud pattern" --max 100
python 脚本/commons/commons_crawler.py --query "Chinese rubbing bronze" --max 50
```

- 数字敦煌开放素材库：按官方流程注册/授权下载 100～150 张，保留授权说明；
- 国内纺织/地方博物馆/非遗平台：条款允许的少量图；
- 书格等古籍图录：把页面地址写进 `脚本/cn_scan/pages.txt`，运行 `python 脚本/cn_scan/cn_scan_crawler.py`（注意 10 秒间隔）。

## 三、统一交付字段

使用 `模板/records_template.csv`，必填：source、source_id、title、carrier、motif_type、description、image_urls、local_images、license、source_url、annotator。年代/朝代尽量补，没有就写"未知"。

- 纹样类型 8 选 1 主标签：龙纹 / 凤纹 / 花卉纹 / 缠枝卷草纹 / 云纹 / 几何纹 / 文字纹 / 其他；可加第二标签；
- 载体写：瓷器/陶器/织锦/刺绣/服饰/漆器/金属器/玉器/建筑构件/壁画/拓片/其他；
- 介绍优先用来源描述，没有就依据可见信息自撰 40～150 字并注明"自撰"，不要编造年代与出处。

## 四、每日汇报

按 `模板/daily_report_template.md` 在群里发：今日新增、累计、来源分布、已补字段比例、问题与明天计划。

## 五、合规红线

- 只采官方开放数据、CC 授权、公有领域或官方授权素材；
- 保留来源链接与许可证，不公开分发整个数据集；
- 不爬明确禁止抓取的站点，不使用 AI 图充当文物纹样。

## 六、目录说明

```text
发给组员/
├── README-先看这个.md
├── 一周采集分工方案.md        # 详细分工、每日节奏、验收标准
├── 三库手动安装与录屏指南.md   # 负责数据库安装的同学看
├── 本地标注系统搭建提示词.md    # 想把标注系统搭到自己电脑就复制这份提示词
├── 脚本/
│   ├── met/                   # Met 采集脚本
│   ├── open_museum/           # Cleveland / ArtIC 采集脚本
│   ├── commons/               # Wikimedia Commons 采集脚本
│   └── cn_scan/               # 国内古籍图集页采集脚本
└── 模板/
    ├── records_template.csv
    └── daily_report_template.md
```
