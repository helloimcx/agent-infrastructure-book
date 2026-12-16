# 12.13 Durable Agent Harness：多轮决策与多操作批次

第 12.12 章将模型、用量、Run 与远端操作统一为持久状态，但一个 Run 只能执行一次固定探测。真实 Agent 的停止条件通常由模型决定：它可能直接回答、同时请求多个工具、根据结果继续决策，或者耗尽预算。本章先解决这个循环的**持久性与批次一致性**，仍不放开真实 shell 权限。

## 从单 Operation 到批次

```text
Run / lease(epoch)
  └─ Model request #1 (Usage Ledger)
       └─ Assistant: [call A, call B] (Checkpoint)
            ├─ Operation run:1:0 ── Provider A
            └─ Operation run:1:1 ── Provider B
                 │  独立观察，允许 B 先完成
                 └─ Batch barrier: A、B 都 completed
                      └─ Tool messages: [result A, result B]
                           └─ Model request #2 ...
```

| 状态 | 持久事实 | 下一步 |
|---|---|---|
| first_model / final_model | 最后一次完整消息历史 | 预留模型请求，校验答复 |
| tool | 已提交 Assistant 消息及整批 planned Operation | 独立 dispatch、lookup 或 cancel |
| waiting_remote（Run 状态） | 有未确认操作，下次领取时间 | Worker 释放，其他 Run 可执行 |
| done | 最终 Assistant 消息、结果 | 查询，不再执行 |
| needs_reconciliation（Run 状态） | 模型结果或某个 Operation 不确定 | 停放，不自动重发 |

在这里 `final_model` 是兼容上一章 schema 的名称，含义已经变为“工具批次之后的下一次模型调用”，不保证下一次是最终回答。`HarnessProfile` 的 contract 与旧实验不同，使用独立 schema `agent_harness`；不能将旧 Run 原地升级。它复用 Run、Usage Ledger、Checkpoint、领取、事件等机制，新增 `harness_operations`，旧的单 Operation 表在这个 schema 中不使用。

## 为什么要有 Batch Barrier

Chat Completions 的 Assistant 工具消息携带原始 tool_call_id；每个调用应对应一条结果消息。若 B 先返回，不应该为了节省等待把 B 的结果先发送给模型，也不能凭 Worker 内存补齐 A。否则 Worker 退出后就无法证明下一次请求中到底包含哪些结果。

`harness_store.py` 将已验证的 Assistant 消息、用量 applied 标记和整批 planned Operation 放在同一事务提交。Operation ID 从 Run ID、模型请求序号、批次位置派生，和模型提供的 call ID 分离；每个 call ID 在 Run 内唯一。每个 Operation 的 digest、Provider identity、execution_id、状态和结果独立保存。当所有当前批次的结果 confirmed completed，按原调用位置构造 tool messages，并在一个事务中推进 checkpoint。后续轮次不修改此前 Operation。

每次领取只执行一次模型调用或一次远端 RPC。恢复时优先检查 dispatching，再派发尚未派发的 planned，再轮询 running；这样多个模拟远端执行可以同时处于 outstanding 状态，但同一个 Worker 不会用线程并发发 RPC，一个 Run 同时只有一个有效租约。生产级操作级 Lease、并发限流和真正异步 fan-out 尚未实现。`available_at` 避免无意义地频繁领取等待中的 Run；不同 Run 可以在不同 Worker 上推进。

## 故障与取消：不要把未知当失败

如果 Worker 在提交 dispatching 之后崩溃，新的 Worker 依据相同 Operation ID 查询 Provider。查询得到已接受的 execution_id，就继续观察；如果不存在可靠结果，则该 Operation 变成 unknown，整 Run 停放，不再自动派发尚未开始的兄弟操作。已派发的其他操作可能仍在 Provider 内执行，不能承诺它们自动终止。后续人工核对需要确认每个独立效果后才能恢复或取消，不是简单地重新放入队列。

取消时，在事务中将 planned 标记 canceled，不再派发；已发送的 Operation 逐个调用 Provider.cancel 并保存实际观察。即使 Run 当时是 queued（例如 A 已运行、B 尚未 dispatch），也必须等待所有活跃操作确认，不能直接结束。已经 completed 的结果保留，取消后没有后继模型调用。模型请求的外部调用也并非可撤销，迟到用量仍保留。停放任务目前没有人工恢复入口。

## 有界循环和输入校验

- 每次模型输出允许直接 stop，或 1–4 个 `sandbox_probe` 调用；参数必须是空 JSON 对象，不接受未注册工具、重复 ID、非法文本或截断结果。
- 默认最多预留 6 个模型请求，可配置 2–32；每个调用都会消耗一次预算，而不是每次 Worker 尝试重新计数。已知用量门槛是下一次请求准入阈值，不是精确费用上限。
- 如果模型在最后可用的一轮提出工具批次，则提交模型用量和消息、明确失败，不执行无法交回模型的批次。
- 已结算但未应用的响应仍是不确定状态，禁止自动重发。历史按顺序保存，尚未做压缩、外部对象存储或跨 Run Session。

默认脚本化模型在第一轮请求两个 probe，第二轮请求一个 probe，第三轮返回结果摘要。因此测试能检查多批次与跨 Worker 恢复，而不是仅验证一个固定调用对。脚本化 token 为合成零值；模拟 Provider 返回 `sandbox-ok`，不代表执行过真实命令。

## 实验与复现

在仓库根目录设置两个独立随机的本地实验凭据，然后运行：

```bash
export AGENT_PG_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
export AGENT_DEMO_TOKEN=$(python3 -c 'import secrets;print(secrets.token_hex(24))')
docker compose -p agent-harness -f reference/compose.harness.yaml up --build -d --scale worker=2
docker compose -p agent-harness -f reference/compose.harness.yaml exec -T api \
  python /app/reference/smoke_harness.py
docker compose -p agent-harness -f reference/compose.harness.yaml exec -T api \
  python -m unittest discover -s /app/reference -p 'test_harness.py' -v
```

Compose 使用 PostgreSQL 16、初始化器、独立 API 与两个 Worker；宿主默认只绑定 `127.0.0.1:8767`。API 返回 `operations` 数组和 `usage` 汇总，SSE 仍使用 Run 的单调 seq。Smoke 检查三次模型请求、三个独立已完成 Operation、最终摘要、重复提交幂等性与连续事件序号。测试另外注入数据库时间和异常，检查 B 先完成、未知 dispatch、接管、批次事务回滚、取消、预算和 ID 校验；不要把注入时间等同于真实集群故障。原始结果由仓库的 PostgreSQL reference integration workflow 提供。

清理仅本次实验的容器和数据卷（会删除实验数据）：

```bash
docker compose -p agent-harness -f reference/compose.harness.yaml down -v
```

CLI `--harness` 支持明确确认后调用 Chat Completions HTTP 模型，但只绑定模拟 Provider；没有真实服务验证。此前固定 E2B probe 实验保持原样，不应该把同一份 Sandbox-local Journal 当作已验证的通用多操作 Provider。

## 下一步：从 probe 到 Workspace

现在可在一次 Run 中持久恢复多轮决策；尚不能执行真实代码任务。下一阶段应增加版本化 Workspace 文件 API：先实现受边界约束的读取与带 expected_version 的写入，以 operation ID 约束重试；工具输出采用结果引用、保留版本与摘要，限制上下文膨胀；最后再引入受控执行器和人工核对流程。这里先验证批次与稳定身份，不用替身伪造真实 Coding Agent 执行能力。

[上一章：统一 Cloud Agent](./unified-agent.md) · [工程实践目录](./)
