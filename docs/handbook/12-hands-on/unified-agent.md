# 12.12 统一 Cloud Agent：持久模型循环、用量与远端执行账本

第 12.11 章实现了 PostgreSQL 上的纯计算 Runtime Pool。本章将第 12.8–12.10 章的核心契约重新实现于同一个 PostgreSQL 参考工程，并使用可跨 Worker 恢复的两轮模型循环完成固定 Sandbox 探测。旧 SQLite 与 PostgreSQL 纯计算实验保留，不进行原地迁移。

![统一 Agent 执行链路](/diagrams/unified-agent.svg)

## 1. 统一的权威数据模型

| 表 | 责任 |
|---|---|
| runs / run_events | 调度、租约、终态、连续事件 |
| unified_profile | 固定模型配置与 Provider identity |
| checkpoints | Run 的 profile version、阶段、模型消息与下次可领取时间 |
| usage_ledger | 模型请求、Attempt、配置版本、已知或未知用量、响应是否已应用 |
| operation_ledger | 稳定 Operation ID、摘要、调用 ID、执行身份与远端结果 |

教学实现每个 schema 绑定一个不可变 Profile，Run 接受时在同一事务写入 checkpoint。API 进程不需要模型或 E2B 密钥。改变模型、Provider、预算或协议版本时使用新 schema；不存在在线迁移或多 Profile Worker 路由。credential_ref 仍是非秘密标签，不能证明实际账号归属；模型别名也不能保证模型权重不可变。

## 2. 有限状态的持久 Harness

本实验允许模型在第一轮请求一个 sandbox_probe 工具，参数必须为空。第二轮只允许根据工具结果生成最终文本。它是特意限制为两轮的持久 Agent Loop，而不是通用 Coding Agent。模型不能提交任意命令、选择任意 Sandbox、传递密钥或扩展权限。

| Checkpoint phase | 行为 | 提交边界 |
|---|---|---|
| first_model | 预留请求、调用模型、验证唯一固定工具 | 模型消息、已应用标记、planned 操作和下一阶段原子提交 |
| tool | 持久化 dispatching 意图、执行或查询原操作 | 远端观察与下一次等待时间/工具结果原子提交 |
| final_model | 从已提交历史恢复，发起第二次推理 | 最终模型消息、结果、用量已应用及终态原子提交 |
| done | 无后续执行 | 通过 REST/SSE 查询 |

每完成一个阶段便释放 Worker。远端仍运行时进入 waiting_remote，保存 available_at；其他 Run 可以使用空闲 Worker。下一位 Worker 取得更高 epoch 后继续，不需要保留前一位的内存。消息历史包含真实工具调用 ID，因此第二轮 Chat Completions 请求能够关联正确的 tool result。

## 3. 最危险的两个不确定窗口

模型调用预留与供应商 RPC 之间没有跨系统事务。若 Worker 在收到已计费用量之后、保存模型消息之前崩溃，新 Worker 不能从 Usage Ledger 推断完整模型输出。本实验将请求保留为 unapplied，即便用量 known 也进入 needs_reconciliation，不自动重发付费请求。迟到用量可独立结算，不能推进过期 Run。缺失或不一致的 token 信息同样停放。请求次数跨 Attempt 累计；已报告 token 阈值仍不是精确费用上限。脚本化模型记录合成零用量，不能当作真实供应商计费。

远端操作则先从 planned 原子进入 dispatching，之后才调用 Provider.start。崩溃后按原 Operation ID 查询，不直接重试 start；若查询无法确认结果则停放。固定探测的稳定键是 Run ID 加 :probe，模型的 tool_call_id 仅用于恢复消息关系。

取消尚未 dispatch 的 planned 操作可以直接取消。已 dispatch 的操作需要 Provider 观察确认。若远端已经完成，保留 completed 工具结果及用量，但取消后的 Run 不再进入最终模型轮次。这里 Run 的 canceled 表示不再继续任务，不表示已经发生的外部效果被撤销。已停放任务没有人工核对入口，不能通过取消将未知效果伪装成已确认终止。

## 4. 可运行的 Compose 参考项目

默认使用 ScriptedModel 与 PgFixture。后者在独立 PostgreSQL 连接及事务中维护 execution 记录、延迟完成和取消 tombstone，但仍与 Agent Store 处于同一数据库故障域。它不会启动真实容器、VM 或命令。

在仓库根目录：

```bash
export AGENT_PG_PASSWORD="$(python -c 'import secrets; print(secrets.token_hex(24))')"
export AGENT_DEMO_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(24))')"
docker compose -p agent-unified -f reference/compose.unified.yaml up --build -d --scale worker=2
docker compose -p agent-unified -f reference/compose.unified.yaml exec -T api python /app/reference/smoke_unified.py
```

本项目使用独立 Compose project、持久卷与 agent_unified schema，默认宿主端口 8766；不要与第 12.11 章使用相同 project name。复用[原 Run API](../../labs/agent-server.md)，将端口调整为 8766。任务返回 phase、model_profile、usage、operation_state、execution_id、tool_result 和最终 result。默认结果为 Probe result: sandbox-ok。

```bash
docker compose -p agent-unified -f reference/compose.unified.yaml exec -T api \
  python -m unittest discover -s /app/reference -p 'test_unified.py' -v
docker compose -p agent-unified -f reference/compose.unified.yaml down
```

测试使用随机专用 schema，结束后删除它们；请仅在演示数据库执行。down 保留卷；只有明确要删除数据时才使用 down -v。

## 5. 可选真实模型与 E2B 接入

默认 Compose 明确锁定 scripted + fixture，防止误调用付费供应商。若要尝试真实服务，可在具备 PostgreSQL 连接的独立 Python 环境安装 reference/requirements.txt，并设置 PYTHONPATH：

```bash
export PYTHONPATH=examples:reference
# AGENT_PG_DSN 指向专用演示数据库；通过安全方式设置连接凭据
export AGENT_UNIFIED_SCHEMA=agent_live_probe
export AGENT_MODEL_MODE=chat
export AGENT_MODEL_BASE_URL='https://your-provider.example/v1'
export AGENT_MODEL_NAME='your-model-name'
export AGENT_MODEL_CREDENTIAL_REF='my-account'
export AGENT_PROVIDER_MODE=e2b
# 设置 AGENT_SANDBOX_ID、AGENT_PROBE_NAMESPACE（已初始化的专用 Sandbox）
python reference/unified_service.py --role init
```

在 API 与 Worker 进程配置完全相同的非秘密配置。API 设置 AGENT_DEMO_TOKEN，运行 --role api。Worker 仅通过安全方式注入 AGENT_MODEL_API_KEY 和 E2B_API_KEY，安装并固定目标 E2B SDK 版本，再运行 --role worker --confirm-live。操作员需按[第 12.10 章](./e2b-provider.md)预先初始化 Sandbox-local Journal，保留原 namespace 并负责清理。禁止将真实用户目标直接解释为 shell 命令。本章使用与第 12.10 章相同的固定纯探测。

真实模型发送用户目标及工具结果至所配置供应商，可能计费；真实 E2B 连接也可能激活计费资源。API 仍是单用户教学服务，不能对公网开放。这里提供可选调用入口，并未获得真实供应商凭据或执行联网实测。

## 6. 验收与仍待完成的部分

CI 在真实 PostgreSQL 与两个 Worker 容器中执行默认 Compose smoke。十一项集成测试涵盖跨 Worker checkpoint、响应丢失恢复、未知远端结果停放、模型已计费但未应用、迟到结算与 fencing、取消前后竞争、配置隔离、事务回滚及实际本机 HTTP 模型适配和 API 查询。接管测试通过数据库连接注入过去的租约期限；没有模拟数据库行锁。

本轮并未实现通用 shell/长命令、完整 Session 历史树、真实远端日志流、Workspace Store、多租户身份及预算、严格金额预留、人工对账、PostgreSQL HA 或跨节点容灾。它证明的是有限状态 Agent 在同一事务模型中如何保存模型与工具进展，并明确不确定窗口。更一般的多轮 Harness 需要进一步引入持久 turn/operation 序号、动态计划、权限和消息压缩。
