# 私有部署与缓存生命周期模块

## 输入

- 私有环境变量、经验证的发布数据库、用户级 systemd 服务定义及可选的本地缓存路径。

## 工具与计算逻辑

- `install_user_services.sh` 安装用户服务；`rebuild_local_core_snapshot.sh` 和 `rebuild_semantic_cache.sh` 构建 `/dev/shm` 只读缓存。
- `update_database_snapshot.sh` 使用可回滚步骤切换数据库；`check_private_stack.py` 对 Data API、Agent、缓存与依赖做健康检查。
- `check_blast_release.py` 在切换前用真实查询验证候选 BLAST release；Agent `/api/health` 返回 BLAST 可执行文件、数据库和 release 状态。
- `pc-fria-agent-blast.conf` 从独立的 `%h/.config/pc-fria/blast.env` 载入 BLAST 路径和资源限制，避免改写含密钥的主环境文件。安装时必须将 drop-in 命名为 `zz-blast.conf`，确保它在可能重置 `EnvironmentFile` 的主服务 drop-in 之后加载。

## 输出

- loopback 私有服务、带状态源的健康检查、版本一致的 local core snapshot/semantic cache 及每日文献 timer。

## 成立原则与过滤条件

1. **私有默认**：服务仅监听 loopback，外部访问依赖用户自行建立的 SSH 隧道或受管反向代理。
2. **原子切换**：新快照完成校验后才替换；失败保留旧可用版本。
3. **缓存随版本失效**：核心库换版时必须重建/失效语义缓存，服务健康信息应暴露其数据源。
4. **凭据隔离**：密钥放私有环境文件，禁止写入仓库或日志。
5. **不触碰 Pages**：不启用、不修改 GitHub Pages 配置或部署。
6. **BLAST 版本绑定**：BLAST 数据库和 manifest 必须来自同一发布目录；先验证候选版本，再原子切换 `runtime/blast/current`，禁止原地覆盖在线数据库。
