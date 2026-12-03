# 第十阶段：服务器私有部署固化

本阶段将 Agent 固化为无 sudo 的 Linux 用户服务。服务链仍为：浏览器 → SSH 隧道 → Agent (`127.0.0.1:18000`) → Skill → 数据 API (`127.0.0.1:18100`) → 只读 SQLite；模型由同机 Ollama (`127.0.0.1:11434`) 提供。

## 1. 准备私有环境文件

```bash
cd /data4/cxk/PC-FRIA_database/agent_backend
cp deployment/private.env.example deployment/private.env
chmod 600 deployment/private.env
```

编辑 `private.env`，替换 `PYTHON_BIN`、`FUSION_DATABASE` 和随机 `DATA_API_TOKEN`。令牌可在服务器生成：

```bash
python -c 'import secrets; print(secrets.token_urlsafe(48))'
```

不要把 `private.env` 上传 Git，也不要把令牌写入网页。数据库文件应为当前用户可读、不可被其他普通用户读取；Skill 代码部署后应取消写权限。

## 2. Ollama

启动同机 Ollama，并确认模型已经存在：

```bash
OLLAMA_HOST=127.0.0.1:11434 ollama serve
ollama list
```

共享 GPU 忙碌时不要强制加载模型。Ollama 可由已有的实验室任务管理方式维护，本安装器不会擅自启动或占用 GPU。

## 3. 安装用户级服务

```bash
chmod 700 deployment/install_user_services.sh deployment/uninstall_user_services.sh run_private_qwen.sh
deployment/install_user_services.sh deployment/private.env
```

启用轻量 BLAST 时，另行安装其非敏感环境文件和 Agent drop-in。drop-in 必须使用
`zz-blast.conf` 作为目标文件名，以免较早加载的配置被后续 `EnvironmentFile=` 重置覆盖：

```bash
mkdir -p "$HOME/.config/pc-fria" "$HOME/.config/systemd/user/pc-fria-agent.service.d"
install -m 600 deployment/blast.env.example "$HOME/.config/pc-fria/blast.env"
install -m 600 deployment/pc-fria-agent-blast.conf \
  "$HOME/.config/systemd/user/pc-fria-agent.service.d/zz-blast.conf"
systemctl --user daemon-reload
systemctl --user restart pc-fria-agent
```

编辑 `blast.env`，使 `FUSION_BLASTN`、`FUSION_BLAST_DB` 和
`FUSION_BLAST_MANIFEST` 指向已经通过 `check_blast_release.py` 验证的同一 release。

启用融合 Genome Browser 原型时，配置只读 GRCh38 FASTA。Agent 仅暴露固定的
`reference.fa` 和 `.fai` 路由，并支持 JBrowse 2 所需的 HTTP byte range：

```bash
install -m 600 deployment/genome-browser.env.example \
  "$HOME/.config/pc-fria/genome-browser.env"
install -m 600 deployment/pc-fria-agent-genome-browser.conf \
  "$HOME/.config/systemd/user/pc-fria-agent.service.d/zz-genome-browser.conf"
systemctl --user daemon-reload
systemctl --user restart pc-fria-agent
```

将 `FUSION_GENOME_REFERENCE` 改为与重比对 SAM/BAM header 一致的 GRCh38 FASTA；
同目录必须存在 `<FASTA>.fai`。不要把任意目录作为静态文件根目录暴露。

安装器只使用 `systemctl --user`，不需要 sudo。查看状态和日志：

```bash
systemctl --user status pc-fria-data-api pc-fria-agent
journalctl --user -u pc-fria-data-api -u pc-fria-agent -n 100 --no-pager
```

如果服务器没有用户级 systemd，继续使用两个 `tmux` 会话分别运行 `run_data_api.py` 和 `run_private_qwen.sh`。若要求退出 SSH 后用户服务仍运行，需管理员执行一次 `loginctl enable-linger cxk`；没有该权限时使用实验室允许的 `tmux` 方案。

## 4. 验证

加载环境变量后执行无敏感输出的三服务检查：

```bash
set -a; source deployment/private.env; set +a
"${PYTHON_BIN}" deployment/check_private_stack.py
```

然后运行部署回归：

```bash
"${PYTHON_BIN}" run_stage10_validation.py --json-report stage10-validation.json
```

两条命令均返回 `0` 才算部署成功。`/api/health` 只表示 Agent 进程存活，`/api/ready` 才表示数据 API 和配置的本地模型均可用。
此外，`/api/sequence/blast/status` 必须返回 `ready: true`，再用一条已知发布序列调用
`POST /api/sequence/blast`，确认实际命中和返回的 release ID 均正确。

## 5. 本机访问

Windows PowerShell 保持 SSH 隧道：

```powershell
ssh -N -L 18000:127.0.0.1:18000 cxk@121.192.178.228
```

浏览器访问 `http://127.0.0.1:18000/agent.html`。不应开放服务器防火墙端口，也不需要公网域名或反向代理。

## 6. 更新与回滚

更新前保留当前 Git commit 或仓库副本，运行第九、十阶段测试后再重启：

```bash
systemctl --user restart pc-fria-data-api pc-fria-agent
```

新版本失败时切回先前代码版本并重启服务。卸载服务可执行：

```bash
deployment/uninstall_user_services.sh
```

卸载脚本仅移除两个用户服务，不删除数据库、环境文件、模型或日志。公网发布需要另行完成身份认证、HTTPS、限流、数据公开审查及运维审批，不能直接复用本阶段的 SSH 私有部署配置。
