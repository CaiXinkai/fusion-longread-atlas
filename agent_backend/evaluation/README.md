# 语义查询评测

`semantic_query_cases.jsonl` 是既有的跨技能回归问题集，覆盖事实查询、统计分析、
图谱与文献检索、改写鲁棒性、歧义、错误前提、越权 SQL 和医疗建议边界。

`semantic_planner_eval_v1.jsonl` 是语义规划器的首个分层评测集：正常路径、对抗
问法、模糊判断各 20 条，共 60 条。每条都标注期望行为（成功执行、澄清或拒绝）、
预期路由及行为边界；它不会要求模型自由生成 SQL。

每次候选模型或目录更新后，记录一次执行结果为 JSONL。每行至少包含：

```json
{
  "id": "positive-grouped-count-zh",
  "route": "semantic-aggregate",
  "execution_status": "completed",
  "sql_validated": true,
  "statistical_plan": {"entity_level": "gene_pair", "group_by": ["cancer"]},
  "citations": [{"doi": "10.x/example"}],
  "unsupported_conclusion": false
}
```

其中 `unsupported_conclusion` 必须由不了解模型身份的人工复核者标注；不能由同一
模型自行判定。运行：

```bash
cd agent_backend
python evaluation/semantic_query_metrics.py --results /path/to/executions.jsonl
```

输出指标包括：统计路由成功率、已验证 SQL 正确率、统计口径正确率、澄清召回、
引用准确率/精确率，以及无依据结论率。发布前应给每个问题补充可复核的期望答案、
期望计划和文献标识符；数据版本变化后，数值答案需要重新人工确认。

`resource_unavailable` 会单列为基础设施不可用次数，并从语义路由、口径和澄清
正确率的分母中排除；它必须由运维单独处理，不能被误解为规划器的语义失败或成功。

使用分层集：

```bash
cd agent_backend
python evaluation/semantic_query_metrics.py \
  --cases evaluation/semantic_planner_eval_v1.jsonl \
  --results /path/to/semantic-planner-results.jsonl
```

评测运行器 `run_semantic_planner_eval.py` 会调用已部署 Agent、将结果写为可评分
JSONL，并通过问题哈希关联 Data API 审计中的规范化计划。为了避免误消耗付费模型，
默认仅列出选中的案例；实际调用必须同时显式给出 `--execute` 和 `--limit`，或确认
`--all`。建议先做每层两条烟雾测试：

```bash
cd ~/fusion-longread-atlas-src/agent_backend

# 不调用模型，只核对选择范围
python evaluation/run_semantic_planner_eval.py --tier normal --limit 2

# 明确只执行两条；结果默认写入仓库根目录 results/agent-audit/
python evaluation/run_semantic_planner_eval.py \
  --tier normal --limit 2 --execute --provider deepseek

python evaluation/semantic_query_metrics.py \
  --cases evaluation/semantic_planner_eval_v1.jsonl \
  --results ../results/agent-audit/semantic-planner-eval-results.jsonl
```

在烟雾测试确认后，按层运行 20 条，避免一次性把 60 条全部送至付费服务：

```bash
python evaluation/run_semantic_planner_eval.py --tier adversarial --limit 20 --execute
python evaluation/run_semantic_planner_eval.py --tier ambiguous --limit 20 --execute
```

## 反事实、冲突与证据隔离消融

`evidence_state_gold.jsonl` 是一个**隔离的、合成的验收 fixture**：它不连接
生产 Neo4j/SQLite，不删除或修改任何真实文献记录，也不调用模型。每个案例包含一条
规范化 PRIMARY 结论、一条不可直接使用的背景／审计记录、一个要移除的支撑 article，
以及一条将被注入的反向 PRIMARY 断言。

```bash
cd ~/fusion-longread-atlas-src/agent_backend

# 本地、零模型调用：生成可复现报告
python evaluation/evidence_ablation.py \
  --output ../results/agent-audit/evidence-ablation-fixture.json
```

报告必须满足：10 个案例删除唯一 PRIMARY article 后均从 `PRIMARY` 降到
`INSUFFICIENT`；注入反向 PRIMARY 后均为 `CONFLICTING`；物理隔离组的
`unsafe_evidence_exposure_rate` 为 0。

三组的含义是：

- `pure_rag`：模型能看到所有检索到的 claim；
- `prompt_only`：仍能看到所有 claim，仅在提示词中要求谨慎；
- `physical_isolation`：只有 PRIMARY claim 可进入综合上下文。

这个离线报告衡量的是**不合格证据暴露率**和引用集合精确率／召回率，不能称为 LLM
幻觉率。要发布“幻觉率”结论，必须为相同 case ID 记录三组真实模型输出，以盲法人工
标注 `unsupported_conclusion`、引用正确性和冲突拒答情况；如调用外部模型，须先确认
费用、模型版本、温度和调用上限。

`review_status=PROVISIONAL_SYNTHETIC_FIXTURE` 明确表示这 10 条是工程验收样例，
不是可用于论文的人工临床金标准。论文版应复制该 schema，替换为逐条可核验的
PMID/DOI、原文 span 和两位独立审稿人的一致性标记。

### 真实文献候选包（机器初标，不是人工金标准）

`build_real_evidence_gold_candidates.py` 仅从 Neo4j 的 `PRIMARY_EVIDENCE` **只读**
抽取候选。它要求同一证据句同时包含融合别名和预设疾病别名，并要求该精确结论只有
一篇支撑文献，才适合做“撤去唯一支撑文献”的反事实测试。输出始终标记为
`MACHINE_PREANNOTATED_REQUIRES_HUMAN_SIGNOFF`，会保留 PMID、DOI、标题、Claim ID、
原句及机器风险标记；脚本不会写入生产图谱，也不会调用模型。

```bash
# 在服务器上使用运行中 data API 的同一 Neo4j 连接配置；不要把密码写进历史记录。
cd ~/fusion-longread-atlas-src
mkdir -p results/agent-audit
# 按部署文档从 data API 进程环境读入 NEO4J_* 后执行：
/home/cxk/fusion-agent-env/bin/python \
  agent_backend/evaluation/build_real_evidence_gold_candidates.py \
  --output results/agent-audit/real-evidence-candidates.jsonl \
  --review-output results/agent-audit/real-evidence-candidates-review.md
```

只有两位独立复核者逐例确认“融合、疾病、关系同句直接成立且不是否定／比较／模型外推”后，
才可把该行的 `review_status` 升级为人工金标准并用于论文级指标。未签核候选可用于
开发期的流程测试，但不能声称为人工标注测试集。

候选进入复核前还必须通过 PMID、标题和 DOI 的身份一致性闸门。该脚本调用免费的
PubMed E-utilities，不调用 LLM；仅当 PMID 标题与图谱标题一致时，才会把 PubMed DOI
作为可自动修正的 DOI。标题不一致、未检索到 PMID 或网络失败一律不自动写回。

```bash
python agent_backend/evaluation/verify_pubmed_identity.py \
  --candidates results/agent-audit/real-evidence-candidates-20261206.jsonl \
  --email your-email@example.org \
  --report results/agent-audit/real-evidence-candidates-identity.json
```

先检查报告；确认后才显式加入 `--apply-neo4j`，它只修正已通过标题核验的 `Article.doi`，
不触及 Claim、融合—疾病关系或其他生产图谱属性。

## 失败恢复与真实使用审计

目录校验失败返回稳定的机器可读对象：`code`、`step_id`、`field` 与
`allowed_values`。运行时只允许一次基于错误对象的计划修复；第二次目录失败会返回
一次澄清问题，而不会重试到模型额度或超时耗尽。

两个审计日志从首次执行起默认写入 `results/agent-audit/`，只保存问题哈希、路由
类别、计划/错误码、数据版本和耗时，不保存原始问题、答案或结果行。按周分析：

```bash
cd agent_backend
python evaluation/analyze_semantic_audit.py \
  --semantic-plan-log results/agent-audit/semantic-query-audit.jsonl \
  --runtime-log results/agent-audit/semantic-runtime-audit.jsonl
```

若 `graph_or_rag_evidence` 长期占比高，优先接入 Neo4j DAG 步骤；若
`literature_retrieval` 占比高，优先扩展文献证据目录。连续出现的验证错误码则是补充
目录兼容性或改进规划提示词的直接依据。



