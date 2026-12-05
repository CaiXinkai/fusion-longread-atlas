# 当前融合 RNA 资源：数据口径与网站生成

## 三个不能混用的计数

| 口径 | 数量 | 用途 |
|---|---:|---|
| 上游样本级 HC call | 25,405 | 融合鉴定和重构失败审计，不能全部展示为有序列异构体 |
| 癌样本级有序列重构记录 | 16,158 | 保留样本出处，为重构目录和表达模块提供输入 |
| 重构异构体聚类 | 14,392 | 基因组浏览器目录，按重构记录的 `isoformId` 归组 |
| 无可信重构序列的 HC call | 9,247 | 保留失败原因和待复核记录，不进入序列检索 |

16,158 条记录来自 149 个癌样本，覆盖 10,829 个有序列基因对。基因组浏览器通过 `scripts/build_genome_browser_catalog.py` 生成 `docs/data/genome-browser/isoforms.json`，按 `isoformId` 聚合成员样本得到 14,392 个聚类。序列 SHA256 是样本序列标识，聚类计数以异构体 ID 为准。表达模块按重构左右断点与内部剪接边界另行归组，得到 14,290 个结构组。

## 输入、导出和 FFPM

当前表达导出：

```powershell
python analysis/pipeline/mature_isoform/13_export_reconstructed_expression.py `
  --details-dir docs/data/sample-reconstructed-details `
  --statistics docs/data/statistics.json `
  --output docs/data/reconstructed-expression.json
```

源文件 `docs/data/sample-reconstructed-details/00.json` 至 `63.json` 含样本 ID、重构序列、左右基因组区块、断点与主导链支持读段。`docs/data/statistics.json` 提供样本 mapped reads 分母，癌/正常队列分别为 154/99 个有融合检出的样本。这是**融合检出样本数**，不等于 149 个有重构序列的癌样本。

样本级公式：`FFPM = 主导链支持读段 × 1,000,000 / 该样本 mapped reads`。同一样本的多个源 call 若归到同一结构，由于现有公开 JSON 不含 read ID 去重信息，取它们支持读段数的**最大值**，防止直接相加重复计数。这是一项保守估计，不是分子数或转录本丰度估计。细胞系合并展示时，以可计算样本的读段数之和除以 mapped reads 之和。17 个有序列的癌样本没有有效 mapped-read 分母，FFPM 必须为 `NA`，不能写为 0；其他有分母但未检出该结构的样本展示 0。

## 网站关联

- 序列检索：`docs/explorer.html`，仅展示至少一条可重构序列的基因对。
- 表达热图：`docs/expression.html` 与基因组浏览器共用 14,392 个 `isoformId`；详情页链接使用当前代表记录的 `isoformId`。
- 基因组浏览器：`docs/genome-browser.html`，从重构目录的实际条目数计算异构体总数，并按成员样本加载证据。
- 引物工具与 BLAST：共用 14,392 个聚类及其代表样本序列。旧 `docs/data/sequence-tools/` 文件保留供历史追溯。
- Agent SQLite：线上 `reconstructed-14392-v1` 保留对应的 14,392 个异构体和 16,158 个成员组合。发布库与本地 SQLite、语义缓存使用独立版本路径。历史证据保留其来源，过滤后的异构体目录不改变上游样本和鉴定统计。
- 文献知识库：仅当同方向基因对在文献资源中有论文且在当前序列目录中也存在时，详情页提供相互链接。文献证据与长读长序列证据仍各自保留，不据此推断同一异构体有文献支持。
- 首页样本数：154 癌样本、99 正常样本，来自 `docs/data/statistics.json` 的融合检出队列；16,158 仍是癌样本级有序列记录数。

## RNA 区块与注释的关系

“部分重叠外显子”表示该 RNA 基因组区块的一部分与**当前展示的参考转录本**外显子重叠，其余部分不重叠。其余部分可能落在该转录本内含子，亦可能越过该转录本边界，不能一律解释为“部分外显子 + 部分内含子”。“参考转录本外”仅表示在**当前选定转录本**的范围外且未与其外显子重叠；可能仍属于其他转录本或基因的注释区域，不能解释为“非基因注释区域”。

## 暂停使用的脚本

旧的 21,708 全局 HC 打包/导入脚本移入 `analysis/pipeline/archive/unused_global_hc_21708/`。历史数据库文档和数据文件仅供审计，不能作为当前序列检索或 FFPM 的来源。此次代码整理不删除原始数据，也不修改原有 25,405 HC call 审计记录。
