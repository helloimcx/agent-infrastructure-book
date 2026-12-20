# 12.28 可观测性与对账基础设施

Agent 的真实故障不是一次 HTTP 500，而是本地和远端对同一外部效果的认知不同步：模型可能已收费、命令可能已运行，但 Worker 没有拿到可提交的回执。仅看运行日志无法判断是否可以安全重试。接续 12.27，本节把持久账本、有限维度指标与人工恢复协议接到同一双 Cell 参考工程中。

> **证据先读：**CI 覆盖 PostgreSQL／Docker 对账与只读观测契约；可选 Prometheus/Grafana 栈和告警通知未在此验收。

## 1. 观测面不是执行面

```text
                         PostgreSQL tenant cell
                ┌─────────────┬───────────────┬────────────┐
Worker/Control ─► Run / Events│ Usage / Cap   │ Ops / Sandbox
                └─────────────┴───────────────┴────────────┘
                             │ metadata only
                  ┌──────────┴───────────┐
                  ▼                      ▼
              Observer            Reconciliation Controller
            /metrics /trace        discover / revise cases
                  │                      │
        Prometheus / Grafana         case + snapshots
                                         │ exact revision
                                         ▼
                                  Recovery Operator
                              abort_model / lookup_command
```

每个 Cell 独立 Observer、Reconciler、Recovery 身份。Observer 的 PG 登录仅有列级 SELECT；不能读取 goal、checkpoint history、工作区、command log、模型响应 ID 或 capability token digest。Reconciler 只能执行固定 discovery 存储函数；Recovery 只能读取案件和历史快照、执行固定 approval 存储函数。二者没有 Run 通用更新权。函数使用固定 schema、明确 search_path、禁止 PUBLIC 执行，所有关键状态迁移发生在数据库事务内。Runtime 不可读写新增对账账本（既有 Runtime 仍是受信任的本 Cell 执行主体，并非恶意 Runtime 防护）。

## 2. 指标与关联时间线

| 指标 | 诊断用途 |
| --- | --- |
| `agent_runs{state}` | 排队、执行、停放、终态分布 |
| `agent_model_usage{state}`、`agent_usage_unapplied` | pending/known/unknown 与未提交用量 |
| `agent_model_capabilities{state}` | 签发、消费、返回、不可用 |
| `agent_operations{state}` | planned/dispatching/running/unknown 等操作状态 |
| `agent_sandbox_resources{state}`、`agent_sandbox_nodes{health}` | 资源生命周期和节点健康 |
| `agent_reconciliation_cases{kind,status}` | 开放及已审批案件 |
| `agent_reported_model_tokens` | 供应商报告的已知 token 累计量，不是准确账单 |
| `agent_oldest_parked_age_seconds` | 当前仍停放 Run 的最近事件至今最大时长 |

指标每次用 PG 只读 repeatable-read 快照查询，状态 label 为固定枚举且补零；禁止 Run ID、Operation ID、用户、路径、模型响应作为 label。所有指标是当前账本投影 gauge，而非从进程内计数推断的 exactly-once counter。大规模生产应增加聚合表/增量投影和独立只读副本、分区归档；本章的有限 demo 不提供性能 SLA。Prometheus 抓取与告警示例基于固定 cell 标签；Grafana 看板按 Cell 展示，规则包含 Observer 不可达、停放超时、节点异常。未配置通知接收者。

`GET /trace/<run_id>?after=0` 是授权运维查询，不是面向用户的 Trace 服务。它返回 Run epoch、事件 seq 与时间戳、模型 request ID/状态/用量/capability generation、operation ID/快照摘要/已记录执行 ID、资源与节点 ID、案件决策 ID。事件最多 200 条，next_after 用于续页；其他关联数据有上限。这是跨持久账本的关联时间线，而不是 OpenTelemetry span 或实时分布式追踪。仅同 Cell 高熵 bearer 可访问；跨 Cell 正确凭据查询不存在的 Run 返回 404。指标无需 bearer，因此 HTTP 只绑定本机 loopback，不能把它暴露给不受信任进程；真实部署需要 mTLS、网关、RBAC、访问审计及限流。

## 3. 对账协议与证据版本

Controller 扫描 `needs_reconciliation` Run，依据 Run 当前 epoch 建立案件。保存最小证据：checkpoint phase/Profile、事件 seq、是否收到 cancel、已记录模型 request/usage/capability 状态、命令 intent/snapshot/execution ID、资源的状态和身份。证据变化（例如晚到 usage settlement）会追加不可变 snapshot，并递增 revision；重复发现不产生新 revision。批量扫描限制 100，Run 行锁与 SKIP LOCKED 避免相互抢占，控制器不主动修改 Run，不发远端命令。

| 案件类型 | 可批准动作 | 安全约束 |
| --- | --- | --- |
| model_uncertain | abort_model | 不确定或未提交模型用量存在；无未决外部操作；不发模型请求、不改账本、不退款 |
| command_uncertain | lookup_command | 单个 unknown 命令、原执行快照存在、所有模型用量已知且 applied、无取消请求/其他未决操作、资源仍 ready |
| other_parked | 无 | 保留停放，留待人工调查 |

批准时同时校验 run_id、parked_epoch、revision、当前证据与 decision_id；锁顺序为 Run、案件、用量和 capability。与 Worker 相同的 Run 行锁防止 stale epoch 的更新。操作者提供外部证据摘要引用（SHA-256 格式），服务不验证该外部文档内容或证明供应商效果；这是受信任人工决定而非自动财务核对或双人审批。重复同一完整决定返回未再次应用，其他或过期的决定拒绝。决策/Run event 与状态修改在一个事务内完成。

## 4. 为什么只恢复 lookup

```text
original operation planned
    -> dispatching (snapshot persisted)
    -> provider accepted original operation_id
    -> reply lost -> unknown -> needs_reconciliation
    -> case OPEN v1 -> operator approves lookup
    -> dispatching + queued (same operation_id, same digest)
    -> new claim epoch -> provider lookup only
    -> validate original receipt -> normal batch/verification gate
```

禁止回退到 planned，因为这会触发提交分支。若远端仍不可查询、原执行不存在或返回错误身份，正常校验继续停放，下一次 epoch 产生新案件；不会伪造成功。正常用户取消可走原有 cancel 流程。批准案件不是证明恢复成功，最终结果仍看 Run 的真实回执与交付门禁。模型 abort 不撤回已在途效果，保留其累计调用配额与未知费用；终态后现有 Control Plane 依据资源账本回收可安全退役的资源。

## 5. 运行与实验

延续 12.24–12.27 的环境，用每 Cell 不同的强随机密码设置 AGENT_OBSERVER_A/B_DB_PASSWORD、AGENT_RECONCILER_A/B_DB_PASSWORD、AGENT_RECOVERY_A/B_DB_PASSWORD；分别生成 trace bearer，Observer 只注入 AGENT_TRACE_A/B_HASH（SHA-256 十六进制），原值仅由授权查询端持有。禁止提交实际密码或 token。建议全新专用实验库，非生产迁移脚本。

```bash
dc() {
  docker compose -p agent-ops \
    -f reference/compose.tenant-cluster.yaml \
    -f reference/compose.secure-tenant-cluster.yaml \
    -f reference/compose.lifecycle-cluster.yaml \
    -f reference/compose.identity-cluster.yaml \
    -f reference/compose.observability-cluster.yaml "$@"
}
dc up --build -d --scale worker-a=2 --scale worker-b=2
curl -fsS http://127.0.0.1:8777/metrics
curl -fsS -H "Authorization: Bearer $TRACE_A" "http://127.0.0.1:8777/trace/$RUN_ID"
dc run --rm recovery-a list
# Read the current case and retain reviewed evidence before approving:
dc run --rm recovery-a approve --run-id "$RUN_ID" --epoch "$EPOCH" \
  --revision "$REVISION" --decision-id "$DECISION_ID" \
  --action lookup_command --evidence-ref "$EVIDENCE_SHA256"
```

可选监控栈：为 Grafana 配置 AGENT_GRAFANA_PASSWORD 后，`docker compose -p agent-monitor -f reference/compose.monitoring.yaml up -d`。它提供本机 Prometheus :9090 和 Grafana :3000；读取本机 Observer。示例固定镜像 tag 供 lab 复现，非生产安全版本推荐。Prometheus/Grafana 配置与查询在源码提供，默认 CI 不拉取这两个镜像；不将静态配置等同于真实监控系统验证。

`observability-contract` 验证有限 label、补零和 Dashboard 查询；`observability-reconciliation-e2e` 在完成两 Cell 真实 Docker 交付及逻辑 restore 后，停止 Worker 并用独立测试 Worker 注入故障：

- 模型 fixture 故意回显供应商 key，最终停放；对账后取消 Run 但保留未知用量，拒绝自动重发。
- 模拟晚到的已知 usage：旧 revision 拒绝，生成第二版证据。
- 向真实 Docker Provider 提交命令后丢失提交与查询回应；批准仅查询原 operation ID/真实 execution ID，最终验证交付，并确认资源回收。
- 数据库角色与 HTTP 查询跨 Cell/敏感列越权拒绝；验证聚合指标、关联时间线、重复决定。

上述 L4 证据以 GitHub Actions 的实际结果为准；尚没有真实云、真实 LLM 供应商计费对账、跨主机故障、OTLP exporter 或实际告警投递证明。
