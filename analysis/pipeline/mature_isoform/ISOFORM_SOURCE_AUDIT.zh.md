# 异构体数据源与整理决策

审计基线为 `main` 的 `c9591c8`。14,392 是当前基因组浏览器的重构聚类数。

| 消费者 | 当前入口 | 整理决定 |
| --- | --- | --- |
| 基因组浏览器 | `docs/genome-browser.js` → `data/genome-browser/isoforms.json` | 保留为 14,392 聚类入口，成员样本独立保留。 |
| 序列检索与详情 | `docs/app.js`、`data/sample-reconstructed-details/` | 保留样本粒度。若需要跨页面指向同一聚类，以数据库异构体 ID 建立映射。 |
| 异构体表达 | `13_export_reconstructed_expression.py` → `data/reconstructed-expression.json` | 按 14,392 个 `isoformId` 重新聚合，保留 FFPM 定义与缺失分母规则。 |
| 引物工具 | `docs/tools.js` → 重构聚类目录及样本重构分片 | 按聚类 ID、代表样本、序列 SHA256 联合定位输入，使用该样本的 junction offset。 |
| 核酸 BLAST | `12_build_sequence_blast_db.py`、`agent_backend/blast_service.py` | 发布版 `reconstructed-14392-v1` 每个聚类收录一条代表序列，保留聚类 ID、样本 ID 与序列 ID。 |
| Agent SQLite 数据契约 | `analysis/database/AGENT_DATA_CONTRACT.md` | 数据契约注明历史快照。运行库已切换到 `reconstructed-14392-v1`，保留查询视图、代表序列和适用的关联证据。 |

工作树整理以远端主线为准。含未提交文件、独有提交或忽略文件的目录原地保留。主页版本差异、文献导入顺序、Agent 语义规划器，以及 ORF 注释和审计的不同实现，在核实输入输出和调用方后再合并。
