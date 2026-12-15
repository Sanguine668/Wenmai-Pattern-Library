# Wikimedia Commons 采集脚本

适合补充"真实博物馆器物照片/拓片"，每个文件都带 Commons 的授权信息。

```bash
python commons_crawler.py --query "Chinese porcelain dragon" --max 50
python commons_crawler.py --query "Chinese rubbing bronze" --max 30
python commons_crawler.py --query "Chinese textile cloud pattern" --max 50
```

输出与海外馆藏脚本一致：`output/commons/meta`、`images`、`records.csv`。

注意：

- Commons 图片授权逐文件不同，`records.csv` 里已记录 `license`，入库前要过滤不合适的授权；
- 检索词建议"载体 + 纹样"组合，如 `Chinese porcelain lotus`、`Chinese robe dragon`；
- 网络不稳定时脚本会重试；必要时配合代理运行。
