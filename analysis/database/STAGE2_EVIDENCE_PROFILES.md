# 第二阶段：分量证据摘要与透明观测等级

## 目标

将 gene pair、breakpoint 和 isoform 的已有数据组织成可追溯证据档案。
每个等级必须与组成分量同时返回，不允许 Agent 只报等级而隐藏口径。

## 证据分量

- 观测广度：癌症样本数、细胞系数、癌种标签数；
- 融合支持：总 support reads，max/mean/pooled `RECONSTRUCTED_FFPM`；
- 结构信息：isoform 的 splice type，以及父层级的 breakpoint/isoform 数；
- 正常背景：统一 normal evidence state；
- 技术完整性：FFPM 可评估观测数、序列覆盖和正常注释覆盖。

## 观测广度

| 状态 | 公开规则 |
|---|---|
| `BROAD_CANCER_CONTEXT` | 至少 2 个数据库癌种标签 |
| `RECURRENT_CELL_LINE_CONTEXT` | 同一癌种内至少 2 个细胞系 |
| `REPLICATED_SAMPLE_CONTEXT` | 同一细胞系/癌种下至少 2 个样本 |
| `SINGLE_SAMPLE_CONTEXT` | 仅 1 个数据库样本 |

## 技术完整性

- `COMPLETE`：所有观测可计算 FFPM，相关 isoform 均有标准化序列，且正常背景状态已评估；
- `PARTIAL`：至少有 FFPM 或序列证据，但未满足全部完整性条件；
- `LIMITED`：关键技术分量不可用。

## 透明观测等级

| 等级 | 公开规则 |
|---|---|
| `OBSERVATIONAL_TIER_A` | `COMPLETE` + `BROAD_CANCER_CONTEXT` |
| `OBSERVATIONAL_TIER_B` | `COMPLETE` + 多细胞系或多样本复发 |
| `OBSERVATIONAL_TIER_C` | `COMPLETE` + 单样本背景 |
| `OBSERVATIONAL_LIMITED` | 证据完整性不是 `COMPLETE` |

这些等级不是致病性、致癌性、功能、实验验证或临床可操作性分级。

## 实现

- SQLite schema 1.3.0：`v_gene_pair_evidence_summary`、`v_breakpoint_evidence_summary`、
  `v_isoform_evidence_summary`；
- 只读 API：`GET /api/v1/evidence/{entity_level}/{entity_id}`；
- Agent Skill：`evidence-summary`；
- 受限 NL2SQL 目录只允许读取上述公开分量字段。
