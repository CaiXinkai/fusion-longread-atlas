# 语义查询评测

`semantic_query_cases.jsonl` 是经过人工审核的问题集，覆盖事实查询、统计分析、
图谱与文献检索、改写鲁棒性、歧义、错误前提、越权 SQL 和医疗建议边界。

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

