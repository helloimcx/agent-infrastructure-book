# 12.22 Unified Cloud Coding Agent：从任务接收到容器回收

12.20 的 PostgreSQL Scheduler 解决多节点容量与资源绑定，12.21 的 Docker Provider 实现真实命令执行与容器身份。本章把两者接入同一个持久 Agent Harness，形成可运行的端到端参考实现。不再把调度、命令和 Workspace 当成三个孤立实验。

## 端到端架构与权威边界

```mermaid
flowchart LR
    U[Client] --> API[Run API / SSE]
    API --> PG[(PostgreSQL)]
    W[Runtime Worker Pool] --> PG
    W --> CAS[(Command CAS)]
    M[Monitor Pool] --> PG
    C[Control Pool] --> PG
    W --> RT[Identity-pinned Node Router]
    C --> RT
    M --> RT
    RT --> PA[Provider A]
    RT --> PB[Provider B]
    PA --> EA[Docker containers A]
    PB --> EB[Docker containers B]
```

新的 command-cluster-v1 Profile 固定集群身份、可信本地镜像 ID 和命令契约，与之前的固定 AST 计算器 Profile 使用不同数据库 schema。Runtime 和 Control 进程只访问认证 RPC 和 PostgreSQL，Runtime Worker 额外持有 Run-scoped Command CAS。监控者通过认证 capability 接口确认 registry identity、image ID、capacity 和最近 Supervisor / daemon 健康样本。镜像或容量不匹配将隔离节点；Supervisor 停止后健康样本到期，停止新增资源分配，而非直接认定已有容器消失。

| 权威数据 | 所属系统 | 接管行为 |
|---|---|---|
| Run、模型 usage、checkpoint、操作意图 | PostgreSQL | Runtime Worker 按 epoch 接管 |
| Workspace 文件版本与快照摘要 | PostgreSQL / CAS | 同一 operation 只使用已提交输入 |
| 节点资源绑定与生命周期 | PostgreSQL Control | 保持原节点与 Provider identity |
| Docker 容器 ID、命令状态与原始日志前缀 | Provider SQLite / Docker Engine | Supervisor 查询原容器 |
| 已确认日志、测试报告、操作结果 | PostgreSQL | API 不访问远端也可查看 |

本实验的 Provider A/B 位于同一 Linux Docker 宿主机、独立 registry 和输入根目录。应用容器使用 host network 连接回环 RPC 与 PostgreSQL；没有挂载 Docker socket 或 Provider root。这不是跨物理主机或多租户网络隔离证明，生产应采用独立节点、认证 TLS、严格网络与凭证边界。运行容器仍使用上一章的每操作隔离与无网络设置。

## 统一执行协议

假设用户提交修复计算器任务。为确定性测试，脚本模型预置一个错误的多文件 Python 项目与 unittest 文件，不调用真实 LLM。它读取 Workspace manifest、源代码和测试，在 Docker 中首次运行失败，修改源码后重新生成 manifest，再运行同一测试命令，得到通过结果与新的报告版本。

```mermaid
sequenceDiagram
    participant U as Client
    participant A as API
    participant P as PostgreSQL
    participant W as Runtime Worker
    participant C as Control Worker
    participant D as 原节点 Provider
    U->>A: POST Run + Idempotency-Key
    A->>P: Run / seed / checkpoint
    W->>P: 命令规划 / 容量准入
    C->>D: create(resource_id)
    C->>P: 确认资源 identity
    W->>P: 提交 command snapshot + dispatching
    W->>D: submit(operation_id, digest)
    D-->>W: execution_id
    W->>D: lookup 同一 operation
    D-->>W: 状态 / 容器 ID / 日志前缀
    W->>P: receipt + output + report + event
    W->>P: 改源码 / 新 manifest / 第二次测试
    W->>D: 新 operation，不同容器
    W->>P: 已验证结束
    C->>D: destroy 原资源
    C->>P: 确认容器移除并释放容量
```

命令工具 workspace_run_command 只接收 expected_manifest_id、command、timeout。调用须独立成批，命令只允许 python-check 与 python-unittest；Run 中的其他工具仍使用 Workspace 的事务型版本控制。命令一旦进入 dispatching，输入保存在 execution_inputs；Worker 接管必须使用原 operation_id 与完整 digest，而不是重新读取最新文件。Command CAS 保留每个文件内容地址，另存包含命令、timeout 与 manifest_id 的紧凑对象，避免同一文件集合的不同命令共享错误的请求地址。CAS 是 Run 范围存储，不是租户授权系统。

## 日志、报告和 checkpoint 的提交

Provider 可以返回 pending、creating、created、starting、running、completed、canceled、timed_out、unknown。Runtime 验证 receipt 对应原 operation 与 digest，容器和 execution_id 不得变化；已提交的日志必须是新日志的前缀，活跃状态不得倒退。明确 completed/timed_out 必须有容器 ID 与退出码。unknown、缺失或违反契约的结果进入 needs_reconciliation，禁止盲目重新派发、自动回收和继续模型循环。

数据库新增 command_receipts 表，保存原始最多 8192 bytes 的日志、execution_id、container_id、provider_state、exit_code、OOM 与截断标志。API 的 Run 详情投影包含 Base64 日志和 next_offset；客户端根据 execution_id 只追加新增字节。已有 SSE 按事件序号重连，提示客户端刷新 Run；不是直接转发 Docker stdout 的流，日志观察频率并非实时 SLA。

模型上下文只包含有界 ASCII 预览与结构化状态，避免把整份二进制日志或不可信子进程输出直接作为无限上下文。报告 reports/test-results.json 由 Runtime 从已校验的 receipt 生成，而非收集容器任意文件。只有当前 Workspace manifest 仍与执行输入一致、Run 未取消时，才用原报告版本作为 CAS 预条件提交新报告。原始 receipt、日志、报告、操作结果和 checkpoint 处于同一个 PostgreSQL 事务：任何提交前异常都会整体回滚，下次 Worker 查询原 receipt。

最终 Run 成功只是工作流终态；是否完成实际修复还必须阅读已确认的命令结果与报告。本脚本只有两次命令状态分别为 failed、passed 且报告写入成功时，才输出明确 verified 结论。

## 故障收敛

- 新节点分配：Monitor 不再仅验证 HTTP registry 可达性，还要求最近 8 秒内有 Supervisor 检查本地 Engine 与镜像的样本。采样与下一条 RPC 之间仍存在竞态。
- 已绑定节点停机：未派发操作等待原节点；已提交操作仅向原 Provider 查 receipt。有限 transport deferral 耗尽后停放，不转发给健康的 B。
- Runtime 接管：旧 Run epoch 的调用被 Provider fencing 拒绝。状态机拒绝日志缩短、容器替换、执行标识变更；已确认日志仍保留在 PostgreSQL。
- Run 取消：先记录 cancel_requested；在 Provider 确认命令退出前，不确认 Run 取消或释放资源。资源销毁由独立 Control Worker 负责。
- Supervisor 停止：即使 RPC API 仍在线，健康样本到期后 A 不参与新分配；已绑定命令不自动迁移，Docker 容器可能继续执行。恢复原 Supervisor 后才继续观察或停止。

## 复现实验

Linux、本地 Docker Engine、可信实验主机；下列凭据仅用于回环测试，不提交真实凭据。重新使用 12.21 的已有 registry 时先重跑 init 创建 supervisor_status 表。CI 新建独立 registry 与数据库。

```bash
docker build -t agent-command-cluster -f reference/Dockerfile.command .
export AGENT_COMMAND_IMAGE_ID=$(docker image inspect --format '{{.Id}}' agent-command-cluster)
export AGENT_PG_PASSWORD=lab-password AGENT_DEMO_TOKEN=lab-token
export AGENT_NODE_A_CONTROL_TOKEN=lab-command-a-control-1234
export AGENT_NODE_A_WORKER_TOKEN=lab-command-a-worker-12345
export AGENT_NODE_B_CONTROL_TOKEN=lab-command-b-control-1234
export AGENT_NODE_B_WORKER_TOKEN=lab-command-b-worker-12345
export LAB_ROOT=$(mktemp -d)
python reference/command_cluster_lab.py --root "$LAB_ROOT" --node a --action start
python reference/command_cluster_lab.py --root "$LAB_ROOT" --node b --action start
docker compose -f reference/compose.command-cluster.yaml up --build -d --scale worker=2 --scale control=2 --scale monitor=2
docker compose -f reference/compose.command-cluster.yaml exec -T api python /app/reference/command_cluster_service.py --role status
docker compose -f reference/compose.command-cluster.yaml exec -T api python /app/reference/smoke_command_cluster.py
docker compose -f reference/compose.command-cluster.yaml exec -T api python -m unittest discover -s /app/reference -p 'test_command_cluster_pg.py' -v
docker compose -f reference/compose.command-cluster.yaml down -v
python reference/command_cluster_lab.py --root "$LAB_ROOT" --node a --action stop
python reference/command_cluster_lab.py --root "$LAB_ROOT" --node b --action stop
```

status 等两个节点 healthy 后再运行 smoke。若实验异常退出，需按各 registry identity 核对并清理残留容器，不要在共享宿主机执行全局 Docker prune。CI 检查 Runtime 容器权限与挂载，运行双节点 smoke，停止 A 的 Supervisor（API 保持可达），等待 A 不健康后验证新 Run 分配 B，再启动 A 重新分配；最后按两个 Provider 标签检查所有实验容器已删除。真实 PostgreSQL + HTTP 集成测试使用可控 Engine 替身专门注入丢响应、原节点恢复、日志回退与取消故障；实际 Docker smoke 是独立验收证据，不能混淆。

## 下一步

这条路径已把真实 Docker 命令纳入 Run、Workspace、Scheduler 与回收生命周期；仍是固定目标的 scripted Harness，不是通用 Coding Agent。下一阶段应接入受信任的真实模型适配、请求预算与凭证隔离，支持经授权的用户项目导入和产物交付。生产级完整日志流、外部 Sandbox、跨物理主机演练、动态节点以及多租户隔离仍需分别验证。

[12.21 Production-oriented Sandbox Provider](./production-command-provider.md) · [第十二篇目录](./)
