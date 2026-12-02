# 暂停使用：旧版全局高可信异构体资源

此目录保留曾以 **21,708 条跨样本全局 HC isoform** 为主键的数据库打包与导入脚本，仅供追溯，不参与当前网站的数据构建。

- `09_prepare_v4_isoform_database_bundle.py`：生成旧版全局 HC 资源包。
- `18_import_v4_mature_isoform_resource.py`：向旧版 SQLite isoform 表导入该资源。

当前“序列检索”和“异构体表达”以 **16,158 条癌样本级有序列重构记录** 为输入，不应把 21,708、25,405 和 16,158 混写。25,405 是上游 HC call 数；其中 9,247 条没有可信重构序列，仍保留在审计文件，不进入序列检索。详见 [`../../mature_isoform/CURRENT_RESOURCE.zh.md`](../../mature_isoform/CURRENT_RESOURCE.zh.md)。
