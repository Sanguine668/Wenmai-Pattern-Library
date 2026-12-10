# 数据集与模型下载

GitHub 单文件限制为 100MB，因此完整数据集放在 Release，不进入 Git 仓库。

## 全量数据集

Release：<https://github.com/Sanguine668/Wenmai-Pattern-Library/releases/tag/dataset-2026-12-10>

| 文件 | 内容 |
|---|---|
| `annotation_ouyang.zip` | 欧阳宇康标注任务原始数据 |
| `annotation_luoyunxiang.zip` | 罗云祥标注任务原始数据 |
| `annotation_majun.zip` | 马军标注任务原始数据 |
| `data_master.zip` | `data_master/` 汇总 CSV |
| `pattern_tiles.zip` | 预置纹样切片（18 张） |
| `frontend_patterns.zip` | 前端网页纹样图（54 张） |
| `wenmai.db` | SQLite 数据库（1345 条记录） |

## 模型

- ViT 五折识别权重：Release `vit-v2` 的 `vit_ensemble_v2.zip`，解压到
  `backend/ml/checkpoints/vit_ensemble_v2/`。
- 本地 SD-Turbo：约 4.8GB，未上传；默认路径 `D:\models\sd-turbo`，
  或用 `WENMAI_SD_MODEL_DIR` 指定。

## 恢复

```powershell
# 数据
Expand-Archive annotation_ouyang.zip -DestinationPath annotation_packages
Expand-Archive annotation_luoyunxiang.zip -DestinationPath annotation_packages
Expand-Archive annotation_majun.zip -DestinationPath annotation_packages
Expand-Archive data_master.zip -DestinationPath .
Expand-Archive pattern_tiles.zip -DestinationPath data\pattern_tiles
Expand-Archive frontend_patterns.zip -DestinationPath frontend\public\patterns
# 数据库直接放 data\wenmai.db
```
