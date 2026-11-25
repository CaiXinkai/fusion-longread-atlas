# 文献知识、知识图谱与神经符号证据模块

## 输入

- PubMed 日增量或历史检索得到的文章元数据、摘要/全文段落、日期及 DOI/PMID。
- HGNC 基因词典、核心库融合 ID，以及可选的 DeepSeek 神经抽取服务。

## 工具与计算逻辑

- `main.nf` 编排检索、筛选、段落切分、实体识别、claim 抽取、开放获取全文病理图图注抽取、验证和 Neo4j/RAG 导出；`deployment/run_daily_literature.sh` 为每日入口。
- `neurosymbolic_discover_fusions.py` 和 `neurosymbolic_extract_claims.py` 让 LLM 从文本提出融合/claim 候选；`validate_neural_claims.py` 用实体映射、谓词—证据类型组合、断言状态和来源 quote 做符号校验。
- `merge_daily_index.py` 将每日结果按规范化 DOI（无 DOI 时 PMID）合并到持续索引。

## 输出

- 文章、段落、标准化实体、mentions、分层 claims、带图注/许可/原始来源链接的病例病理图候选、验证审计、每日/累计 SQLite 索引。
- 可追溯 Neo4j 文献子图和 RAG passages；每条证据带 DOI/PMID、段落和证据层。

## 成立原则与过滤条件

1. **身份去重**：优先规范化 DOI，否则 PMID；发表日期选择规则必须可审计。
2. **神经提出、符号裁决**：模型不能直接写高置信图谱；未映射实体或无来源锚定的候选不准入主证据层。
3. **本体准入**：谓词、evidence type、assertion status 必须为允许组合；不合格项降为 `AUDIT_ONLY`。
4. **分层使用**：仅 `PRIMARY_EVIDENCE` 可支撑直接临床/生物学结论；`CONTEXT_EVIDENCE` 仅背景；`AUDIT_ONLY` 仅审计。
5. **无人工规则审核替代**：自动校验是确定性契约，不把模型自评分或手工“相信”当作证据准入。
6. **图像证据边界**：仅处理有明确许可的开放全文；仅图注直接点名融合时才标注为同图直接证据，其他图像候选不得外推为同一样本的融合验证。
