# 融合 RNA ORF 与结构域预测模块

## 输入

- 结构质控通过的癌细胞系融合 RNA isoform FASTA。
- 每条 isoform 的融合断点、外显子块、方向、原始 ID 映射；local reviewed human Swiss-Prot 与 Pfam-A 快照。

## 工具与计算逻辑

- `run_fusion_orf_domain.slurm` 启动服务器流程；预处理将 junction 坐标映射到转录本序列。
- TransDecoder 5.7.1 枚举候选并以 `--single_best_only` 选择最终 ORF；保留 DIAMOND 2.2.8.188 的 Swiss-Prot 支持和 HMMER 3.4/Pfam-A 命中。
- 注释程序判定 ORF 是否跨融合 junction、junction phase，并以 55-nt 规则计算 NMD 倾向。

## 输出

- CDS/肽段、最佳 ORF、同源和 Pfam 命中、跨断点标记、junction phase、NMD 倾向及 `run_metadata.tsv`。
- 当前发布规模：21,687 个输入 isoform、20,182 个最终 ORF、6,891 个跨断点 ORF、17,220 个 Pfam hits。

## 成立原则与过滤条件

1. **输入门槛**：仅结构 QC 通过且保留断点映射的 isoform 参与预测。
2. **单一代表 ORF**：每个 isoform 仅保留 TransDecoder 的最佳 ORF，避免并列候选混入展示。
3. **跨断点按坐标判定**：跨 junction 是计算坐标事实，不等价于蛋白已表达。
4. **预测不等于功能**：同源/Pfam/NMD 均为计算注释，不能单独证明 domain 保留、致癌性或治疗作用。
5. **可复现版本**：软件版本、参考库 checksum 与运行元数据为每轮结果的证据。

详细方法见 [`ORF_PREDICTION_METHOD.md`](ORF_PREDICTION_METHOD.md)。
