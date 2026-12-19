# 12.27 密钥与工作负载身份：受限模型代理

在 Cloud Agent 中，Sandbox 执行不可信项目代码；即使 Sandbox 无网络、没有供应商密钥，如果 Worker 持有长期 API Key，Worker 的入侵仍可能影响整个模型账户。本节以此前双 Cell 工程为例，将模型请求能力与模型供应商密钥解耦。

本节区分三类身份：用户的 tenant/user/project 授权、可信 Runtime 的 Run claim，以及代表一次已准入模型请求的短期 capability。只有代理接触供应商 API Key。**这是可运行的短期应用能力参考实现，不是 SPIFFE/SPIRE、OIDC workload attestation、STS 或 KMS 产品验证。** L4 证据以固定源码和真实 CI 为准，模型为本地 HTTP fixture。

## 1. 边界与服务拆分

```text
user ── Gateway ── tenant PG ── Worker Runtime
                        │           │ ① reserve request
                        │           │ ② grant(run, worker, epoch, req)
                        │           ▼
                        └───── Model Secret Broker ── upstream model
                               │   ③ 读取 checkpoint       API Key
                               │   ④ consume + commit
                               │   ⑤ bounded completion
                                ── Identity Operator (rotate/disable)
Worker Runtime ── Provider ── networkless command Sandbox
```

真正的 API Key 仅注入对应 Cell 的 Model Broker（实验中的上游 fixture 也必须知道测试 key）。alpha、beta 各有独立进程、独立 SQL 登录、独立上游地址和凭据。Worker 原先的 AGENT_MODEL_API_KEY 被置为空，使用本 Cell 的 bootstrap bearer；Broker 配置只持有其 SHA-256。Gateway、Control、Monitor、Artifact Broker 和 GC 不接收模型凭据。Sandbox 继续使用独立无网络短命命令容器，既无 bootstrap token，也无供应商密钥。

bootstrap 是操作者预配置的高熵静态 Cell 凭据；不是从 Kubernetes ServiceAccount、硬件或 VM 身份做远程证明。相同 Cell 的 Worker 可以共享凭据，Worker ID/epoch 是可信 Runtime 在 PG 中的逻辑 claim，并非独立密码学身份。Cell 内 Runtime DB 角色具有创建/更新本 Cell Run 和用量账本的权限；被攻破的 Runtime 仍能创建本 Cell 的合法模型调用。不能把这种代理当作抵抗 Runtime 任意行为的完整沙箱。

## 2. 一次模型请求的授权协议

既有 Harness 在每个模型外部调用前，在有 fencing 的 claim 中持久化 usage_ledger.pending；租户累计调用配额仍在该事务中执行。Worker 不把 prompt、上游 URL、model name 或 tools 交给代理，而是发送：

```json
{"run_id":"<32 hex>","worker":"<32 hex>","epoch":3,"request_id":"<32 hex>"}
```

- `POST /identity/grant`：验证 Cell bootstrap；读取当前 Run worker/epoch、未过期 claim、pending 且未 applied 的 reservation、固定 Profile、model phase 和 checkpoint。记录高熵 32 字节随机 token 的 SHA-256、固定 checkpoint 摘要、身份 generation、到期时间，事务提交后返回 capability。
- `POST /model/complete`：同时验证 Cell bootstrap 与 capability；只接受 capability 字段。行级独占锁保护一次性消费，重新检查 generation、PG 时钟到期、reservation、Run 状态与 epoch、history digest。先提交 consumed，再由代理基于 **PG 中的 checkpoint** 和不可变 Profile/注册表构建有界、非流式 Chat Completions 请求。
- 代理只返回结构化 reason/message/response_id/usage；拒绝含供应商密钥原文的返回，错误响应统一，无请求/凭据日志。Worker 沿用现有用量结算、协议验证、工具批次与交付门禁，不新增自动重试。

默认 capability TTL 30 秒，最大 60 秒；一次 reservation 只签发一个 token，不允许过期后重新签发同一 request。发起新模型请求仍需正常 usage reservation。这不是访问 S3 的票据，也无法在 Sandbox 内调用任意 API。

## 3. 代际、撤销与审计

每 Cell 拥有非所有者 `agent_model_<tenant>` 和独立 `agent_identity_<tenant>`。前者只读取必要的 Run/usage/checkpoint/profile 列，不能写 Run 或 usage，不能更新策略 enabled/generation，不能读 Workspace 或其他租户；后者仅查看 capability 元数据并修改代际/启用状态，不能读取 checkpoint、供应商 key 或改变消费状态。runtime 无新身份账本权限。

`model_identity_policy` 与 `model_capabilities` 行锁串行化策略、签发与消费事务。代际变化使所有旧的未消费 token 立即不可用，disable 拒绝本 Cell 的新签发和消费。enable 同样递增 generation。变更记录写入小型 `model_identity_audit`，不包含原始 token、prompt 或供应商密钥。到期和代际检查按 PG 时钟执行。撤销与消费在同一策略锁下有明确的先后；已经 committed consumed 的调用不能追回，供应商侧实际执行时间也可能晚于本地授权检查。取消和接管均在消费时重查，但检查之后的并发取消不能撤回已准入调用。

操作员不经模型 HTTP 入口修改策略；使用独立 CLI：

```bash
dc run --rm identity-a rotate
dc run --rm identity-a disable
dc run --rm identity-a enable
```

在本实验中每次请求自动签发新 capability；bootstrap 和供应商 API Key 的轮换仍需要受信运维更新环境注入并重启相关进程，配合 generation 轮换。代际轮换不等同于供应商撤销旧 API Key，不是自动 Vault/STS renewal。

## 4. 外部效果不确定性

| 故障位置 | 持久状态 | 恢复原则 |
| --- | --- | --- |
| 签发完成但应答丢失 | issued | 同 request 禁止再签发；Worker 停放未知结果 |
| 消费提交后、请求发送前进程失效 | consumed | 不再执行；无法证明未发送 |
| 请求发送后、结果未记录 | consumed | 不再执行；人工对账 |
| 上游结果不可信或原文含密钥 | unusable | 返回统一 503，不给 Worker 原文 |
| 结果完成且返回 | returned | Worker 仍以 Usage Ledger 和 checkpoint 提交为准 |

这里的 consumed 是本地代理门禁，不是供应商提供的端到端 exactly-once；不能证明远端一定收到，也不能取消已在途的操作。returned 也不意味着计费已知或模型结果已提交；原先的 usage 与不确定状态处理仍是业务权威。

明文检查只拒绝供应商 key 的原始字符串，不保证检测编码、分段或变形后的泄漏；高权限进程和 Docker daemon 仍受信。生产应采用独立网络与 TLS/mTLS、真实工作负载证明、外部 Vault/KMS/供应商短期凭据、网络 egress allowlist、按 request ID 关联供应商用量和审计、限流以及明确的撤销 SLA。

## 5. 复现实验

依次应用 12.24–12.26 Compose 文件，再加第四层 override。为两个 Cell 单独配置 AGENT_MODEL_A/B_DB_PASSWORD、AGENT_IDENTITY_A/B_DB_PASSWORD，生成随机 bootstrap（AGENT_WORKLOAD_A/B_BOOTSTRAP）并计算 SHA-256（AGENT_WORKLOAD_A/B_BOOTSTRAP_HASH），不得将实际值写入源码。示例 CI 使用合成值、两个本地模型 HTTP fixture、真实 PostgreSQL 16、Docker 及 MinIO；将两 Cell 模型调用配额设置为 40。

```bash
dc() {
  docker compose -p agent-identity \
    -f reference/compose.tenant-cluster.yaml \
    -f reference/compose.secure-tenant-cluster.yaml \
    -f reference/compose.lifecycle-cluster.yaml \
    -f reference/compose.identity-cluster.yaml "$@"
}
dc up --build -d --scale worker-a=2 --scale worker-b=2
python reference/smoke_lifecycle_cluster.py
PYTHONPATH=examples:reference python -m unittest discover -s reference -p 'test_model_proxy_contract.py' -v
```

完整 `model-identity-e2e` CI 还通过合成凭据的短命测试进程执行 `test_identity_pg.py`（先停 Worker，避免测试 claim 竞争），验证：

- 两 Cell 真正修复并运行测试；恢复 Run 沿用代理、独立回执，alpha 9 次模型调用对应 9 个返回的 capability。
- Docker inspect 验证两个代理分别独占对应供应商 key，Worker 无供应商 key。
- 拒绝跨 Cell 凭据与 token、任意 payload、重签发、并发消费和重放；拒绝过期 token、撤销代际、旧 epoch、取消和改变 checkpoint 的 token。
- 真实数据库角色拒绝越权读写；代理拦截上游故意回显 key；消费后/上游返回后的故障不重新 dispatch。

本章没有验证真实云凭据服务、真实 LLM 或恶意宿主上的信息隔离，不能据此宣布生产 Secret Management 已完成。
