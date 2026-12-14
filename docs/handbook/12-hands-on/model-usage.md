# 12.9 模型配置、请求预算与 Usage Ledger

任务从一个 Worker 接管到另一个 Worker 时，不仅需要恢复上下文，也要恢复模型配置和累计资源消耗。否则运行中的任务可能突然切换供应商、模型或预算。一次模型请求也可能已经收费，但 Worker 未收到响应。只在 Run 成功时统计 token 会系统性低估成本。

## 1. 不可变配置与身份

本实验的 Profile 包含 base_url、model、credential_ref、adapter contract、调用超时、累计请求次数上限和已报告 token 阈值。对规范化 JSON 计算 SHA-256，得到 model_profile 版本。credential_ref 是操作员指定的非秘密标签，不是 API Key，也不能证明实际 Key 的账户归属。

生产中应将 profile_version 与每个 Run 在接受事务中绑定；调度器只分配支持该版本的 Worker。教学实现采用更简单的单数据库单 Profile 约束：所有 Run 隐式绑定同一不可变版本，API 与 Worker 启动时校验配置完全一致，拒绝与旧纯计算、远端执行数据库混用。切换配置需新建数据库，不支持在线迁移或多 Profile 并行。模型名称也可能是供应商动态别名，因此此指纹锁定请求配置，不证明底层模型权重永远不变。

API 进程仅需非秘密配置，实际 Key 仅在模型 Worker 中注入。不要把秘密放在 URL 路径或 credential_ref 中。

## 2. 调用次数、用量与结算不是同一概念

| 账本状态 | 含义 |
|---|---|
| pending | 本地已预留请求 ID，尚无可确认用量；可能尚未发出，也可能已发生费用 |
| known | 供应商返回有效的 prompt、completion、total tokens |
| unknown | 调用失败或未返回可信用量；不是零 token |

每个实际尝试生成独立 request_id，记录 Run、Attempt epoch、Profile 版本。请求前在有效 lease 的事务中预留调用并写事件；响应到达后独立结算账本。若 response_id 可用则记录为辅助核对标识，不作为跨供应商的唯一收费键。

已失去 lease 的 Worker 不得推进 Run 状态，但允许结算它先前预留的请求。这一结算只改变账本，不改变新 Worker 的执行资格。重复结算不会覆盖已结算记录。进程被强制终止时 pending 保留，后续调用因不确定用量而被阻止；本实验没有人工账单核对或 pending 自动清理接口。

[Chat Completions API 参考](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)将 usage 定义为可选字段，包含 prompt_tokens、completion_tokens、total_tokens。实际适配器在校验模型输出之前观察 usage，因此 length 等不完整输出仍可留下已知用量。缺失、负数、非整数或不一致的计数进入 unknown。

## 3. 预算控制边界

请求预留次数跨 Attempt 累计。即使旧进程崩溃，也不能通过重启清空预算。每次预留前检查累计请求次数、已报告 token 总数与是否存在不确定账目。达到阈值或存在 pending/unknown 时停止发起新请求。单轮调用也有 max_tokens 与适配器轮数限制。

这里的 token 阈值是下一次请求的准入条件，不是精确上限。例如已用 98 tokens，阈值 100，下次调用实际返回 30 tokens，总量仍可能达到 128。生产硬预算需要可信的输入 token 计数、最大输出与价格表、原子预留、实际结算、并发配额和供应商侧限制。缓存、推理 token、计费单位及价格变化也要单独建模。请求超时不表示没有成本。本实验不计算金额，也不保证供应商不重复处理网络请求。

## 4. 运行与配置

在 API 和 Worker 两个终端配置相同的非秘密环境变量（地址与模型由使用者自行选择）：

```bash
export AGENT_MODEL_BASE_URL='https://your-provider.example/v1'
export AGENT_MODEL_NAME='your-model-name'
export AGENT_MODEL_CREDENTIAL_REF='my-provider-account'
export AGENT_MODEL_MAX_CALLS=8
export AGENT_MODEL_REPORTED_TOKEN_LIMIT=10000
```

API 终端：

```bash
export AGENT_DEMO_TOKEN='local-demo-token'
python examples/metered_agent.py --role api --db metered-demo.db
```

Worker 终端仅通过安全方式注入 AGENT_MODEL_API_KEY，再运行：

```bash
python examples/metered_agent.py --role worker --db metered-demo.db
```

复用[原 Agent Server HTTP 调用](../../labs/agent-server.md)。GET /runs/:id 新增 model_profile 和 usage，其中包含 reserved_calls、known_calls、unknown_calls、pending_calls、reported_total_tokens。模型工具仍只有纯计算 analyze，不是任意代码执行。真实供应商会接收用户目标并可能产生费用，需用户授权，不要提交秘密。

## 5. 验收

```bash
python -m unittest discover -s examples -p 'test_metered_agent.py' -v
```

八项测试使用本机 HTTP 供应商替身与真实 SQLite 事务，验证两轮工具调用用量、缺失用量阻止下一次请求、截断输出仍有用量、配置与数据库隔离、接管后的 pending 及迟到结算、跨 Attempt 调用次数、token 阈值超出边界、HTTP 查询。未使用实际模型供应商，也未验证费用对账、生产级租户配额或多机调度。

延伸：[模型与能力网关](../08-capabilities-and-protocols/gateways.md) · [可靠性与单位任务成本](../11-production-engineering/reliability-cost.md)。
