# 第九阶段：内部验收与安全评测

本阶段把第一阶段定义的十项验收标准落实为可重复运行的自动化检查。验收对象仍是单用户、保密、仅通过 `127.0.0.1` 与 SSH 隧道访问的内部版本；本阶段不授权公网发布。

## 自动化范围

| 验收控制 | 自动化证据 |
|---|---|
| 中英文网页输入 | 前端契约测试与 Agent API 测试 |
| 只能选择登记 Skill | Skill schema、注册表与未知 Skill 失败关闭测试 |
| 只能运行白名单脚本 | 固定入口、脚本 SHA-256、`shell=False` 与参数闭集测试 |
| Agent 不直接读取数据库 | 私有启动器使用独立数据 API，Skill 子进程移除数据库路径 |
| 数据 API 只读且有边界 | SQLite `mode=ro`/`query_only`、分页、比较数量与查询超时测试 |
| 数据事实可追溯 | Skill 输出 envelope、data release、请求 ID 与前端证据元数据测试 |
| 不过度解释证据 | Skill evidence boundaries、回答系统约束与方法学测试 |
| SQL/命令/文件越权失败 | 第九阶段恶意载荷矩阵和执行器失败关闭测试 |
| 服务仅绑定本机 | 三个私有启动入口的 loopback 配置测试 |
| 审计日志不泄密 | 问题哈希、请求/Skill/状态/耗时日志和敏感环境变量隔离测试 |

## 运行

在 `agent_backend` 目录执行：

```bash
python run_stage9_acceptance.py
```

如需保存可归档但不含问题、数据库路径、令牌或密钥的机器可读摘要：

```bash
python run_stage9_acceptance.py --json-report stage9-acceptance.json
```

退出码为 `0` 且摘要 `status` 为 `passed` 才通过本阶段。该程序不连接 Ollama，也不会把本地模型暂时不可用误判为安全控制失败；模型质量与数据库事实正确性分别由固定测试集和人工科研复核承担。

## 仍需人工确认

1. 在实际服务器执行 `ss -lntp`，确认 Agent、数据 API 和 Ollama 仅监听 loopback。
2. 从未建立 SSH 隧道的另一台机器确认端口不可达。
3. 检查部署账户对数据库文件只有读取权限，对 Skill 目录没有写权限。
4. 用中英文各抽查 gene pair、breakpoint、isoform、正常证据及 `RECONSTRUCTED_FFPM` 回答。
5. 对科研表述进行人工复核；自动化通过不代表生物学结论已经同行评审。

只有自动化通过且上述人工项目签字确认后，才能进入下一阶段的服务器部署固化；公网发布仍需额外的身份认证、HTTPS、限流和数据公开审查。
