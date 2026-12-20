# 12.8 远端执行账本：从 Run 到可核对的 Sandbox 命令

上一章实现了独立 Worker 和 E2B 固定命令探测。但将 SDK 的同步调用放进 Harness 仍无法可靠恢复：远端可能已启动命令，而本地尚未收到 execution_id。这里把 Run 生命周期、逻辑 Operation 与实际执行分开，并以独立持久化的供应商替身验证完整状态机。

> **证据先读：**在本机 HTTP 和供应商替身上验证响应丢失、接管与取消；没有运行真实 Sandbox。

## 1. 状态与责任

| 状态 | 权威事实 | 下一步 |
|---|---|---|
| dispatching | 已提交操作意图，尚未确认供应商结果 | 首次启动或按稳定键核对 |
| running | 已观察到具体 execution_id | 释放 Worker，稍后查询 |
| completed | 已观察到成功结果 | 原子提交 Run 与结果 |
| canceled | 供应商确认终止或阻止启动 | 提交取消终态 |
| unknown | 不能核实远端结果 | 停放为 needs_reconciliation |

Run 的 queued、running、waiting_remote 与 cancel_requested 表示控制面调度；operation_state 表示最后确认的执行事实。它们不是同一个状态机。Operation ID 绑定 Run、固定动作摘要和供应商身份，Execution ID 则来自实际执行服务。模型返回的 tool_call_id 不自动成为跨供应商幂等键。

## 2. 执行流程

1. Worker 领取 Run，获得 lease 与 epoch。
2. 在同一 SQLite 事务内建立 remote_ops 记录及 remote_intent 事件，然后才允许首次 start。
3. 供应商返回 execution_id 与状态。如果仍在运行，保存 waiting_remote 与下一次查询时间，释放当前 lease。
4. 后续 Worker 领取时按已保存 operation_id 查询，不再启动第二个命令。
5. 观察到完成或取消后，在同一事务保存操作结果、Run 终态与事件。过期 epoch 不得提交。

本实验使用两个独立数据库，分别代表 Agent 状态与供应商权威状态。两者没有跨库事务，因此可以模拟真实 RPC 的不确定窗口。供应商仅模拟固定探测的状态与输出，不启动 shell、容器或 VM。

## 3. 响应丢失与取消

远端已经提交但本地崩溃时，新 Worker 可以用稳定 operation_id 查询已存在的执行。查询为空并不必然证明旧调用未发生；本实验保守地进入 needs_reconciliation，不自动重试 start。停放状态没有人工核对 API，也不会自动变成 failed 或 canceled。

取消在操作意图出现前可以直接生效；意图出现后则须记录 cancel_requested，由 Worker 询问供应商。若供应商已经完成，记录 remote_completed_after_cancel_request 并保留结果；若确认取消才提交 canceled。替身供应商支持按 operation_id 建立取消 tombstone，防止迟到的 start 重新执行。现实供应商不一定具备此契约；即使数据库 fencing 成功，也无法撤回已发出的外部动作。

## 4. E2B 对接边界

[E2B 的恢复指南](https://e2b.dev/resources/which-sandbox-can-pause-and-resume-a-coding-agent) 描述使用 sandbox ID 与 PID 重连仍运行的命令，并指出命令已经结束后不能通过同样的 attach 路径重新观察它。[E2B 产品更新](https://e2b.dev/product-updates) 还描述了 Sandbox 创建的幂等键。Sandbox 创建幂等不等于命令启动幂等。

因此接入真实 E2B 前应分别验证：创建请求稳定键与环境 ID、命令启动确认窗口、PID 与环境世代、命令退出后的持久日志/结果、取消确认和孤儿回收。若原生协议不能按逻辑操作 ID 查询或阻止迟到启动，可在受控执行网关或环境内 supervisor 实现稳定任务 admission 与结果记录；不能仅在 Runtime 自己维护一张表就宣称下游恰好一次。

## 5. 可运行实验

终端一（仓库根目录）：

```bash
export AGENT_DEMO_TOKEN='local-demo-token'
python examples/remote_agent.py --role api --db remote-run-demo.db
```

终端二：

```bash
python examples/remote_agent.py --role worker \
  --db remote-run-demo.db --provider-db remote-provider-demo.db
```

沿用[原 Agent Server 的 curl 调用](../../labs/agent-server.md)。任意合法 goal 都只触发同一个固定探测，不会作为命令执行。查询结果新增 operation_id、operation_state 与 execution_id。取消使用现有 POST /runs/:id/cancel，SSE 使用相同事件游标。请使用新数据库，不与纯计算 Worker 共用；本版会检查数据库模式。供应商替身数据库也应独立，且同一个操作不能切换到其他供应商身份。

```bash
python -m unittest discover -s examples -p 'test_remote_agent.py' -v
```

九项测试覆盖等待释放、响应丢失、故障接管、未知结果停放、取消确认、完成优先、取消 tombstone、供应商身份及模式隔离和真实本机 HTTP 查询/取消。故障窗口通过异常注入，时间通过可控时钟推进；独立进程强制退出另见[上一轮实验](../../labs/adapters.md)。不提供真实 Sandbox、日志 offset、非零退出码、权限隔离、人工对账或跨节点数据库验证。

后续实践：[E2B 固定探测 Provider](./e2b-provider.md) 将固定探测日志放入已分配环境（尚未 live 实测）；[模型配置与 Usage Ledger](./model-usage.md) 实现独立模型执行模式。通用远端命令、生产事务数据库与跨节点测试仍待完成。
