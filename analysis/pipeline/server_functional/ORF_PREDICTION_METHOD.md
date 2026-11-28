# 融合 RNA isoform 的 ORF 与 Pfam 注释方法

> **当前状态：**本文档中的软件和注释方法仍可用，但早期 21,687 条输入及其 ORF/Pfam 数量是历史测试结果。正式重跑必须使用 V4 `06_all_reference_projected_isoforms.fa.gz` 中全部 `sequence_available = YES` 的 read-supported 序列。详见 [`../mature_isoform/README.md`](../mature_isoform/README.md)。

## 目的与输入

本流程针对癌细胞系中已成功进行 V4 raw-read/GRCh38 重建的 fusion RNA isoform 序列进行编码潜能注释。正式输入是 `06_all_reference_projected_isoforms.fa.gz`，包含全部 `sequence_available = YES` 的 HQ 和 low-support observed-span 序列。`annotation_supported_full_length` 只作结果解释标签，不作为 ORF 输入过滤条件。流程输出预测 ORF、与融合断点的相对关系、NMD 倾向、Swiss-Prot 同源支持和 Pfam 保守结构域注释。

本流程的结果为**序列层面的计算预测**，不能单独作为融合蛋白表达、亲本结构域保留/破坏或功能效应的实验证据。

## 软件与数据库版本

| 类别 | 软件/数据库 | 本次使用版本或快照 | 用途 |
| --- | --- | --- | --- |
| ORF 预测 | TransDecoder | 5.7.1 | 候选长 ORF 枚举及最终编码区选择 |
| 蛋白同源搜索 | DIAMOND | 2.2.8.188 | 候选 ORF 对人类 Swiss-Prot 的 `blastp` 搜索 |
| 结构域扫描 | HMMER / `hmmscan` | 3.4 | 候选 ORF 对 Pfam-A profile HMM 的扫描 |
| 运行环境 | Python | 3.11 | 输入规范化、融合断点/NMD 注释及结果整理 |
| 同源数据库 | UniProt reviewed human Swiss-Prot | 本地轻量快照，20,416 条蛋白序列 | 人类已审校蛋白同源支持 |
| 结构域数据库 | Pfam-A profile HMM | 本地轻量快照，30,134 个 HMM | 保守蛋白结构域注释 |

软件由 `fusion-functional` Conda 环境提供。数据库 FASTA/HMM 的精确 MD5、实际命令返回的软件版本、运行日期、线程数和主机名记录于每次运行的 `13.orf_domain/final/run_metadata.tsv`，应与本方法文档一并保存以保证可追溯性。Pfam-A 与 Swiss-Prot 使用的是 2026-10-17 下载并建立索引的本地快照；因轻量部署未安装或运行 InterProScan。

## 分析步骤

1. **输入序列规范化**：将通过结构质控的融合 isoform FASTA 转换为 TransDecoder 可用的紧凑临时 ID，并保存原始 isoform ID 映射表。原始融合断点位置和外显子块信息保持在独立 manifest 中。
2. **候选长 ORF 枚举**：运行 `TransDecoder.LongOrfs -m 50`，枚举长度不少于 50 nt 的候选 ORF。
3. **人类蛋白同源支持**：使用 `DIAMOND blastp --sensitive` 将候选 ORF 肽段搜索至 reviewed human Swiss-Prot，参数为 `--evalue 1e-5 --max-target-seqs 5`。
4. **Pfam 结构域扫描**：使用 `hmmscan --cut_ga` 对候选 ORF 肽段扫描 Pfam-A。`--cut_ga` 使用 Pfam 模型提供的 gathering threshold，而非人为统一 E-value 阈值。
5. **最终 ORF 选择**：运行 `TransDecoder.Predict`，并以 Swiss-Prot 命中和 Pfam domain 命中作为证据，参数为 `--retain_blastp_hits`、`--retain_pfam_hits` 和 `--single_best_only`；每个融合 isoform 保留一个最佳预测 ORF。
6. **融合相关注释**：将预测 CDS 坐标投影回融合 RNA 序列，标注 ORF 是否跨越融合断点；对跨断点 ORF 计算 5' 端贡献编码碱基数模 3 的 junction phase。基于投影外显子块和 55-nt 规则给出 `NMD_LIKELY`、`NMD_UNLIKELY` 或 `NMD_UNCERTAIN` 倾向。
7. **严格亲本 CDS 读框判定**：仅对跨 RNA 融合断点的预测 ORF，使用重建阶段选定的左右端转录本及匹配的 GENCODE v44 注释，将左侧融合面对的最后一个碱基和右侧融合面对的第一个碱基投影到各自亲本 CDS。若二者的 CDS phase 相同，标为 `IN_FRAME`；不同则标为 `FRAME_SHIFT`。任一端无可用转录本、无 CDS 或 RNA junction 不在亲本 CDS 内时，标为 `UNRESOLVED`，不强行归入 frameshift。
8. **结果导出与数据库整合**：输出每个预测 ORF 的 CDS 坐标、长度、断点覆盖状态、junction phase、严格亲本 CDS 读框状态、NMD 状态、Swiss-Prot 命中和 Pfam domain；仅对最终选中的 ORF 保留 Pfam 命中。数据库详情页中的 ORF 蛋白序列由预测 CDS 翻译而来，融合断点以颜色分界标记，Pfam 覆盖的氨基酸以粗体显示。

## 历史运行结果（不得导入当前正式数据库）

| 指标 | 数量 |
| --- | ---: |
| 结构质控后输入融合 isoform | 21,687 |
| 最终预测 ORF | 20,182 |
| 跨融合断点 ORF | 6,891 |
| 未跨融合断点 ORF | 13,291 |
| 最终 ORF 上的 Pfam domain 命中 | 17,220 |
| 可严格判定亲本 CDS 读框的跨断点 ORF | 796 |
| `IN_FRAME` | 413 |
| `FRAME_SHIFT` | 383 |
| `UNRESOLVED`（跨断点 ORF） | 6,095 |

这些数量来自早期 synthetic-contig/注释反推序列，仅作流程历史和软件验证记录。不得与 V4 序列重跑结果混合，也不得导入当前 Atlas 正式数据库。正式 V4 ORF/domain 数量应在新一轮全部 `sequence_available = YES` 序列运行完成后回填。

流程以轻量模式运行（`RUN_INTERPROSCAN=0`），故未产生 InterProScan、GO 或 pathway 注释。Pfam 命中描述的是预测融合 ORF 上可识别的 domain，不应被解释为两个亲本蛋白 domain 的“保留”或“破坏”结论。

## 关键输出

- `13.orf_domain/final/fusion_orf_annotation.tsv.gz`：最终 ORF、断点、junction phase、NMD 与同源支持注释。
- `13.orf_domain/final/fusion_junction_orfs.pep.fa`：跨融合断点 ORF 的预测蛋白序列。
- `13.orf_domain/final/fusion_junction_orfs.cds.fa`：跨融合断点 ORF 的预测 CDS 序列。
- `13.orf_domain/domains/longest_orfs.pfam.domtblout`：所有候选长 ORF 的 Pfam domain 表。
- `13.orf_domain/final/run_metadata.tsv`：软件版本、数据库 MD5 和本次运行元数据。
- `13.orf_domain/final/fusion_functional_annotations.tsv`：导入 Atlas 数据库的 provenance-ready 注释表。
- `13.orf_domain/final/fusion_orf_parental_cds_frame.tsv`：亲本 CDS 相位映射、严格 in-frame/frameshift 判定及不可判定原因。
