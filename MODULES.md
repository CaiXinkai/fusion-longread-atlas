# 模块索引

本索引覆盖当前持续维护的主要代码与部署模块。`archive/`、历史压缩包、虚拟环境、生成数据、结果目录和各单独 Skill 的 `SKILL.md` 不重复列为独立模块。

每份模块说明均按同一数据契约描述：**输入**（进入模块的数据与元数据）、**工具与计算逻辑**（程序、模型或规则）、**输出**（数据产品与消费者）和**成立原则/过滤条件**（何时接受、降级或拒绝结果）。因此它既是功能说明，也是维护与审计边界。

| 模块 | 说明 |
| --- | --- |
| [`analysis/database`](analysis/database/MODULE.md) | 规范化 SQLite 核心、证据图和数据库契约 |
| [`analysis/pipeline/core`](analysis/pipeline/core/MODULE.md) | 原始长读长结果至 Atlas 数据库的主生产流水线 |
| [`analysis/pipeline/statistics`](analysis/pipeline/statistics/MODULE.md) | 统计图与正常样本结果展示脚本 |
| [`analysis/pipeline/literature_knowledge`](analysis/pipeline/literature_knowledge/MODULE.md) | 每日文献、知识图谱、RAG 和神经符号证据处理 |
| [`analysis/pipeline/server_functional`](analysis/pipeline/server_functional/MODULE.md) | 融合 RNA ORF、同源和 Pfam 功能预测 |
| [`agent_backend`](agent_backend/MODULE.md) | Agent 运行时、受控规划和回答编排 |
| [`agent_backend/data_api`](agent_backend/data_api/MODULE.md) | 只读 API、语义目录、缓存和审计 |
| [`agent_backend/rag`](agent_backend/rag/MODULE.md) | Neo4j 混合检索与证据元数据返回 |
| [`agent_backend/nl2sql`](agent_backend/nl2sql/MODULE.md) | 受限自然语言统计计划、验证和参数化执行 |
| [`agent_backend/skills`](agent_backend/skills/MODULE.md) | 经过审查的工具契约与 Skill 注册目录 |
| [`agent_backend/evaluation`](agent_backend/evaluation/MODULE.md) | 路由、语义计划与审计指标评测 |
| [`agent_backend/deployment`](agent_backend/deployment/MODULE.md) | 私有部署、缓存生命周期、数据库更新和健康检查 |
| [`docs`](docs/MODULE.md) | 静态 Atlas 前端及其数据加载契约 |

全局工作记忆见 [`PROJECT_MEMORY.md`](PROJECT_MEMORY.md)。
