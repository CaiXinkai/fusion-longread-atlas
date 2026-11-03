# PC-FRIA 证据基础层（第一阶段）

## 目标

在 ORF/蛋白结构域预测完成前，先固定数据库已有证据的语义、计算口径、缺失值策略和解释边界。
本阶段不构造综合致病分数，也不根据尚未产出的 domain 结果推断功能。

## 交付内容

1. `evidence_catalog.json`：机器可读证据词典，定义已有 7 类证据及其禁用解释。
2. `audit_agent_database.py`：在完整性和外键检查之外，增加实体层级一致性、受控词汇、支持 reads、样本元数据和 FFPM 可重建性检查。
3. `generate_database_report.py`：每个数据库快照报告同时记录证据目录指纹和关键覆盖率。

## 硬性质量门禁

以下任一情况会使 Agent 数据库审计失败：

- SQLite integrity 或外键检查失败；
- 缺失必需表、视图或索引；
- breakpoint/isoform 孤儿，或 isoform 的 gene pair 与父 breakpoint 不一致；
- 实体的基因、融合名称与父层级不一致；
- 保留调用的 `sample_support_reads < 1`；
- 未注册 splice type 或 normal evidence state；
- 癌症样本缺失 `cell_line`/`cancer`；
- 标准化 isoform 序列或 normal evidence state 没有覆盖全部 isoform。

## 覆盖率（不会被伪装成零）

- `mapped_reads` 缺失时，对应观测的 `ffpm` 必须为 `null`；报告单独给出
  gene pair、breakpoint 和 isoform 观测的 FFPM 可重建比例。
- 缺失 mapping QC 的样本保留为可见的质量限制，不自动填补或推断。
- 每个报告绑定数据库 SHA-256、`run_id`、schema version 和证据目录 SHA-256。

## 运行

```bash
python analysis/database/audit_agent_database.py \
  analysis/database/fusion_longread_core.sqlite \
  --output outputs/database-report/agent-audit.json \
  --fail-on-error

python analysis/database/generate_database_report.py \
  analysis/database/fusion_longread_core.sqlite \
  --json outputs/database-report/database-report.json \
  --markdown outputs/database-report/database-report.md \
  --fail-on-quality-error
```

## 与后续阶段的边界

第二阶段可在本证据字典上构建分量证据摘要和等级，但必须保留每个分量的原始值、来源和限制。
ORF/domain 字段在真实预测结果导入前保持未知，不应使用默认值代替。
