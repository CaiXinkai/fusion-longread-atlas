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

示例：查询 Cancer 出现、Normal 未出现的 gene pair。

```sql
SELECT gene_pair_id, cancer_sample_count
FROM v_gene_pair_cohort_summary
WHERE cancer_sample_count > 0 AND normal_sample_count = 0
ORDER BY cancer_sample_count DESC;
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

- 178 个样本；
- 6,114 个标准化 gene pair；
- 7,836 个标准化 breakpoint；
- 8,863 个标准化 isoform；
- 8,594 条 gene-pair sample-call；
- 12,045 条 breakpoint sample-call；
- 12,805 条 isoform sample-call；
- 25,354 条排除审计记录；
- 2 个 `pending_no_calls` 样本。
