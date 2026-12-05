# Fusion Atlas Agent 数据契约

状态：历史第二阶段 SQLite 基线（21,708 全局 HC 条目）<br>
日期：2026-10-29  
适用数据库：SQLite schema 1.4.0；未来 PostgreSQL 只读语义层

已有证据字段的计算、缺失值和解释边界以
`evidence_catalog.json` 为机器可读真值源。Agent 不得用提示词重新定义
`RECONSTRUCTED_FFPM`、复发计数、splice class 或 normal evidence state。

## 1. 数据库审计结果

当前本地 SQLite 快照已通过：

- `PRAGMA integrity_check`；
- 外键完整性检查；
- gene pair、breakpoint 和 isoform 层级孤儿检查；
- 核心表、查询视图和索引清单检查；
- 每个 isoform 的正常证据状态覆盖检查；
- 每个 isoform 的标准化序列映射检查；
- Agent 可用视图的敏感字段泄漏检查。

基线快照：

| 项目 | 值 |
|---|---:|
| schema version | `1.4.0` |
| sample | 167 |
| gene pair | 14,052 |
| breakpoint | 20,241 |
| isoform | 21,708 |
| isoform sequence coverage | 21,708 / 21,708 |
| normal-state coverage | 21,708 / 21,708 |

上述数字只适用于此 SQLite 快照。当前基因组浏览器目录包含 14,392 个按 `isoformId` 归组的重构异构体，详见 [当前重构资源](../pipeline/mature_isoform/CURRENT_RESOURCE.zh.md)。运行时应由相应数据库或目录返回实际数量，并标明来源和统计口径。

## 2. 核心实体与稳定标识

| 层级 | 稳定标识 | 父级 |
|---|---|---|
| sample | `sample_id` | 无 |
| gene pair | `gene_pair_id` | 无 |
| breakpoint | `breakpoint_id` | `gene_pair_id` |
| isoform | `isoform_id` | `breakpoint_id`、`gene_pair_id` |
| sequence | `sequence_id` | 由 `isoform_sequence` 关联 isoform |
| pipeline run | `run_id` | 无 |

`gene_pair_id` 保留方向，左右基因不得由 API 自动交换或合并。

## 3. Agent 允许的数据字段

### 3.1 发布信息

允许返回：`run_id`、`created_at`、`schema_version`、公开的 source fingerprint、实体行数。

禁止返回：`source_directory`、`metadata_path`、服务器文件路径。

### 3.2 样本

允许返回：`sample_id`、`cohort`、`cell_line`、`cancer`、`project`、`platform`、公开 QC 汇总。

禁止返回：`alignment_report_path`、`input_fastq`、`output_bam`、`reference_mmi` 和 `data_asset.uri`。

### 3.3 Gene pair

允许返回：标识、融合名称、左右基因、结构数量、癌症样本/细胞系计数、支持 reads 汇总和正常证据汇总。

### 3.4 Breakpoint

允许返回：标识、父 gene pair、两侧染色体、代表位置、链方向和 isoform 数量。

### 3.5 Isoform

允许返回：标识、父级、融合名称、splice type、内部 junction chain、序列元数据和受控样本观测。

### 3.6 样本级融合相对丰度

gene pair、breakpoint 和 isoform 的每条样本观测统一返回：

- `sample_support_reads`：该层级的样本支持 reads；
- `mapped_reads`：该样本用于归一化的 mapped reads；
- `ffpm`：`sample_support_reads * 1,000,000 / mapped_reads`，保留 6 位小数；
- `ffpm_type`：固定为 `RECONSTRUCTED_FFPM`。

当 `mapped_reads` 缺失或为 0 时，`ffpm` 必须返回 `null`，不得估算。该数值是由保留字段动态重建的 CTAT-style fusion fragments per million，不等同于基因/转录本 TPM、FPKM，也不代表绝对表达量。数据库不重复存储这个派生值，避免与支持 reads 或样本比对统计漂移。

### 3.7 正常证据

唯一对外状态为：

- `DETECTED_EXACT_ISOFORM`
- `RELATED_EVIDENCE_ONLY`
- `NOT_DETECTED_IN_TESTED_NORMAL_DATA`
- `UNTESTED`

API 不得把最后两种状态转换为“正常样本阴性”或“癌症特异”。

## 4. 推荐只读 API 资源

| 资源 | 数据来源 | 默认/最大结果数 |
|---|---|---:|
| `GET /api/v1/metadata` | pipeline run、实体计数 | 单条 |
| `GET /api/v1/fusions` | gene pair + cohort 汇总 | 10 / 100 |
| `GET /api/v1/fusions/{gene_pair_id}` | gene pair、breakpoint、观测汇总 | 单实体 |
| `GET /api/v1/breakpoints/{breakpoint_id}` | breakpoint、isoform 汇总 | 单实体 |
| `GET /api/v1/isoforms/{isoform_id}` | isoform、序列元数据、观测 | 单实体 |
| `POST /api/v1/isoforms/compare` | 最多 10 个 isoform | 10 |
| `GET /api/v1/normal-evidence/{isoform_id}` | 统一正常证据视图 | 单实体 |
| `GET /api/v1/evidence/{level}/{id}` | 分量证据摘要与透明观测等级 | 单实体 |
| `GET /api/v1/methodology/{topic}` | 版本化方法文本 | 单条 |

每个成功响应必须包括 `data_version` 或 `run_id`、查询参数、结果和证据限制。分页接口必须返回 `limit`、`offset`、`returned`，不得提供无上限请求。

## 5. SQLite 读取约束

数据 API 使用：

```text
file:/absolute/path/fusion_longread_core.sqlite?mode=ro&immutable=1
```

连接建立后执行 `PRAGMA query_only=ON`。数据库文件只授予数据 API 所属用户读取权限。Agent、Skill、网页用户不应拥有该文件权限。

当前核心查询视图和索引已经满足首版查询范围。每次数据库重建后必须运行：

```bash
python analysis/database/generate_database_report.py \
  analysis/database/fusion_longread_core.sqlite --fail-on-quality-error

python analysis/database/audit_agent_database.py \
  analysis/database/fusion_longread_core.sqlite --fail-on-error
```

## 6. PostgreSQL 读取约束

PostgreSQL 尚未接入当前仓库。接入时必须：

1. 使用独立登录角色 `fusion_api_ro`；
2. 只向专用 schema 中经过审查的视图授予 `SELECT`；
3. 禁止向底层表、系统表或其他 schema 授权；
4. 默认事务只读；
5. 设置 statement timeout、lock timeout 和 idle transaction timeout；
6. 凭据只存在于数据 API 进程环境或受限密钥文件；
7. Agent、Skill 和浏览器不得持有 PostgreSQL 凭据。

角色模板见 `postgresql_readonly_role.sql`。实际数据库名、schema、管理员角色和密码须由服务器管理员在部署时替换。

## 7. 索引基线

已要求以下查询路径具备索引：

- sample：cohort/cancer、cell line；
- gene pair：左右基因；
- breakpoint：gene pair、两侧坐标；
- isoform：breakpoint、gene pair、splice type；
- normal evidence：detected 状态、match level；
- sample calls：sample ID。

新增 API 查询前必须检查 `EXPLAIN QUERY PLAN`；只有获得真实慢查询证据后才增加索引，避免无依据地扩大数据库和重建成本。

## 8. 版本与更新

数据 API 启动时必须验证：

- schema version 不低于 `1.4.0`；
- integrity 与 foreign key 检查通过；
- 必需视图和索引存在；
- 当前运行具有 `run_id`、创建时间和 source fingerprint。

任一硬性检查失败时，服务应拒绝进入 ready 状态，而不是带着不完整数据库回答问题。
