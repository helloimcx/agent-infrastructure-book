# 11.1 可观测性：跨 Run、Attempt 与 Sandbox 的因果链

Agent 的任务生命周期可能远长于 HTTP 请求。单个 trace 如果被设计成持续数小时的长连接 span，既不利于采样，也容易混淆等待用户与执行计算。应区分持久业务身份和遥测传输身份。

## 1. OpenTelemetry 信号与业务事件

OpenTelemetry 提供 traces、metrics、logs 等信号的采集与导出机制。Span 描述一次操作，Span Link 可以关联因果相关但不属于同一父子树的操作。参见 [Traces](https://opentelemetry.io/docs/concepts/signals/traces/) 与 [Trace API](https://opentelemetry.io/docs/specs/otel/trace/api/)。

Run event 则是权威业务事实，需要在状态事务中提交。Telemetry 可能因采样、网络故障、采集器限流而丢失；不能依靠 trace 判断某个外部工具是否执行成功。

![Run 可观测性](/diagrams/run-observability.svg)

建议每次接受请求、领取 Attempt、模型调用、工具调用、Sandbox 操作分别建立有界 span；通过 run_id、operation_id、attempt_epoch 与适当的 trace context 或 span link 关联。跨长时间等待或重新激活时可以创建新 trace，并连接之前的业务因果，而不是强行维持原 span。

## 2. 指标设计

| 指标 | 类型与单位 | 建议聚合维度 |
|---|---|---|
| run_accepted_total | Counter / 次 | task_type |
| run_terminal_total | Counter / 次 | outcome、task_type |
| run_queue_duration | Histogram / 秒 | pool、priority |
| run_active | Gauge 或 UpDownCounter / 个 | pool |
| model_request_duration | Histogram / 秒 | provider、model |
| sandbox_ready_duration | Histogram / 秒 | runtime_class、warm |
| lease_lost_total | Counter / 次 | pool、reason |
| unknown_operation_total | Counter / 次 | capability_type |

名称是本书示例而非 OTel 强制语义约定。实际选型应明确单位与导出后端命名规则。run_id、用户 ID、完整 URL 等高基数字段不要作为常规指标标签；通过日志、trace 或 exemplar 定位具体任务。指标标签也不能含用户秘密。

## 3. SLI、SLO 与失败归因

任务成功率应使用明确的 eligible runs 作为分母。例如在观察窗口内终态且符合服务承诺的任务有 10,000 个，其中 9,850 个通过业务验收，则成功 SLI 为 98.5%。如果目标为 99%，允许 100 个失败，本例实际 150 个，超出错误预算 50 个。用户主动取消是否排除应事先定义，不能为改善指标事后修改口径。

首个有用事件 SLI 应排除无意义 heartbeat，并说明从持久接受还是用户发起开始计时。等待批准可以单独统计；不要静默将其从所有用户体验指标中剔除。端到端任务恢复时间从可观察故障开始，直到恢复到可继续执行状态，而不是只测 VM 启动。

## 4. 故障归因和报警

区分用户输入错误、模型决策失败、供应商限流、Sandbox 创建失败、基础设施故障、权限拒绝、未知副作用。模型完成不代表 Run 成功，测试失败也不一定是平台故障。应按任务验收标准分类。

报警关注持续错误预算消耗、队列年龄、无进展 Run、孤儿资源和未知操作积压。单次瞬时失败可作为调查信号，不必全部触发高优先级通知。恢复演练应同时核对事件与遥测；二者不一致时以权威业务记录为准。

## 5. 数据安全

默认不记录完整模型提示、工具参数、文件内容、API Key 和 Cookie。诊断确需正文时，采用授权、最短保留、脱敏及隔离存储。trace context 是关联信息，不是认证凭据。

本章为接入设计，当前本地服务尚未集成 OTel SDK 或 Collector，不能把其 SSE 日志称为完整分布式追踪。
