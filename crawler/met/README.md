# Met 爬虫使用说明

## 1. 填哪些参数

打开 `met_crawler.py`，只改顶部几行：

```python
DEPARTMENT_ID = 6                  # 6 = Asian Art；None 表示不限部门
SEARCH_KEYWORDS = "Chinese porcelain"  # 想要 pattern 限制就改成 "Chinese porcelain pattern"
MAX_OBJECTS = 30                   # 最多抓多少件
CULTURE_KEEP = "china"             # 地域限制：只保留 culture 含 china 的文物
REQUIRED_TEXT_TERMS = []           # 二次文本过滤，默认关闭；需要时填 ["pattern"]
CARRIER_TERMS = [...]              # 实物载体过滤：只保留瓷器/织物/漆器/金属器等载体上的纹样
```

**想删掉 culture、dimensions 等字段**：直接编辑下面的 `INCLUDE_FIELDS` 列表，不想要哪个字段就从列表里删掉哪个。CSV 和本地图册只显示这个列表里的字段；`raw_json` 里仍保留 Met 的完整原始数据，方便以后追溯或重新提取。

## 2. 用你“网页筛选好”的那批文物（推荐）

如果你已经在 Met 网页上筛好了一批文物，但只想抓其中一部分：

1. 在 Met 列表页按 F12 打开控制台，滚动让卡片全部加载后执行：

```javascript
const ids = [...new Set(
  [...document.querySelectorAll('a[href*="/art/collection/search/"]')]
    .map(a => a.href.match(/\/art\/collection\/search\/(\d+)/)?.[1])
    .filter(Boolean)
)];
console.log(ids.join("\n"));
copy(ids.join("\n"));
```

2. 代码运行后，`copy()` 已经把所有 ID 一次性复制到剪贴板；
3. 打开 `ids.txt`，直接整段粘贴、保存即可——**不需要一个一个复制**。脚本会自动忽略空行和重复 ID；
4. 注意：这个代码只提取**当前页**的卡片。如果你的筛选结果跨多页，翻到下一页再执行一次，把每次结果追加粘贴到 `ids.txt` 后面。

脚本会**优先使用这些 ID**，不再走关键词搜索。

注意：Met 开放接口的全文搜索对 `pattern` 这类词命中很少（实测仅个位数）。所以“限定 pattern + China”最可靠的方式是在 **Met 网页上完成筛选**，再把 ID 交给脚本；脚本里的 `CULTURE_KEEP = "china"` 会再兜底校验一次地域。

## 3. 运行

```bash
python met_crawler.py
```

Windows 控制台若中文乱码，先在终端执行：

```powershell
$env:PYTHONIOENCODING = "utf-8"
python met_crawler.py
```

或在 VSCode/PyCharm 的终端里运行（通常默认 UTF-8，无需设置）。

输出：

- `met_output/raw_json/{id}.json`：每件文物的完整元数据（不受 INCLUDE_FIELDS 影响）
- `met_output/images/{id}/00.jpg`：CC0 图片（含多角度图）
- `met_output/met_records.csv`：结构化汇总表，列与 `INCLUDE_FIELDS` 一致
- `met_output/viewer.html`：**本地图册**，浏览器双击即可逐件查看缩略图、大图和所选字段，点字段里的“Met 原页面”可跳回官网

## 4. 录视频时的讲解大纲

1. 打开 Met 官网，演示如何筛选（Asian Art → China → 关键词/年代 → has images）；
2. 打开控制台，把“文物 ID”从列表页链接中提取出来，粘贴进 `ids.txt`（解释 ID 是官方数据的主键）；
3. 打开 `met_crawler.py`，说明顶部可填的参数；
4. 运行脚本，讲解每一条日志：抓取 JSON → 过滤 `isPublicDomain` 与地域（china）→ 下载图片 → 写入 CSV；
5. 展示 `raw_json`、`images`、`met_records.csv` 与 `viewer.html`，说明如何逐件看图看信息，并对应系统数据库表（raw_resource → pattern / pattern_image / 标签）。

## 5. 合规说明

- 本脚本使用 Met 官方公开开放数据接口，不需要 API Key；
- 只保存 `isPublicDomain = true` 且有主图的记录（CC0）；
- 请求间隔默认 1.2 秒，视频演示量级（几十件）不会对服务造成压力；
- 产出数据仅用于课程非商业研究。
