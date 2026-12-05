# 序列工具与 Genome Browser 实施审计

## 现状与边界

本审计基于当前仓库快照，而不是假设中的上游产物。原页面名为 BLAST，实际由
`tools.js` 下载 64 个 JSON 分片，在浏览器内按共享 k-mer 覆盖率排序；它不计算
局部比对、E-value 或 bit score，因此已从用户界面和运行路径移除。序列 JSON
仍保留，继续作为引物工具输入和 BLAST 建库的发布源，不作为浏览器端相似性索引。

当前发布数据具备：GRCh38 断点染色体/位置/链、选定基因/转录本的 exon 模型、
样本级异构体和 read support，以及部分通过质控的融合 RNA 代表序列。它不具备
可直接加载的参考序列配置、全量 GFF3/BED/bigBed、覆盖度 bigWig、read alignment
BAM/CRAM 或经过发布校验的融合弧线轨道包。序列重建与 ORF 属于上游任务；本模块
只消费其版本化发布结果。

## 轻量 BLAST 契约

- 搜索对象：单条 20–10,000 nt IUPAC DNA/RNA FASTA，对版本化的已发布代表性
  融合 RNA 核酸序列库执行 `blastn`，检索双链；不提供蛋白搜索。
- 小于 50 nt 使用 `blastn-short`，其余使用 `megablast`；最多返回 100 个 subject，
  每个 subject 一个 HSP。默认每次查询 1 个 BLAST 线程、超时 15 秒、并发 2、标准输出上限 2 MB，均可由部署
  环境变量进一步收紧。
- 输出包含 subject/isoform/sequence/gene-pair 标识、identity、alignment length、
  query coverage、E-value、bit score、方向、两端坐标和局部比对字符串。
- 后端只调用固定的 `blastn` 参数表，`shell=False`，查询经 stdin 传入；数据库路径
  只来自部署配置。请求不能指定程序、参数或文件路径。

建库命令示例：

```bash
python analysis/pipeline/core/12_build_sequence_blast_db.py \
  --source docs/data/sample-reconstructed-details \
  --catalog docs/data/genome-browser/isoforms.json \
  --output /data4/cxk/PC-FRIA_database/releases/<release>/blast \
  --release-id <release>
```

脚本按稳定 `sequenceId` 去除重复发布记录，生成 BLAST 数据库和 `manifest.json`，记录 UTC 构建时间、release ID、每个源
分片 SHA-256、subject 到发布序列及 gene-pair 标识的映射。它拒绝覆盖既有目录。部署时先在新版本
目录构建并验证，再将 `runtime/blast/current`（或环境变量路径）原子切换到该目录；
回滚只需切回上一个 release。不得在运行服务使用的目录内原地重建。

候选 release 上线前可用 `agent_backend/deployment/check_blast_release.py` 对真实数据库执行
非敏感 smoke query；只有 manifest 可加载、BLAST 返回命中且输出 release ID 一致时才允许切换。

服务器依赖 NCBI BLAST+（`blastn`、`makeblastdb`）。推荐由管理员用服务器既有包
管理器安装并固定版本，或将官方 BLAST+ 压缩包解压到版本目录并设置
`FUSION_BLASTN`；安装前后分别记录 `blastn -version`。生产环境已部署 BLAST+ 2.17.0，
正式库 release 为 `20261203-blast-v2`，包含 21,487 条去重序列；在线 Agent 已通过
状态检查、真实查询 smoke test 和 HTTP 端到端命中验证。后续发布仍须按上述候选验证、
原子切换和可回滚流程执行，不能直接覆盖当前 release。

## Genome Browser 方案比较

| 方案 | 优点 | 主要限制 | 当前判断 |
| --- | --- | --- | --- |
| JBrowse 2 | 私有/离线部署成熟，轨道与插件生态完整，可扩展线性、弧线和 synteny 视图 | 初始配置和轨道构建较重；跨染色体融合需插件或双区域/弧线专用视图 | 当前已采用的正式浏览组件 |
| IGV.js | 单页嵌入轻、API 简洁、BAM/CRAM/bigWig/GFF 支持成熟 | 融合跨基因座叙事和双区域联动需自定义外层组件 | 最快的只读局部浏览原型 |
| 自定义局部浏览器 | 与详情页和融合断点表达最贴合，资源最小 | 通用轨道能力、坐标导航、格式兼容和长期维护成本最高 | 仅适合融合专用补充视图，不替代 Genome Browser |

推荐路线是 JBrowse 2 作为正式基因组轨道浏览器，同时保留融合专用的双基因座/
弧线视图。传统浏览器负责每个基因座的参考、gene/transcript/exon、coverage/read
alignment；跨染色体连接、方向和融合 RNA 结构由专用视图表达，不能伪装成一个
连续基因组区间。

## 数据契约与分阶段验收

第一阶段（轻量原型已发布）：

- 锁定 `assembly=GRCh38` 及参考 FASTA、`.fai`、染色体命名和校验和。
- 导出带 release ID 的 gene/transcript/exon GFF3 或 BED12；所有坐标明确 0/1-based。
- 导出融合 BEDPE：稳定 gene-pair/breakpoint/isoform ID、两端 chr/start/end/strand、
  sample、support reads、证据等级和来源 release；校验两端均在参考 contig 范围内。
- 已以 `SRR30947497` 的 HQ `EML4--ALK` 为首个真实样例，发布融合候选 reads 的
  坐标排序 BAM/BAI、断点元数据和两个亲本基因座的 JBrowse 2 线性视图。
- Agent 通过固定、只读、支持 byte range 的接口提供与重比对一致的 GRCh38 FASTA/FAI；
  浏览器不依赖外部 genome registry。
- 当前轨道不是全转录组 coverage；后续样例必须按同一发布契约生成，不得直接暴露原始 SAM。

第二阶段（需要上游对齐/轨道产物）：

- 每样本或聚合的排序、索引 BAM/CRAM，以及 coverage bigWig；明确隐私与访问范围。
- 异构体结构轨道须来自发布后的重建结果，并通过链、exon、断点和序列版本一致性检查。
- 隔离部署 JBrowse 2，完成至少同染色体与跨染色体各一例验收、资源上限和回滚测试。

第三阶段：详情页深链、双区域联动和融合弧线视图；验证不存在坐标体系偏移、错误
partner 顺序或把 read support 当作表达定量。缺少参考资产、正式轨道导出器和发布
校验前，不将演示数据标记为正式浏览器功能。
