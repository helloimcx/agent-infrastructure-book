# 术语表

本书使用以下工作定义，不要求不同产品采用同样命名。判断两个概念是否相同，先问它们的权威记录在哪里、身份何时改变，以及哪一方能够拒绝陈旧写入。

## 任务、身份与历史

| 术语 | 本书定义 |
|---|---|
| Harness | 组织模型请求、上下文投影、工具校验与控制循环的逻辑。 |
| Runtime | 承载 Harness 的执行、调度、持久化、恢复与事件输出机制。 |
| Agent | 可跨 Session、Run 或 Activation 持续存在的逻辑身份；不是固定进程。 |
| R1 | 全书贯穿的「修复一个失败测试并交付可核查结果」教学问题名称；不意味着所有独立实验共享同一 Run ID 或数据库。 |
| Run | 受理后的一个逻辑任务执行记录；在 Worker 失败或接管后仍保留同一个 Run ID。 |
| Attempt / 领取世代 | 一次驱动 Run 的执行机会；重新领取可以改变 Attempt 或 epoch，不能据此推断外部动作未发生。 |
| Session | 跨多次交互/Run 的历史与相关状态；head 指向当前分支，revision 识别竞争，包括回退后的 ABA。 |
| Worker | 消费任务并驱动运行的执行单元，不一定是独立进程。 |
| Activation | 持久 Agent 身份取得临时计算资源的时段，不等同 Run 或任何特定 Worker。 |
| Request key | 客户端对同一受理意图的稳定键；须与作用域和请求摘要绑定。 |
| Lease | 在限定条件和期限内拥有某项职责的授权；不能自动阻止旧进程继续计算或已经发出的外部请求。 |
| Fencing token / epoch | 权威写入点用于拒绝过期持有者的单调世代；Run 的领取世代、资源世代、策略版本各自独立，不能混用。 |

参见 [持久受理](/handbook/03-agent-runtime/agent-server)、[Session](/handbook/03-agent-runtime/session)、[Runtime Pool](/handbook/03-agent-runtime/pool)。

## 执行、存储与恢复

| 术语 | 本书定义 |
|---|---|
| Operation ID | 逻辑工具动作的稳定身份；重试或接管应保留。仅有 ID 不等于外部服务承诺幂等。 |
| Execution ID | 执行服务内一次实际执行的身份；通常还需结合 Provider/Journal identity 才能定位原结果。 |
| Tool Call ID | 模型协议中关联一次工具调用与响应的标识，不自动具有跨重试或跨服务的幂等语义。 |
| Receipt / 回执 | 外部系统或执行服务提供的结果证据；本地 pending、日志或一次空查询均不能替代。 |
| Pending / Unknown | 前者表示已记录意图或仍未结算；后者表示结果缺乏足以判定的证据。具体状态机有各自枚举；两者都不是成功或安全重试的授权。 |
| Sandbox | 对不可信执行施加资源与安全边界的环境；普通本机目录或固定命令实验不能证明安全隔离。 |
| Workspace | 执行环境中的文件与工作状态；可变工作树与不可变 manifest/version 不同。 |
| CAS | 在版本更新语境中为 Compare-And-Swap（比较并交换）；在产物存储语境中为 Content-Addressed Storage（内容寻址存储）。二者分别约束更新竞争与对象完整性。 |
| Artifact | 可被核验和交付的不可变产物；应绑定内容摘要、来源/作用域及授权，而不只是文件路径。 |
| Remote-ready | 快照的必需依赖已持久、可访问并通过发布校验的恢复状态；不是运行已恢复或无副作用。 |
| Cursor | 某一流的消费者已连续应用到的读取位置；事件序号与日志字节偏移是不同坐标。 |
| Projection | 从权威状态或事件派生的可重建视图，例如索引、上下文或仪表盘；完整性和滞后必须单独说明。 |
| Checkpoint | 可恢复进度及其必要依赖的约定记录；恢复资格还取决于外部效果、资源身份和版本证据。 |

参见 [Durable Execution](/handbook/03-agent-runtime/durable-execution)、[Workspace 版本](/handbook/05-execution-environment/workspace-versions)、[Event Store](/handbook/07-state-and-memory/event-store)。

## 记忆、安全与运维

| 术语 | 本书定义 |
|---|---|
| Source revision | 来源记录的修订身份；来源被撤回或更正后，旧候选不能凭索引仍存在而继续发布。 |
| Capability | 绑定主体、操作、资源、受众和有效条件的有限权限；不是模型生成的凭证或任意 API Key。 |
| Approval | 用户或授权方针对明确意图和输入摘要的许可；需在实际受理时验证作用域、版本、撤回与消费状态。 |
| Reservation | 权威账本预留的调用或预算资格；预留、实际执行、结算是不同事件。 |
| Policy generation | 策略版本，用于拒绝旧授权；不等同 Worker epoch，也不能撤消已经提交的外部效果。 |
| SLI / SLO | 可核验的服务水平指标与目标；必须声明分母、时间窗口和未知结果的处理。 |
| Recovery point / RPO | 恢复点及可接受的数据丢失范围；数据库 restore 成功不表示外部系统也回到同一位置。 |
| RTO | 从故障到达到约定恢复服务条件的目标时长；只读可用、允许接受新 Run 和允许继续旧动作的恢复时刻可能不同。 |

参见 [记忆流水线](/handbook/07-state-and-memory/memory-pipeline)、[能力授权](/handbook/10-security/capability-authorization)、[可靠性与成本](/handbook/11-production-engineering/reliability-cost)。

[返回六篇正式目录](/handbook/)
