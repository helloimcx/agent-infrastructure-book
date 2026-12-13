# Agent Server：从 CLI 到多租户服务

> 2026-12-13 · 参考设计（L1）；不代表特定闭源产品架构。

## 先拆分生命周期，再拆分进程

CLI 通常把消息、工具执行、进程和终端绑定在一起。服务化的关键是将它们拆成独立资源：用户关闭浏览器不会终止 Run；Worker 重启不会删除 Session；Sandbox 回收不会自动删除 Artifact。Agent Server 是 API 和资源编排边界，不一定亲自执行 Agent Loop。

| 资源 | 标识 | 所有权 |
|---|---|---|
| Tenant | tenant_id | 认证、配额与授权 |
| Session | tenant_id/session_id | 历史、上下文、单写者 |
| Run | run_id | 一次任务及其状态机 |
| Attempt | run_id/epoch | 当前 Worker 租约 |
| Execution | execution_id | 远程工具调用及其结果 |
| Workspace | workspace_id | 文件版本和保存策略 |

## API 与事务边界

| API | 语义 |
|---|---|
| POST /sessions | 创建会话，返回稳定 ID |
| POST /sessions/:id/runs | 幂等接受任务，返回 202 与 run_id |
| GET /runs/:id | 查询持久状态 |
| GET /runs/:id/events?after=42 | 按游标追赶历史，再订阅实时事件 |
| POST /runs/:id/cancel | 请求取消，不宣称远程操作已停止 |
| POST /runs/:id/approvals | 绑定 run、tool call、参数哈希和审批人 |

任务接受事务同时写入 Run、初始事件与 outbox。消息队列可重复投递，消费者以 run_id 去重并领取 lease；不能把消息发布成功当成任务持久化成功。

## Worker 调度

逻辑 Worker 可以是 goroutine、协程、线程或独立进程。共享进程适合可信 Harness、异步 I/O 和多租户逻辑隔离；无法修改的 CLI 可以用进程适配器，若需要执行用户代码必须进入独立安全边界。

容量由模型并发、数据库连接、Sandbox 数量、内存、事件流和外部 API 配额中的瓶颈决定。建议设置每租户 active runs、queued runs、sandbox minutes、token budget 四类限制；调度采用租户间轮询或加权公平队列，避免某个大租户占满所有 Worker。

## 状态机与故障矩阵

queued → running → waiting_tool / waiting_approval → queued → running → succeeded / failed / canceled。取消请求先记录 cancel_requested，再尝试取消远程 execution；等待最终确认或进入 unknown，不把网络超时直接标记 canceled。

| 故障 | 策略 |
|---|---|
| API 响应丢失 | 同一幂等键返回既有 Run |
| 队列重复投递 | 原子领取、单调 epoch |
| Worker 失联 | lease 到期，恢复者从事件检查点继续 |
| Sandbox 失联 | 查询 execution 状态；未知副作用进入核对 |
| 客户端断开 | 按 seq 重放，去重实时事件 |

## 生产验证

在测试环境分别注入 Worker kill、消息重复、慢数据库、SSE 断开、Sandbox 创建超时。监测 queue age、run duration、lease conflict、event lag、orphan sandbox、cancel confirmation latency。验收以任务状态正确及租户隔离为先，再优化吞吐。

关联：[Runtime Pool](./pool.md)、[持久执行](./durable-execution.md)、[Cloud Agent 参考架构](../06-cloud-agent/reference.md)。
