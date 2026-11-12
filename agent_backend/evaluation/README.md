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



