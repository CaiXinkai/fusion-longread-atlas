# 第十一阶段：上传、服务器联调与网页验收

本阶段把已经通过离线验收的代码上传到服务器，运行真实 Ollama、只读数据 API 和 Agent，并通过 SSH 隧道进行中英文端到端测试。不要使用已经出现在聊天、截图或日志中的 API 密钥；泄露的密钥应立即撤销。

当前正式链路使用本地 Ollama/Qwen 和 Skill Agent，不使用 DeepSeek 密钥。旧的 `DEEPSEEK_API_KEY + uvicorn` 启动方式会进入旧兼容路径，不是本阶段验收对象。

## A. Windows PowerShell：打包并上传

推荐使用已提供的上传脚本。它不会上传 `.venv`、SQLite、`private.env`、缓存或本机密钥：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
& "E:\0_厦门大学\实验室项目\Fusion_longread\agent_backend\deployment\upload_private_bundle.ps1"
```

脚本等价于“压缩源码 → SSH 创建接收目录 → SCP 上传”，并会打印服务器归档文件名。不要直接 `scp -r agent_backend`，否则可能上传体积很大的 Windows `.venv`。

## B. SSH 登录并建立版本目录

```powershell
ssh cxk@121.192.178.228
```

在服务器执行：

```bash
cd /data4/cxk/PC-FRIA_database
archive="$(ls -1t incoming/pc-fria-agent-*.tar.gz | head -n 1)"
release="$(date +%Y%m%d-%H%M%S)"
mkdir -p "releases/${release}"
tar -xzf "${archive}" -C "releases/${release}"
ln -sfn "releases/${release}" current
readlink -f current
```

源码位于 `/data4/cxk/PC-FRIA_database/current/agent_backend`，网页位于相邻的 `current/docs`。数据库继续使用服务器现有文件，不随源码上传。

## C. 创建或更新 Python 环境

```bash
if [[ ! -x /home/cxk/fusion-agent-env/bin/python ]]; then
  conda create -p /home/cxk/fusion-agent-env python=3.11 -y
fi
/home/cxk/fusion-agent-env/bin/python -m pip install --upgrade pip
/home/cxk/fusion-agent-env/bin/python -m pip install -r \
  /data4/cxk/PC-FRIA_database/current/agent_backend/requirements.txt
```

## D. 创建私有配置

首次部署：

```bash
cd /data4/cxk/PC-FRIA_database
cp -n current/agent_backend/deployment/private.env.example config/private.env
chmod 600 config/private.env
python -c 'import secrets; print(secrets.token_urlsafe(48))'
nano config/private.env
```

至少修改以下三项：

```text
PYTHON_BIN=/home/cxk/fusion-agent-env/bin/python
FUSION_DATABASE=/data4/cxk/PC-FRIA_database/fusion_longread_core.sqlite
DATA_API_TOKEN=刚刚生成的随机值
```

不要在命令历史中 `export DATA_API_TOKEN=真实值`，也不要把 `config/private.env` 上传 Git。

## E. 确认 Ollama

```bash
curl --fail --max-time 5 http://127.0.0.1:11434/api/tags
ollama list
```

如果 Ollama 尚未启动，并且确认共享 GPU 当前允许使用，可在 tmux 中启动：

```bash
tmux new-session -d -s pc-fria-ollama \
  'export OLLAMA_HOST=127.0.0.1:11434; exec /home/cxk/.local/bin/ollama serve'
```

如果 `qwen3:4b-instruct` 尚未列出，再执行 `ollama pull qwen3:4b-instruct`。GPU 正被其他任务占满时停止，不要强行加载模型。

私有配置将单次 Ollama 等待限制为 45 秒且不做网络层重试；规划器失败后使用同一白名单内的确定性路由。这样共享 GPU 繁忙时请求会降级为受控回答，而不会在浏览器中无限等待。

## F. 安装并启动两个用户服务

```bash
cd /data4/cxk/PC-FRIA_database/current/agent_backend
chmod 700 run_private_qwen.sh deployment/install_user_services.sh deployment/uninstall_user_services.sh
deployment/install_user_services.sh /data4/cxk/PC-FRIA_database/config/private.env
systemctl --user status pc-fria-data-api pc-fria-agent --no-pager
```

若 `systemctl --user` 不可用，使用两个服务器终端或两个 tmux 会话，加载同一 `private.env` 后分别运行：

```bash
set -a; source /data4/cxk/PC-FRIA_database/config/private.env; set +a
/home/cxk/fusion-agent-env/bin/python run_data_api.py
```

以及：

```bash
set -a; source /data4/cxk/PC-FRIA_database/config/private.env; set +a
./run_private_qwen.sh
```

## G. 服务器健康检查和真实问答测试

```bash
cd /data4/cxk/PC-FRIA_database/current/agent_backend
set -a; source /data4/cxk/PC-FRIA_database/config/private.env; set +a

/home/cxk/fusion-agent-env/bin/python deployment/check_private_stack.py
/home/cxk/fusion-agent-env/bin/python deployment/run_stage11_e2e.py \
  --json-report /data4/cxk/PC-FRIA_database/stage11-live-report.json
```

第二条命令会真实测试：中文数据库规模、英文 EML4–ALK、`RECONSTRUCTED_FFPM` 和正常背景解释。报告只保存用例名、Skill、耗时和是否通过，不保存问题、回答、路径、令牌或密钥。最终必须显示 `"status": "passed"`。

`/api/ready` 只执行轻量 schema/release 检查；完整 SQLite integrity audit 应在发布前离线运行，不能放进服务健康探针。启动器通过 Python 探针读取环境令牌，令牌不会出现在 `systemctl status` 的进程命令行中。

查看服务日志：

```bash
journalctl --user -u pc-fria-data-api -u pc-fria-agent -n 100 --no-pager
```

## H. Windows PowerShell：建立隧道并打开网页

打开一个新的 PowerShell 窗口并保持运行：

```powershell
ssh -N -o ExitOnForwardFailure=yes -L 18000:127.0.0.1:18000 cxk@121.192.178.228
```

再打开另一个 PowerShell：

```powershell
curl.exe --max-time 15 http://127.0.0.1:18000/api/ready
Start-Process "http://127.0.0.1:18000/agent.html"
```

如果 18000 已被本机其他程序占用，可改用本地 18001：

```powershell
ssh -N -o ExitOnForwardFailure=yes -L 18001:127.0.0.1:18000 cxk@121.192.178.228
Start-Process "http://127.0.0.1:18001/agent.html"
```

## I. 回滚

`current` 是版本软链接。新版本失败时，将它重新指向上一版本并重启，不需要删除任何数据：

```bash
cd /data4/cxk/PC-FRIA_database
ls -1 releases
ln -sfn releases/上一版本目录 current
systemctl --user restart pc-fria-data-api pc-fria-agent
```

本阶段仅完成内部私有访问验收，不开放服务器的 18000、18100 或 11434 端口。
