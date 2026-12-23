# 功能位点 V1

当前为本地候选版本。仓库根目录运行 python analysis/pipeline/residues/preflight.py 只读复验。FUSION_INPUT 默认指向用户 Documents/Fusion/domain_test。v1_freeze_20261222/core.sqlite 是本地 SQLite 一致性备份，candidate.sqlite 为带新表的副本。manifest.json 固定输入，preflight.json 为导出计数。build.py 从固定输入重建候选，开发阶段才可重建，切换后须新建版本。勿将这些数据库文件提交到 Git。

## 发布前
1. 确认当前生产路径、版本号和写入进程。候选基于本地快照，禁止跨环境替换其他主库。生产 SQLite 须另做一致性备份并校验。Neo4j 和向量服务单独备份，当前未连接。
2. 对只读副本执行校验，运行本地 docs 服务后以 node analysis/pipeline/residues/test.cjs 测试端口 18000。站点用静态 JSON，不依赖图库。检索页默认仅显示通过支持度门槛的映射。候选 SQLite 内重建了 FTS5，中文短词另用网页包含检索。没有把本地 FTS 当作 Neo4j 或 bge-m3。
3. 如需同步图谱，按版本导入 residue_source、residue_target、residue_link。不得导入 residue_review。仅索引文献原始实验及其出处，使用项目已有嵌入配置。验证版本内 ID 和关联集合与 SQLite 一致、图索引 ONLINE 后再切流。不可让不同服务逐个覆盖运行版本。
4. 仅对离线本地主库，确认暂停所有写进程且本地数据无变更后，可用 preflight.py install-local 同盘原子替换，preflight.py rollback-local 恢复 pre-switch.sqlite。两者均拒绝检测到的漂移。它们不部署前端或跨库切换。站点应将本次相关文件作为同一构建发布，回退时恢复前一构建。

## 计数与隔离
residue_target 唯一键为样本、isoform_key、亲本、首末位置。residue_source 按文献、构建体、位点集、功能、条件及来源融合去重。residue_protein、residue_region、residue_group 为不同类型关联，RNA 尚无通过门槛的记录。residue_audit 中 terminal、repeated、unmatched、junction、conflict、U 与独立的 low_support 标志分开。未核查、亲本外推、病毒及低支持条目不作为正式阳性。只读页面将低支持记录独立展示。所有坐标从 1 开始，来源实验不等于样本表型。基础筛查范围见 residue_meta，原始文献及附件覆盖表在快照 inputs 中。
