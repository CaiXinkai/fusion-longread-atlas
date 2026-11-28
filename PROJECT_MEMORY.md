# 项目工作记忆

本文件记录当前可复用的项目事实、已完成模块和明确边界；它不是运行日志，也不保存密钥、原始样本路径或临时结果。

## 当前系统主线

- 核心数据库：标准化融合基因对、断点、异构体、样本和正常背景的只读 SQLite 数据库。
- Atlas 与前端：静态数据快照及 Fusion explorer/详情页展示。
- Agent：受控 QueryPlan、只读数据 API、图谱/RAG 证据检索和可审计运行时。
- 文献知识层：每日 PubMed 更新、融合实体标准化、神经符号 claim 分层及 Neo4j/RAG 导出。
- 功能序列层：对结构质控后的癌细胞系融合 RNA isoform 进行 ORF、同源支持和 Pfam 结构域预测。

## ORF 与结构域工作记忆

### 已完成

1. 已建立服务器端功能注释流程，入口为
   `analysis/pipeline/server_functional/run_fusion_orf_domain.slurm`。
2. 最终输入是 V4 从原始支持 reads 重比对 GRCh38 后生成的全部 `sequence_available = YES` 序列，即 `06_all_reference_projected_isoforms.fa.gz`；不使用 CTAT synthetic-contig/NR 序列或注释反推序列。
3. 使用 TransDecoder 5.7.1 枚举和选择 ORF；使用 DIAMOND 2.2.8.188 对本地 reviewed human Swiss-Prot 快照做同源搜索；使用 HMMER 3.4 / Pfam-A 做结构域扫描。
4. terminal evidence 只生成 `annotation_supported_full_length = YES/NO` 解释标签，不得过滤 ORF 输入。当前癌样本 V4 有 16,158 条样本级可用序列，应全部进入 ORF/Swiss-Prot/Pfam。
5. 早期 21,687 序列、20,182 ORF、6,891 跨断点 ORF 和 17,220 Pfam 命中来自已废弃的 synthetic-contig/注释反推序列，只作历史测试记录，不得并入当前 Atlas 正式功能注释。

### 已知边界

- 全部是序列计算预测，不能单独证明融合蛋白表达、亲本 domain 保留/破坏或功能效应。
- 当前为轻量模式，`RUN_INTERPROSCAN=0`；尚未产生 InterProScan、GO 或 pathway 注释。
- 软件精确版本、输入数据库校验和、运行日期与主机信息必须以每次运行的 `run_metadata.tsv` 为准。

详细方法与版本见
[`analysis/pipeline/server_functional/ORF_PREDICTION_METHOD.md`](analysis/pipeline/server_functional/ORF_PREDICTION_METHOD.md)。

## 维护规则

- 数据库事实、文献证据、模型输出和计算预测必须分层表达，不能互相替代。
- 任何新增可部署模块都应新增或更新相邻的 `MODULE.md`，并在 `MODULES.md` 登记。
- GitHub Pages 不作为此项目部署动作的一部分；不启用、不修改其发布设置。
