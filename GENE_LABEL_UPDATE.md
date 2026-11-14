# 基因功能标签更新部署

在 Windows PowerShell 的项目根目录执行：

    $env:PYTHONPATH = (Resolve-Path agent_backend)
    python analysis/pipeline/core/17_import_gene_function_annotations.py --refresh
    python analysis/pipeline/core/11_export_public_site_data.py
    python -m unittest agent_backend/data_api/test_api.py
    .\agent_backend\deployment\upload_private_bundle.ps1 -IncludeDatabase

上传完成后，脚本会打印一条完整的 SSH 部署命令，复制执行即可。

服务器部署脚本会依次完成：

1. 校验代码包、SQLite 完整性及 gene_function_annotation；
2. 停止 pc-fria-agent 和 pc-fria-data-api；
3. 将旧 agent_backend、docs 移入带时间戳的可恢复备份；
4. 保留 private.env，并确保权限为 600；
5. 原子更新数据库并保留旧数据库备份；
6. 重启服务并执行 data API 与私有服务健康检查。

部署后检查：

    systemctl --user status pc-fria-data-api pc-fria-agent --no-pager
    journalctl --user -u pc-fria-data-api -u pc-fria-agent -n 100 --no-pager
    curl -fsS http://127.0.0.1:18000/api/ready

如需回滚代码，使用 releases/backup-时间戳 中保存的 agent_backend 和 docs。
数据库备份路径由 update_database_snapshot.sh 在部署结束时打印。
