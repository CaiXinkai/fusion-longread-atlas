# 核心 Atlas 生产流水线

## 输入

- 长读长融合调用、支持 reads、样本/细胞系/癌种元数据。
- 基因与转录本参考注释、正常样本和 GTEx 相关证据。

## 工具与计算逻辑

- `03_build_standardized_fusion_keys.py` 以基因伙伴、方向、断点与 isoform 链构建标准化键。
- `09_build_fusion_database.py` 构建核心 SQLite；`11_export_public_site_data.py` 导出 `fusion-atlas.json` 与详情分片，并写入参考转录本模型。
- `12_prepare_functional_inputs.py` 输出 ORF/结构域预测所需的带 junction 映射输入。

## 输出

- 可发布的核心 SQLite 数据库、数据版本元数据、静态 Atlas 总览快照和 64 个详情分片。

## 成立原则与过滤条件

1. **结构先行**：仅结构质控通过的观察进入标准实体与下游功能预测。
2. **方向保留**：`5′|3′` 伙伴方向不可在展示或检索时任意交换。
3. **快照派生**：网页 JSON 仅是已验证数据库的派生物，不能反向作为权威来源。
4. **完整性门槛**：导出前检查实体引用、详情分片覆盖率和参考模型可用性；失败不得替换现有发布快照。
