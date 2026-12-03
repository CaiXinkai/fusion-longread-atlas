# Agent 升级：现状、数据契约与实施路线

## 现状审计（2026-12-03）

现有 Hermes 链路为 `Skill -> 受控数据 API/Neo4j -> 神经符号过滤 -> 回答 -> DOI/PMID 清洗`。
仓库已有 Claim 的 `graph_layer` 门控、缺失图层自动降至 `AUDIT_ONLY`、肯定/否定 polarity
冲突检测及 DOI/PMID 配对校验。此前的关键缺口是：回答文本没有逐句绑定 Claim ID；序列功能结论
没有读取上游验证状态；限制信息可能出现在多个章节。

本轮加入 `answer_grounding.py`，把显式 `[Claim ID: ...]` 与本轮返回 Claim 做确定性核对，
将句子—Claim—Article—Passage 映射写入 `evidence_package.grounding_verification`。未知 Claim ID
会被移除且陈述降级为“待核验（不作为结论）”。序列高风险陈述在非 `VERIFIED` 状态时被替换为
pending/unavailable 表达。神经符号限制统一使用末尾“边界与局限”标题。

## 数据契约

### 回答—Claim 映射（v1.0）

- 模型格式：每个文献事实结论末尾包含 `[Claim ID: claim_id]`；多项用逗号分隔。
- `statement_claim_map[]`：`line`, `claim_id`, `article_id`, `passage_id`, `graph_layer`。
- 只有本轮受控 Skill 输出中存在的 Claim ID 可通过；模型不能创建 ID。
- v1 是确定性硬约束。后续独立模型只能发现“漏标候选”，不能覆盖 ID 存在性和图层门控。

### Claim 与证据等级

沿用 `literature_claim.schema.json` 的 Claim 主契约和三层图契约：
`PRIMARY_EVIDENCE` 可支持直接结论，`CONTEXT_EVIDENCE` 仅支持背景/假设，`AUDIT_ONLY`
不得进入综合。证据等级不可只按“临床 > 细胞系”机械排序；比较单位至少包含研究问题、
人群/模型、干预或暴露、比较组、结局、时间点、研究设计、偏倚风险和独立重复。

建议新增（下一阶段迁移）`EvidenceAppraisal`：`claim_id`, `design_class`, `population_or_model`,
`intervention`, `comparator`, `outcome`, `timepoint`, `effect_direction`, `risk_of_bias`,
`directness`, `review_status`, `rationale`。人工审核状态必须与自动评分分开。

### 冲突/争议（v1.1 目标）

现有运行时只按 `(subject, predicate, object)` 检测 AFFIRMED/NEGATED。目标 `Controversy` 节点：

- `controversy_id`（稳定哈希）、`normalized_subject_id`, `normalized_intervention_id`,
  `normalized_context_id`, `predicate_family`, `status`（OPEN/RESOLVED/INSUFFICIENT_CONTEXT）、
  `resolution`, `resolution_rationale`, `review_status`, `updated_at`；
- `(:Controversy)-[:HAS_SUPPORTING_CLAIM|HAS_OPPOSING_CLAIM|HAS_CONTEXT_CLAIM]->(:Claim)`；
- 聚类前必须完成实体归一化与 PICO/模型语境对齐；语境不相容时不得制造冲突；
- 裁决保留双方 Claim 和来源，并记录设计适配性、偏倚风险、直接性和重复性理由。

### 序列校验状态（v1.0 接口）

受控输出可携带 `sequence_validation`：

- `status`: `UNAVAILABLE | PENDING_RECONSTRUCTION | PENDING_ORF | PENDING_DOMAIN | VERIFIED | FAILED`；
- 交付物字段：`fasta_artifact`, `annotation_artifact`, `orf_artifact`, `domain_artifact`；
- 可选：`sequence_record_id`, `pipeline_version`, `validated_at`, `validation_codes`。

只有 `VERIFIED` 才允许完整激酶区、ORF 保留、in-frame/无移码等确定性表述。本轮不生成或修改
序列重建/ORF 数据，当前无该契约时一律视为 `UNAVAILABLE`。

## 分阶段路线与验收标准

1. **P0（本轮）回答闭环**：格式提示、Claim ID 硬校验、可审计映射、序列状态门控及单元测试。
   验收：合法 ID 可追到 Article/Passage；伪造 ID 降级；无 VERIFIED 时序列断言被阻断。
2. **P1 冲突聚类**：由文献处理任务提供规范化干预/结局/语境字段和稳定 Claim；本任务实现
   兼容性分桶、Controversy 导出和审阅队列。验收：反向/不一致 fixture 聚到同一节点，异质语境
   不误聚，所有裁决可回溯双方 Claim。
3. **P1.5 序列真校验**：依赖序列重建任务交付全长 FASTA、注释、ORF 与结构域结果及版本清单；
   本任务只消费状态契约。验收：四类 artifact 齐全且一致才置 VERIFIED，缺一项保持 pending。
4. **P2 主动发现**：以图谱 release diff 为输入，日报仅报告新增 Claim、文献及相对历史的机制、
   癌种、药物或争议变化。验收：每条发现含新 Claim ID 和历史基线；无变化时不生成伪发现。
5. **P3 多角色评估**：在固定评测集 A/B 比较单 Agent+后置验证与序列/临床/审稿三角色方案。
   只有 Claim 可追溯率、冲突召回或高风险错误率显著改善且成本可接受时启用多 Agent。

## 任务边界与阻塞项

- **序列重建任务**负责 FASTA/注释/ORF/结构域的生成与真实性；本任务仅定义和消费状态门控。
- **文献处理任务**负责抽取、实体归一化和 Claim 入库；本任务不改其核心抽取逻辑，只消费稳定 ID
  并在下一阶段建立 Controversy。
- 当前阻塞：仓库尚无统一 `sequence_validation` 产物；Claim schema 尚缺完整 PICO/语境与风险偏倚字段；
  因此真正的序列验证和跨文献自动裁决尚不能安全启用。
