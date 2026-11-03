# Fusion long-read 数据库主体设计

## 1. 定位

本数据库是标准化融合证据库的核心层。主体保存 Step 00 样本信息、Step 01
标准化 HC 融合实体、样本内观测、过滤运行版本和排除审计。Step 03 分类、BAM
证据、已知融合数据库、ORF/结构域和 neoantigen 属于后续扩展层。

## 2. 设计原则

1. 融合结构实体与样本观测分离，避免同一结构在多个样本中重复存储。
2. `gene_pair -> breakpoint -> isoform` 使用外键表达严格层级。
3. 样本调用使用 `(run_id, sample_id, feature_id)` 作为复合主键。
4. 所有动态过滤参数、热点和排除记录与 `run_id` 绑定。
5. `pending_no_calls` 与真实阴性严格区分。
6. `gene_pair_id` 保留左右方向，不将 `A|B` 与 `B|A` 合并。

## 3. 核心实体关系

```mermaid
erDiagram
    PIPELINE_RUN ||--o{ RUN_METRIC : records
    PIPELINE_RUN ||--o{ SAMPLE_RUN_STATUS : evaluates
    SAMPLE ||--o{ SAMPLE_RUN_STATUS : has
    SAMPLE ||--o{ GENE_PAIR_SAMPLE_CALL : contains
    SAMPLE ||--o{ BREAKPOINT_SAMPLE_CALL : contains
    SAMPLE ||--o{ ISOFORM_SAMPLE_CALL : contains
    GENE_PAIR ||--o{ BREAKPOINT : parent_of
    BREAKPOINT ||--o{ ISOFORM : parent_of
    GENE_PAIR ||--o{ GENE_PAIR_SAMPLE_CALL : observed_as
    BREAKPOINT ||--o{ BREAKPOINT_SAMPLE_CALL : observed_as
    ISOFORM ||--o{ ISOFORM_SAMPLE_CALL : observed_as
    PIPELINE_RUN ||--o{ HOTSPOT_GENE : audits
    PIPELINE_RUN ||--o{ EXCLUDED_CALL : excludes
```

## 4. 表职责

| 表 | 粒度 | 用途 |
|---|---|---|
| `pipeline_run` | 每次正式过滤运行 | 数据来源、schema 版本、指纹 |
| `run_metric` | 每个运行参数/指标 | 保存 `01_build_audit.tsv` |
| `sample` | 每个样本 | Step 00 metadata 和比对 QC |
| `sample_run_status` | 每个运行×样本 | included/pending 状态 |
| `gene_pair` | 每个标准化方向性基因对 | 融合最上层实体 |
| `breakpoint` | 每个聚类后断点 | 两侧染色体、位置和链方向 |
| `isoform` | 每个聚类后 isoform | splice type 和内部 junction chain |
| `*_sample_call` | 每个运行×样本×实体 | reads、复现计数和 HC 理由 |
| `hotspot_gene` | 每个运行×基因 | 动态热点统计和排除原因 |
| `excluded_call` | 每条被排除来源调用 | 热点/同源/特殊伙伴审计 |

## 5. 主键与外键

- `sample.sample_id`
- `gene_pair.gene_pair_id`
- `breakpoint.breakpoint_id -> gene_pair.gene_pair_id`
- `isoform.isoform_id -> breakpoint.breakpoint_id`
- `isoform.gene_pair_id -> gene_pair.gene_pair_id`
- 样本调用表：`run_id + sample_id + feature_id`

实体 ID 使用 Step 01 已定义的可解释字符串，不另造无意义自增 ID。排除调用没有稳定的
结构实体 ID，因此使用 `excluded_call_id` 自增主键。

## 6. 查询接口

数据库提供以下只读视图：

- `v_gene_pair_burden_by_sample`
- `v_breakpoint_burden_by_sample`
- `v_isoform_burden_by_sample`
- `v_isoform_observation`
- `v_gene_pair_cohort_summary`

示例：查询 Cancer 出现、但当前正常长读长数据中没有精确 isoform 匹配的 gene pair。

```sql
SELECT c.gene_pair_id, c.cancer_sample_count
FROM v_gene_pair_cohort_summary c
WHERE c.cancer_sample_count > 0
  AND NOT EXISTS (
      SELECT 1 FROM v_isoform_normal_evidence n
      WHERE n.gene_pair_id = c.gene_pair_id
        AND n.evidence_status = 'DETECTED_EXACT_ISOFORM'
  )
ORDER BY c.cancer_sample_count DESC;
```

查询一个 gene pair 的完整结构层级：

```sql
SELECT g.gene_pair_id, b.breakpoint_id, i.isoform_id, i.splice_type
FROM gene_pair g
JOIN breakpoint b ON b.gene_pair_id = g.gene_pair_id
JOIN isoform i ON i.breakpoint_id = b.breakpoint_id
WHERE g.gene_pair_id = ?;
```

## 7. 后续扩展

建议保持主体表不变，新增以下扩展表：

- `feature_classification_03`：03 的 Gene pair/Breakpoint/Isoform 分类；
- `bam_read_evidence`：read ID、MAPQ、identity、双侧锚定长度、多重比对；
- `known_fusion_annotation`：COSMIC/ChimerDB/FusionGDB 等来源；
- `functional_annotation`：ORF、frame、蛋白结构域；
- `normal_background_frequency`：组织、平台和项目分层的正常背景；
- `neoantigen_annotation`：肽段、HLA 和结合预测。

扩展表统一使用现有 `gene_pair_id`、`breakpoint_id` 或 `isoform_id` 外键连接，避免改变
主体层级和历史运行记录。

## 8. 当前快照

不在设计文档中手工维护行数，避免文档与正式数据库漂移。每次正式构建会调用
`analysis/database/generate_database_report.py`，在 `outputs/database-report/` 下产生：

- `database-report.json`：机器可读的版本、指纹、行数和质量门禁；
- `database-report.md`：人类可读的同步报告。

报告使用数据库 SHA-256 绑定到精确快照，不应将任意一次本地构建的数字
复制回本文档。

## 9. 正常证据语义

`v_isoform_normal_evidence` 是对外的统一语义层，它不把“未观测”解释为生物学阴性：

- `DETECTED_EXACT_ISOFORM`：方向性 gene pair、breakpoint、chain 和 splice type 均匹配；
- `RELATED_EVIDENCE_ONLY`：存在较弱层级的正常证据；
- `NOT_DETECTED_IN_TESTED_NORMAL_DATA`：已进入正常注释流程，但在当前数据与方法下未检出；
- `UNTESTED`：没有正常注释记录。

## 10. 数据资产与执行溯源

schema 1.2 新增 `dataset_version`、`workflow_execution` 和 `data_asset`。
`sample` 仅表示稳定的生物样本身份；FASTQ、BAM、比对报告和参考索引属于可版本化资产。
schema 1.x 中 `sample` 表的路径字段暂时保留作为兼容接口，新查询应使用 `data_asset`。

## 11. 证据语义与质量门禁

`evidence_catalog.json` 对支持 reads、动态 FFPM、复发计数、splice class、
正常背景和序列可用性进行版本化定义。该目录只定义可追溯证据分量，
不定义不透明的综合致病分数。

每个正式快照必须通过 `audit_agent_database.py --fail-on-error`，其中包括实体父子层级、
标识一致性、受控词汇、样本元数据、支持 reads 和正常/序列覆盖检查。
详细边界见 `EVIDENCE_FOUNDATION.md`。

## 12. 分量证据摘要

schema 1.3 新增 `v_gene_pair_evidence_summary`、`v_breakpoint_evidence_summary` 和
`v_isoform_evidence_summary`。视图保留观测广度、支持 reads、重建 FFPM、正常背景、
序列覆盖和完整性等原始分量，并按 `STAGE2_EVIDENCE_PROFILES.md` 的公开规则生成
`OBSERVATIONAL_TIER_A/B/C` 或 `OBSERVATIONAL_LIMITED`。该标签不得被解释为致病或临床等级。

## 13. 版本化注释与轻量证据图谱

schema 1.4 新增可选的 `annotation_source` / `entity_annotation` 外部注释层，
以及 `v_evidence_graph_node` / `v_evidence_graph_edge` 轻量证据图谱。每条外部
注释必须保留来源名称、版本、检索时间和输入校验和。

图边只表示核心层级、数据库收录观测或已导入的外部注释，不表示因果、
功能、致病性或临床意义。未导入 domain 预测时必须显示 `NOT_IMPORTED`，
不得用空值伪装“无 domain 影响”。
