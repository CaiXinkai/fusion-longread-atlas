# Fusion RNA isoform 序列获取终版流程

本目录固化当前确定的 fusion RNA isoform 序列获取、完整性标注和 ORF/domain 分析原则。

## 核心结论

1. CTAT synthetic fusion contig 和 CTAT NR FASTA 不直接作为最终成熟 RNA 序列。
2. 只从归属到 HC isoform 的原始支持 reads 出发，重比对到 GRCh38，并按真实基因组 exon chain 重建。
3. V4 `PASS` 序列统一记为 `sequence_available = YES`。
4. 50 bp terminal/CDS 审计只生成 `annotation_supported_full_length = YES/NO`，不删除序列。
5. ORF、Swiss-Prot 和 Pfam 对全部 `sequence_available = YES` 序列运行，不以 terminal 标签过滤。

## 1. 输入

每个样本需保留：

```text
fusion_isoforms.raw_reads.fa
fusion_isoform_read_support.tsv
fusion_isoforms.nr_metadata.tsv
fusion_isoforms.raw_manifest.tsv
ctat-LR-fusion.fusion_predictions.preliminary.tsv
```

队列级输入：

```text
01_high_confidence_isoform_sample_calls.tsv.gz
GRCh38 reference FASTA + .fai
GENCODE v44 GTF
```

`01_prepare_rawread_reconstruction_bundle.py` 检查这些文件、字段和样本完整性，但不上传数据。

## 2. V4 raw-read 重建

当前 V4 实现位于：

```text
analysis/pipeline/archive/legacy_sequences/06.build_reference_projected_fusion_sequences.py
```

该脚本仍是当前生产级序列重建实现；`archive/legacy_sequences` 目录名只是历史布局，不表示应改用旧的 synthetic-contig 序列。

对每个样本级 HC isoform：

1. 通过 NR metadata 唯一关联到 CTAT NR isoform。
2. 从 `support_raw_ids` 取回原始 fusion candidate reads。
3. 使用 splice-aware minimap2 重比对到 GRCh38；不使用 `-uf`/`-ur` 固定方向。
4. 要求同一 read 在左右亲本断点附近都存在合格比对，且满足 MAPQ、identity、最小侧长和转录方向。
5. 排除强竞争性额外比对和基因组定位歧义。
6. 按左右亲本的 internal genomic junction chain 聚类 clean reads。
7. 只在主导 chain 比例 `>=0.60` 时生成序列。
8. 选择 terminal boundaries 最接近中位数的 medoid read，从 GRCh38 提取 read-supported exon blocks。
9. 负链 block 反向互补，按转录方向排序，两个亲本只拼接一次。

### 断点原则

- strict/internal-boundary read 使用 CTAT 声明断点作为序列拼接边界。
- 不能因最近 CIGAR block boundary 相差 1–2 nt 就改写断点，否则可能人工制造 frameshift。
- 只有 21–100 bp 的偏移由至少 2 条独立 read 在同一位置重复支持时，才可使用 reproducible extended-anchor rescue 边界。

### 序列等级

| 等级 | 条件 |
|---|---|
| `HQ_REFERENCE_PROJECTED` | 主导链 reads >=3；主导比例 >=0.80；median identity >=0.90 |
| `REFERENCE_PROJECTED_LOW_SUPPORT` | 成功重建，但未同时达到全部 HQ 门槛 |
| `FAILED` | 无可靠双断点 read、无主导 genomic chain，或 NR 归属不唯一 |

HQ 和 low-support 都属于 `sequence_available = YES`；质量等级用于解释，不是 ORF 输入开关。

### 主要输出

```text
06_reference_projected_isoform_audit.tsv.gz
06_support_read_projection_audit.tsv.gz
06_all_reference_projected_isoforms.fa.gz
06_hq_reference_projected_isoforms.fa.gz
06_best_hc_isoform_reference_sequences.fa.gz
06_best_hc_isoform_reference_sequence_audit.tsv.gz
06_summary.json
```

`06_all_reference_projected_isoforms.fa.gz` 是全部 `sequence_available = YES` 的样本级序列，也是 ORF/domain 的正式输入。

## 3. 跨样本代表序列

同一标准化 HC isoform 在多个样本成功重建时，保留所有样本级序列，另外选择一条跨样本代表。

排序优先级：

1. `HQ_REFERENCE_PROJECTED` 优先。
2. `STRICT_ALIGNMENT_END` 优先于 internal-boundary 和 extended rescue。
3. 主导链支持 reads 更多。
4. 主导链比例更高。
5. median alignment identity 更高。
6. 序列长度更接近该 isoform 全部成功样本的中位长度。
7. 样本 ID 作为确定性 tie-breaker。

该代表序列是 reference-projected observed-span RNA，不是对 reads 做 consensus，也不是无条件的全长 RNA 声明。

## 4. 50 bp annotation terminal 审计

`08_audit_fusion_terminal_evidence.py` 对每条 V4 `PASS` 序列检查同一条 clean junction-spanning read 是否：

1. 左端距左亲本 GENCODE TSS <=50 bp；
2. 右端距右亲本 GENCODE TTS <=50 bp；
3. 覆盖左亲本 CDS start 与右亲本 CDS stop；
4. 每一侧的 terminal 和 CDS 边界属于同一条亲本 GENCODE transcript。

数据库最终只需两个序列字段：

```text
sequence_available = YES / NO
annotation_supported_full_length = YES / NO
```

`annotation_supported_full_length = YES` 仅对应 `TERMINAL_AND_CDS_SPAN_SUPPORTED`。其他 terminal tier 保留在内部审计表中，不作为新的网站层级。

该标签是“注释端点支持的全长候选”，不是 5' cap、poly(A)、primer 或 FLNC 物理证据。未达到该标签不表示序列无效，也不排除替代 TSS/TTS。

## 5. ORF、Swiss-Prot 和 Pfam

正式输入：

```text
06_all_reference_projected_isoforms.fa.gz
```

不能只对 HQ 或 `annotation_supported_full_length = YES` 子集运行。terminal 标签只用于解释 ORF 是否位于注释端点支持的全长候选 RNA 上。

```bash
bash analysis/pipeline/mature_isoform/03_run_observed_span_orf_domain.sh \
  --fasta RUN_DIR/06_all_reference_projected_isoforms.fa.gz \
  --work-dir RUN_DIR/09_all_sequence_orf_domain \
  --pfam /path/to/Pfam-A.hmm \
  --swissprot /path/to/uniprot_sprot_human.dmnd \
  --threads 16 \
  --min-aa 100
```

ORF 结果统一解释为：

```text
ORF candidate on read-supported fusion RNA sequence
```

只有 `annotation_supported_full_length = YES` 时，才可额外表述为“注释端点支持的全长候选 RNA 上的 ORF”。

## 6. 不应再使用的口径

- 不将 CTAT synthetic-contig 序列直接作为成熟 fusion RNA。
- 不以注释补全未被 raw read 覆盖的转录本末端。
- 不将 `HQ_REFERENCE_PROJECTED` 自动等同于全长。
- 不用 terminal evidence 删除 ORF 输入。
- 不将 `NO_READ_SUPPORTED_SEQUENCE` 解释为 fusion 事件不存在。
- 不将早期 synthetic-contig/注释反推序列的 ORF 并入正式数据库。
