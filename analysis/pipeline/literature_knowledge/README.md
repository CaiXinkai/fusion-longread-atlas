# 融合基因/融合 RNA 文献知识管线

该模块用 Nextflow 管理“检索 → 元数据整理 → 合法全文获取 → 文档解析 → 段落化 → 实体/关系与 Claim 抽取 → SQLite 建库 → 来源和许可审计”。它与现有长读长观测数据库分离，避免把文献报道误当成样本证据。

主要输出还包括 `passages.jsonl`。知识库 schema 0.3.0 将章节/段落保存到 `passage` 表，并把 Claim 连接到 `passage_id`、章节、实验设计、模型系统、比较对象、结局、证据强度和上下文质量。所有结果仍是“文中提及/候选主张”，不自动表示致病性或因果性。

`literature_claim` 在原始 mention 上增加 polarity、certainty、discourse role 和 evidence type。功能实验候选必须同时包含干预和可测结果；只出现“增殖/迁移”等结果词不会被升级为功能实验。规则输出始终是 `CANDIDATE`；只有人工审核接受后才能导出为核心库 `LITERATURE_CLAIM`。

## 上下文实体：离线候选、标准化与硬闸门

癌种、通路和药物不再把任意共现的自由文本直接当作融合属性。默认规则流程完全离线，使用版本化的
`resources/context_ontology.tsv` 做精确别名匹配，并为每个候选保留原文字符 span、标准 ID、判定码和原句。
只有同时满足下列条件的候选才会生成 `CONTEXT_EVIDENCE` 的 `CANDIDATE` Claim：

- 与融合在同一原句中，且存在可定位的融合与实体 span；
- 术语能够映射到受控本体 ID；
- 不处于否定、推测、基因全称（例如 *anaplastic lymphoma kinase*）或共病/病史语境；
- 通路必须是已命名的受控术语；药物还必须有明确的治疗/靶向关系词。

所有接受和拒绝的上下文候选都写入 `context_admission_audit.jsonl`。拒绝不等于原文不存在，而是表示它不符合“该融合的结构化背景”准入条件。默认不会下载模型、调用 LLM 或调用任何付费 API。

若今后引入本地微调的 PubMedBERT、BioLinkBERT 或 DeBERTa span 模型，它只能产生**候选 span**；候选仍必须经过同一本体和硬闸门，且不能直接写入事实层。LLM 仅可用于人工审核队列的别名建议或失败样例解释，必须输出 quote 与 JSON schema，不能替代来源证据。

## 环境与离线验收

需要 Nextflow `>=24.10`、Java 17+、Python 3.10+。PDF 解析任选 GROBID、Poppler `pdftotext` 或 `pypdf`。当前机器的 Java 8 不满足新版 Nextflow 要求，切换到 Java 17/21 后运行：

```bash
nextflow run analysis/pipeline/literature_knowledge/main.nf -c analysis/pipeline/literature_knowledge/nextflow.config -profile fixture
```

未安装 Nextflow 时，可验收全部 Python 阶段：

```powershell
powershell -ExecutionPolicy Bypass -File analysis/pipeline/literature_knowledge/run_fixture.ps1
```

## 正式检索

Europe PMC 用于检索及 PMC 开放全文，Crossref 补充 DOI 元数据。没有 PMC 全文时，设置联系邮箱后才查询 Unpaywall；只下载带明确许可的开放 PDF，其余记录保留题录/摘要。

```bash
nextflow run analysis/pipeline/literature_knowledge/main.nf \
  -c analysis/pipeline/literature_knowledge/nextflow.config \
  --query '(fusion gene OR fusion RNA) AND (cancer OR carcinoma)' \
  --max_results 500 --email 'researcher@example.edu' \
  --outdir results/fusion-literature-2026-11-03
```

本地 GROBID 增加 `--grobid_url 'http://127.0.0.1:8070'`。

`resources/gene_dictionary.tsv` 是小型示例。正式运行应替换为带版本的 HGNC 导出，并保留 `symbol / standard_id / gene_type / aliases` 四列。后续可新增 process 接入 PubTator Central、BERN2 或领域模型，但仍需输出实体、关系、证据原句、模型版本及来源。

人工审查 `fusion_annotations.tsv` 后，可用 `analysis/pipeline/core/16_import_external_annotations.py` 导入核心数据库副本。单篇许可真值位于知识库 `article` 和 `acquisition` 表，不能用汇总许可替代。

## Agent 接入

审核或自动过滤后的 `LITERATURE_MENTION` 导入 schema 1.4 数据库后，内部数据
API 通过 `GET /api/v1/literature/{gene_pair_id}` 返回有界的文献原句、DOI/PMID、
许可、来源版本和审核状态。`agent_backend/skills/literature-evidence` 为自然语言
问题提供对应 Skill，例如“BCR-ABL1 有哪些文献证据？”。自动保留记录必须显示为
`AUTO_KEEP_MENTION`，不得解释为人工确认、功能验证、致病性或临床证据。

`GET /api/v1/literature-understanding/{gene_pair_id}` 和
`agent_backend/skills/literature-understanding` 用于综合问题。接口按证据类型分组，
报告段落上下文覆盖率、人工审核覆盖率、功能解释就绪度和候选方向一致性。
只有具备段落、实验设计、结果并经人工接受的功能 Claim 才允许进入机制层总结；
否则 Agent 必须明确说明它只能总结提及、检测或关联候选。

## Claim 审核

```bash
python analysis/pipeline/literature_knowledge/bin/export_claim_review_queue.py \
  --database results/fusion-literature/literature_knowledge.sqlite \
  --output results/fusion-literature/claim_review.tsv

# 人工填写 review_status=HUMAN_ACCEPT/HUMAN_REJECT 后：
python analysis/pipeline/literature_knowledge/bin/export_reviewed_claims.py \
  --input results/fusion-literature/claim_review.tsv \
  --output results/fusion-literature/reviewed_claim_annotations.tsv
```

审核后的 TSV 继续使用 `analysis/pipeline/core/16_import_external_annotations.py`
导入数据库副本，并使用新的 `source_id` 和版本号。

## 每日 PubMed 增量更新

每日模式使用 PubMed E-utilities 的 `EDAT` 日期窗口分页检索，保存所有筛选状态到
独立的 `daily_updates.sqlite`，并将保留记录继续送入同一套全文获取、解析、Claim
抽取和知识库构建流程。默认使用可复现的规则初筛；配置 `DEEPSEEK_API_KEY` 后可用
`--screen_provider deepseek` 对题名和摘要进行相关性判断及中英文摘要生成。模型失败时
记录 `SCREEN_ERROR_FALLBACK_*`，同时回退到规则筛选，避免静默遗漏。

```bash
nextflow run analysis/pipeline/literature_knowledge/main.nf \
  -c analysis/pipeline/literature_knowledge/nextflow.config \
  --daily true \
  --date_from 2026-11-03 \
  --date_to 2026-11-04 \
  --query '(cancer[Title/Abstract] OR tumor*[Title/Abstract] OR tumour*[Title/Abstract] OR neoplasm*[Title/Abstract]) AND ("fusion gene*"[Title/Abstract] OR "fusion RNA*"[Title/Abstract] OR "fusion transcript*"[Title/Abstract] OR "chimeric gene*"[Title/Abstract] OR "chimeric RNA*"[Title/Abstract] OR "chimeric transcript*"[Title/Abstract])' \
  --max_results 0 \
  --screen_provider rules \
  --email 'name@example.edu' \
  --outdir results/fusion-literature-daily-20261104
```

`--max_results 0` 表示不设置数量上限，程序会按 PubMed 返回总数持续分页；正整数仅
用于测试或受控抽样。生产脚本会把每次筛选结果幂等合并到长期
`results/literature-daily/daily_updates.sqlite`，同时把本批经过验证的知识投影增量
MERGE 到 Neo4j。SQLite 核心发布库仍不会被定时任务覆盖。

语料级问题可调用 `GET /api/v1/literature-gene-pairs?limit=100`，或使用
`literature-gene-pairs` Skill 回答“目前的文献涉及哪些基因对”。返回计数代表导入
注释和来源记录，不代表独立实验数量。

服务器可安装仓库内的用户级 systemd timer：

```bash
mkdir -p ~/.config/pc-fria ~/.config/systemd/user
cat > ~/.config/pc-fria/literature-daily.env <<'EOF'
NCBI_CONTACT_EMAIL=your-real-email@example.edu
LITERATURE_SCREEN_PROVIDER=rules
LITERATURE_DAILY_MAX_RESULTS=0
LITERATURE_NEO4J_EXPORT=true
LITERATURE_DAILY_DATABASE=/home/cxk/fusion-longread-atlas-src/results/literature-daily/daily_updates.sqlite
LITERATURE_GENE_DICTIONARY=/home/cxk/Fusion_longread/resources/hgnc-20261103/hgnc_gene_dictionary.tsv
PC_FRIA_PROJECT_ROOT=/home/cxk/fusion-longread-atlas-src
NEO4J_URI=bolt://127.0.0.1:7687
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=replace-with-your-existing-password
RAG_EMBEDDING_MODEL=bge-m3
FUSION_DATABASE=/data4/cxk/PC-FRIA_database/incoming/fusion_longread_core.sqlite
EOF
chmod 600 ~/.config/pc-fria/literature-daily.env

bash analysis/pipeline/literature_knowledge/deployment/install_user_daily_timer.sh
```

该 unit 不依赖管理员权限或系统级 Neo4j unit：它会在当前用户下使用
`$HOME/bin/nextflow`、`$HOME/fusion-agent-env` 和 `$HOME/neo4j-pc-fria`。如路径不同，
可在 `literature-daily.env` 中设置 `NEXTFLOW_BIN`、`JAVA_HOME`、`NEO4J_BIN`。
安装或升级后可用 `systemctl --user start pc-fria-literature-daily.service` 手动验证，
再用 `journalctl --user -u pc-fria-literature-daily.service -f` 观察运行日志。

### 每日更新的检测、启用与日志

`pc-fria-literature-daily.service` 是一次性任务：正常完成后会显示
`inactive (dead)` 和 `status=0/SUCCESS`。是否会在后续每天自动运行，应以 timer
的状态而非 service 的运行状态为准：

```bash
# 检查是否已启用、是否处于等待状态，以及下一次和上一次触发时间。
systemctl --user status pc-fria-literature-daily.timer --no-pager
systemctl --user list-timers --all | grep pc-fria-literature-daily

# 查看最近一次任务；status=0/SUCCESS 表示任务完成。
systemctl --user status pc-fria-literature-daily.service --no-pager
journalctl --user -u pc-fria-literature-daily.service -n 80 --no-pager
```

timer 的正确状态为 `Active: active (waiting)`，并显示非空的 `Trigger`/`NEXT`。
如果状态为 `inactive (dead)` 或 `Trigger: n/a`，重新启用即可：

```bash
systemctl --user enable --now pc-fria-literature-daily.timer
systemctl --user status pc-fria-literature-daily.timer --no-pager
```

需要立即运行一次而不等待下一个日程时：

```bash
systemctl --user start pc-fria-literature-daily.service
journalctl --user -u pc-fria-literature-daily.service -f
```

### 修正已入库文献的出版日期

PubMed 的期刊卷期日期可能只包含年份或月份；网页层为可排序展示会把缺失的
月份/日期规范化成 `01-01` 或当月 `01`。采集器会优先使用 PubMed
`ArticleDate` 的电子出版日期。对于已经入库的旧记录，可运行下面的免费、
仅元数据回填任务；它不调用 LLM，不重新筛选文献，也不下载病例图像：

```bash
cd ~/fusion-longread-atlas-src
python analysis/pipeline/literature_knowledge/bin/refresh_daily_publication_dates.py \
  --database results/literature-daily/daily_updates.sqlite \
  --email caixinkai2003@163.com \
  --only-incomplete-or-future \
  --report results/literature-daily/publication-date-refresh-report.json

# 同步已存在的知识图谱 Article 节点；该步骤需要本机 Neo4j 密码，
# 不会发送任何内容给第三方，也不运行模型。
NEO4J_PASSWORD='本机 Neo4j 密码' \
python analysis/pipeline/literature_knowledge/bin/apply_publication_date_refresh_to_neo4j.py \
  --report results/literature-daily/publication-date-refresh-report.json

systemctl --user restart pc-fria-data-api.service
systemctl --user restart pc-fria-agent.service
```

回填完成后可检查 `publication-date-refresh-report.json` 中的 `updated` 和
每条日期变更。该任务只访问 PubMed/NCBI 的公开元数据服务。

如果报告在 Neo4j 同步前被后续回填运行覆盖，可不访问网络地重建同步报告：

```bash
python analysis/pipeline/literature_knowledge/bin/refresh_daily_publication_dates.py \
  --database results/literature-daily/daily_updates.sqlite \
  --report-current-article-dates \
  --report results/literature-daily/publication-date-refresh-report.json
```

若 PubMed 未提供文章级电子出版日期，且期刊卷期日期不完整，可用 DOI 向免费
Crossref 元数据服务补充其 `published-online` 日期。该步骤会对候选 DOI 逐个发出
公开查询，通常需要数分钟；不调用模型或付费 API：

```bash
python analysis/pipeline/literature_knowledge/bin/refresh_daily_publication_dates.py \
  --database results/literature-daily/daily_updates.sqlite \
  --email caixinkai2003@163.com \
  --crossref-fallback \
  --report results/literature-daily/publication-date-crossref-report.json
```

**费用提醒：** timer 本身不产生费用。使用本 README 示例中的
`LITERATURE_SCREEN_PROVIDER=rules` 时不调用付费大模型 API；如改为 `deepseek`，
则会按该 API 提供方的计费规则产生费用。

Agent 服务需设置 `LITERATURE_DAILY_DATABASE` 指向上述长期索引；首页通过只读
`GET /api/daily-literature` 展示相关记录，并可独立切换中英文摘要。首次建立完整语料
可把 `--date_from` 设为 `1900-01-01`、`--date_to` 设为当天并保持
`--max_results 0`，完成后每日 timer 只处理 EDAT 增量窗口。

如需 DeepSeek 初筛，将 `LITERATURE_SCREEN_PROVIDER` 改为 `deepseek`，并确保该服务的
环境文件能读取 `DEEPSEEK_API_KEY`。定时任务只产生经验证的版本化输出，不直接修改
生产核心数据库；这是为了避免一次错误筛选覆盖正式图谱。

## Neo4j 混合图 RAG

SQLite 仍是版本化、可审计的发布真源；Neo4j 是可重建的检索投影。投影包含
`Article`、`Passage`、`Entity`、`Claim` 和 `KnowledgeRelease`，以及文章—段落、
文章—实体、文章—Claim、Claim—实体和抽取关系。段落同时建立全文索引与向量索引，
检索时使用 reciprocal-rank fusion 合并两路候选，再扩展文章的实体与 Claim 邻域。

```bash
cd analysis/pipeline/literature_knowledge/neo4j
export NEO4J_PASSWORD='replace-with-a-long-random-password'
docker compose up -d

ollama pull bge-m3
python -m pip install -r ../requirements-rag.txt

cd ~/fusion-longread-atlas-src
export NEO4J_URI=bolt://127.0.0.1:7687
export NEO4J_USERNAME=neo4j
export NEO4J_PASSWORD='replace-with-a-long-random-password'
export RAG_EMBEDDING_MODEL=bge-m3

python analysis/pipeline/literature_knowledge/bin/export_neo4j.py \
  --database results/fusion-literature/literature_knowledge.sqlite \
  --core-database /data4/cxk/PC-FRIA_database/incoming/fusion_longread_core.sqlite \
  --report results/fusion-literature/neo4j_export_report.json
```

也可在 Nextflow 中增加 `--neo4j_export true`，使验证后的文献知识库自动刷新 Neo4j
投影。启用 Data API 检索需设置 `RAG_ENABLED=true`，重启 Data API 与 Agent，然后由
`fusion-rag-search` Skill 调用 `POST /api/v1/rag/search`。Neo4j 的 7474/7687 端口在
Compose 中仅绑定 `127.0.0.1`；浏览器和语言模型均不会获得 Neo4j 密码或任意 Cypher
权限。

