# 9.6 Project Coordinator：从任务并发到项目级持久协作

> V3 正文 · L2 官方 Projects 产品文档；L1 社区逆向观察及本文机制推导；L4 可独立运行的 SQLite 等待、唤醒、版本冲突与通知策略实验。不是 Anthropic 内部架构的源码还原。

用户正在手机上讨论 R1 的修复方案，顺手提交另一个依赖升级任务，随后离开。第一个任务提交 PR 后等待 CI，第二个任务仍在调查；与此同时，旧分支的测试回调到达、一个新问题需要用户决策、两个执行者都想把发布约定写入项目记忆。若每个 Agent 都直接给用户推送进展，他必须不断阅读无关消息。若唯一的主 Agent 同时执行所有工作，又会阻塞新的对话。

问题不只是如何启动多个 Agent，而是如何在目标不断变化、执行槽位有限、消息可能重复且人类注意力有限的条件下，**证明哪些工作应继续、哪条证据属于当前目标、何时需要人，以及结果是否已经真正交付**。

## 1. 先划清产品事实与实现猜测

[Claude Code 官方 Projects 文档](https://code.claude.com/docs/en/claude-projects)（2026-12-31 查阅）描述了新版 Project：协调对话将工作分给独立线程，云端线程有各自的上下文、代码分支，并继承项目级资料；Overview 汇集任务状态与等待决策。电脑关闭后云线程仍可继续，但本地线程是否可用依赖本机。新版正处于 beta，区别于只组织对话和文档的经典 Projects，具体账户可用性见[帮助中心](https://support.claude.com/en/articles/9517075-what-are-projects)。

Ludamn 在 2026-12-28 的[文章《Claude Project: Harness 设计的巅峰》](https://x.com/ludamn513/status/2137524128374784121?s=19)中，结合社区逆向材料，报告了原消息引用、显式结束 Turn、PR 订阅、静默汇报和按版本更新记忆等细节。[可读文章镜像](https://digest.hustwj.com/articles/Claude%20Project%EF%BC%9AHarness%20%E8%AE%BE%E8%AE%A1%E7%9A%84%E5%B7%85%E5%B3%B0)（2026-12-31 查阅）。这些是值得检验的设计线索，不是官方公开协议。下文不假定其具体工具名、计时阈值、存储引擎或进程拓扑在未来不变。

本文提出一个独立的参考架构：它解释实现上述行为需要什么约束；SQL、状态机、计时策略与实验数字均是本书设计，而非 Claude 产品测量结果。

![项目交互、独立线程与持久控制面](/diagrams/v3-project-coordinator.svg)

图 9-3：Coordinator 是人类交互层，不占有各线程的执行槽位；Overview 从持久状态和证据投影，事件是推进工作的提示而非成功证明。[查看可缩放原图](/diagrams/v3-project-coordinator.svg)。

## 2. Thread、Session、Run 与 Turn 不应共用一个状态字段

设计一个项目的资源模型：

| 实体 | 稳定身份与作用 | 生命周期 |
|---|---|---|
| Project | tenant + project_id，权限、资料与项目目标 | 跨多次用户交互 |
| Message | project + message_id，原始内容和作者 | 不可变历史；修订用新消息 |
| Thread | project + thread_id，逻辑任务、原始目标引用、验收合同 | 从委派到终态，可以跨多轮执行 |
| Session | session_id，上下文历史及 revision | 可换模型或清理上下文，保留历史因果 |
| Run / Attempt | 逻辑执行及具体领取代际 | 按需使用 Runtime 和 Sandbox |
| Wake | 原因、等待代际、事件引用 | 创建、领取、处理结果持久化 |
| Turn | 一次被唤醒后的模型与工具活动 | 可以结束而 Thread 仍等待 |

Thread 是本文新增的产品层聚合，不替换 [Session 历史树](../03-agent-runtime/session.md) 或 [Run 的 lease 与 fencing](../03-agent-runtime/pool.md)。一个 Thread 可以映射到多个 Run，也可以由一个逻辑 Run 多次挂起与继续；关键是映射显式，不能通过一个 Session ID 推测用户目标是否完成。

设用户给出消息 M1：「修复 R1，只有完整测试通过才合并，保留旧 API」。Coordinator 转述成「修 R1」。丢掉兼容约束后，执行者可能很快交付一个破坏 API 的补丁。委派不应只保存改写后的 prompt，至少需要：

```text
delegation(
  project_id, thread_id, idempotency_key,
  original_message_refs=[M1], goal_revision,
  desired_outcome, acceptance_contract,
  allowed_capabilities, input_artifact_refs, budget
)
```

执行者读取可授权访问的原消息及必要附件，而不是接收整个项目聊天复制品；若后来 M2 修改目标，要么路由至该 Thread 增加 goal_revision，要么建立新 Thread，记录替代关系。重复分派同键同内容返回既有 Thread；同键不同目标冲突。先查目标权限，再查原消息，避免借引用读取其他租户。

协调模型可以选择新的执行动作，但 Thread 的当前目标、实际能力、验收证据和预算由控制面约束。不能将“用户想修复”解释为任意删除库或自动授权生产部署。将模型代理与[能力授权](../10-security/capability-authorization.md)分层，是让 Coordinator 可扩展而非权限无限放大的前提。

## 3. 等待是一种持久状态，不是正在思考

假设线程已建立 PR。它至少可能处于以下状态：

```text
ready -> executing -> waiting_event -> ready
                   -> waiting_user  -> ready
                   -> verifying     -> succeeded
                   -> repairing     -> ready
                   -> irrecoverable
任一非终态 -> cancel_requested -> canceled / reconciling
```

这是概念图；取消已产生的外部效果需对账，而非假设撤销成功。结束一个 Turn 必须登记 disposition（例如已交付中间证据、已登记等待、无需重复响应），但它不能单独改变 Thread 的验收状态。显式的无消息返回使系统知道这次唤醒得到处理，并且不会把空输出误认为崩溃。若工具返回的确认丢失，是否结束从持久记录判断，而不是再次执行同一外部动作。

等待 CI 时，需要原子提交等待谓词与当前 Thread 代际，随后才结束 Turn：

```text
wait(project, thread, generation, resource_id, predicate,
     subscribed_at, deadline, last_reconcile_at)
wake(project, thread, generation, cause_ref, disposition)
```

等待释放可安全释放的执行资源，未确认结束的远端命令和 Sandbox 仍按各自账本管理。恢复时重建新的 Attempt；只有当前 owner/epoch 可以提交进展。与[任务 DAG 的父等待](./scheduling.md)相比，这里的依赖源可能是外部系统或人，不一定预先知道依赖图。

### 3.1 为什么事件订阅不能只是 MCP 连接

[MCP 2025-11-25 Transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)定义 stdio、Streamable HTTP 及可选 SSE。这样的传输不自动提供项目任务的持久消费、唤醒和跨进程重放。工具可以是登记订阅和解除订阅的接口，但持久义务必须落在 Runtime 之外。

考虑以下交错：PR 创建成功 → CI 很快完成 → webhook 到达 → Thread 才登记等待。若仅向当前已登记的 listener 发送通知，CI 完成事件会被丢弃。另一条失败路径是等待已记录，但唤醒消息发布前进程崩溃。

两套互补机制：

1. **接受与匹配解耦**。入站先鉴权、按来源和事件 ID 持久接受，匹配器扫描已持久事件及仍有效的等待谓词，在事务中创建唯一 Wake，并改变领取资格。无论事件先到还是订阅先到都有匹配机会。
2. **权威状态核对**。回调可能根本没抵达，定时查询外部状态把缺失事实物化为可追溯的核对事件。断线重放和去重只能解决曾经收到的事件；不能凭空恢复从未接收的消息。

[GitHub webhook 最佳实践](https://docs.github.com/en/webhooks/using-webhooks/best-practices-for-using-webhooks)提供了原型的真实接口背景，例如校验 webhook、快速确认及处理漏投。生产应将 repository/installation 身份与 event delivery ID 分域，验证签名、事件类型以及当前主体访问能力；2xx 应在持久接受之后返回，避免收到成功后进程丢弃事件。

事件内容是唤醒线索。恢复的执行者用 [Actions workflow runs API](https://docs.github.com/en/rest/actions/workflow-runs) 或对应检查接口核对确切的仓库、PR、head SHA、工作流/check suite、run_id 与 run_attempt，以及当前分支保护要求。旧 head 的成功不证明新 head 的质量；供应商重复运行时，也不能混用同一 run_id 的不同 attempt。只有当前等待代际与证据都吻合，才能修改当前工作状态。

![早到事件与等待代际](/diagrams/v3-project-wake.svg)

图 9-4：由真实 SQLite 原子提交验证的最小路径：早到提示、无通知重开、失败后新等待、拒绝迟到结果。权威 CI 内容由教学 fixture 模拟。[查看可缩放原图](/diagrams/v3-project-wake.svg)。

### 3.2 不是“最终会成功”，而是有界的推进责任

若 Thread B 等外部服务，Coordinator 不必每分钟用模型问它为何没完成。可持久记录 next_check_at、deadline、retry_count、最近错误、证据水位，在到期时触发 deterministic reconciliation；超过预算或遇到不可恢复错误再路由给模型规划。对不确定外部写入必须按既有[Durable Execution](../03-agent-runtime/durable-execution.md)处理，而不是把 Wake 重试当成业务重试。

设待核对线程 1000 条、每条每 30 秒轮询一次，均匀调度仍需约 33.3 次查询/秒；如果所有线程同一时刻创建，到期会形成 1000 请求突发。使用事件优先、带 jitter 的退避、按 provider/project 限速并合并共享资源查询；在 deadline 之前保证公平扫描。观察 oldest waiting age、收到提示到 ready 的延迟、未处理 Wake 与重新核对次数，而非只数活动 Worker。

## 4. Coordinator 是注意力调度器，不是广播转发器

假设 20 个线程各生成 15 条中间进度和 1 个完结事件，全部推送会产生 320 条消息。若全部任务正确完成且结果可按两个批次送达，只需两条汇总消息；仍需在 Overview 保留 20 个可独立追踪的结果，而不是把底层事件删掉。这个数字只是思想实验，不是对任何产品的测量。减少人类中断不等于减少模型成本。

应分离三个流程：

- **状态更新**：每个 Thread 的工作状态、证据、等待原因即时持久化；Overview 由事件/表投影。
- **是否值得通知**：进展通常静默；真实完成、有必要的用户输入、无法恢复的失败才成为通知候选。Coordinator 先尝试利用已授权工具解阻，不能因节省通知而隐藏实质风险。
- **送达与去重**：从候选生成持久 notification intent，记录具体 thread/revision 与 evidence refs，按交付通道组合；发送回执丢失时记 unknown、核对而非直接记 sent。如外部通道没有幂等键，不能承诺恰好一次送达。

连续发言场景可让普通完成通知等待 quiet window，但要设置从首条未报告结果开始累计的最大延迟。若新任务加入就重置 batch timer，高频工作会饿死旧结果。设最长等待 D=60 秒，quiet=10 秒（本书示例参数）；到达时间 t0，最近用户消息 t_u，当前 t，发送条件：

```text
urgent OR (kind == finished AND (t - t0 >= 60 OR t - t_u >= 10))
```

这里假定 “urgent” 已经被判定为只能由用户解阻或不可恢复；线上要分离普通失败与真正时敏风险。最长等待只限制策略允许发送的时刻；实际送达 SLO 还含扫描周期、队列和渠道延迟。若系统没有定时 wake，到期公式本身不提供活性。

还需单独计量 Coordinator 自身的推理量。若每条进展都唤醒一次模型，前述 320 条事件可能对应 320 次调用，即使只发出两条通知。对普通进度可直接更新确定性投影，按项目合并唤醒；有用户消息、终态或授权变化时提高优先级。合并时记录覆盖的事件范围和 last contiguous cursor，不能简单用最后一条消息覆盖前面的待办。把决策延迟与调用次数一起做 SLO 才能辨别降低成本是否以漏报为代价。

这类策略可以由规则与模型配合：规则保障授权、时间界限、去重和状态终态，模型负责识别任务是否值得合并、什么上下文有用、该如何解释结果。推送不应承载唯一的控制事实；人重新打开任一设备仍可看到全部未解决事项。

## 5. 共享记忆：项目协作的另一类并发控制

如果每个 Thread 把其全部聊天历史广播给其他 Thread，项目的上下文需求随执行者与报告增长。更适合模型的接口是按主题浏览短目录和按需读取文档，显式区分事实、用户确认的决定、候选解释和外部引用；不能把摘要或外部原始文本当成可信指令。本文[Memory 流水线](../07-state-and-memory/memory-pipeline.md)已讨论证据与撤回，这里专门处理共享写入。

假设 A/B 都从发布规则 v1 读取「使用测试环境」，A 增加「需要 smoke test」，B 增加「仅工作日发布」。若两者都是整文覆盖且无条件提交，最后一次写入会静默丢掉另一条约定。数据库需要原子比较并更新：

```sql
UPDATE memory
SET body = :new_body, version = version + 1
WHERE project = :p AND subject = :subject AND version = :expected;
```

受影响行数为 0 表示冲突或文档不存在，调用者不能无条件重试写入。创建采用唯一键和 create-if-absent；读取返回内容与版本；失败后读取最新版本、做三方比较（base、local、remote），只有互不矛盾的内容才能合并并重新提交。若 A 写「可周末发布」，B 写「只能工作日发布」，并发控制能发现覆盖风险，却不能决定哪项为真，需要依据近期权威决定或请求用户澄清。若允许删除再创建，版本不能重置为旧值而造成 ABA（旧版本令牌又意外匹配）；可用跨创建的单调 revision 或 immutable incarnation + revision。本书示例不支持删除。

生产文档可以在独立 Memory Service 中提供类似文件系统的工具接口，而非让任意 Sandbox shell 直接改写权威内容；鉴权、版本检查、审计和配额都在同一边界。项目指令、私有记忆和租户外连接器内容的可信等级不能混用。按主题组织便于按需检索，但过度合并会造成热门文档写冲突，过度切分则增加目录和跨文档一致性成本。跨多个文档有原子约束时还需批量 CAS/事务，单文档 CAS 不足。

若每份文档平均写入到达率为 λ、从读到提交平均花 t 秒，以独立泊松写入近似，窗口内至少另一次写的概率为 1-e^(-λt)。例如 λ=0.2/s，t=5s 时约 63%。这只是建模假设，不是冲突实测；它说明即使本地 CAS 很快，LLM 思考放大的读写窗口也可能让热门主题频繁重试。降低粒度、缩短提交窗口、限制自动 merge 重试，并记录 conflict rate 与语义冲突数。

## 6. 最小可运行实验：真实事务，不模拟成功宣称

[实验源码](https://github.com/helloimcx/agent-infrastructure-book/blob/ce3ce11f3dad4094a3c6039445c27900d1e87203/examples/v3_project_coordinator.py)及[测试](https://github.com/helloimcx/agent-infrastructure-book/blob/ce3ce11f3dad4094a3c6039445c27900d1e87203/examples/test_v3_project_coordinator.py)使用 Python 标准库 SQLite；真实独立数据库连接、故障回滚与唯一约束，不依赖模型、网络或第三方账号。

复验命令（仓库根目录）：

```bash
python3 examples/v3_project_coordinator.py
python3 -m unittest discover -s examples -p test_v3_project_coordinator.py -v
```

2026-12-31 在 Darwin arm64 / Python 3.9.6 / SQLite 3.54.0 的输出：

```json
{"conflict": true, "duplicate": 0, "memory": [3, "base+A+B"], "recovered": 1, "stale_result": false, "stale_wake": 0, "state": [2, "verified"], "wakes": 2}
```

其中 recovered=1 表示没有传送唤醒信号仍可扫描物化；duplicate=0 表示同代际不重复生成；A 的 CI fixture failure 导致 repair，B 的新 target 成功后 verified；旧 A 的成功被拒绝；记忆冲突后脚本模拟合并，最终 v3 保留两处修改。

| 机制 | 故障注入 | 13 项测试中的验证 |
|---|---|---|
| 早到/漏通知 | 事件先持久化、再 park，关闭连接 | 重开扫描一次，后续为 0 |
| 幂等接收 | 相同 ID 重投；同 ID 不同目标 | 重投返回既有，冲突拒绝，项目分域 |
| park 原子性 | commit 前抛异常 | 不产生等待；可重新登记 |
| scan 原子性 | wake 与 ready 更新后抛异常 | 两者共同回滚 |
| 双扫描器 | 两 SQLite 连接同时 scan | 返回 0/1，唯一 wake |
| 权威核对 | 提示、pending、错误 head、旧结果 | 仅目标匹配的终态 fixture 可更新 |
| 新代际与重跑 | A 失败后换 B；同 run 的旧 attempt | 旧事件不会唤醒当前等待 |
| 取消 | ready 后取消，迟到成功 | 不变为 verified |
| 结果原子性 | resolution 提交前抛异常 | ready 保留，无 resolution |
| 根意图与代际 | 改 root message 或旧 generation | 拒绝非法重新等待 |
| OCC | 两连接先后读取 v1 后写入 | B 的旧版本被拒，读取 v2 合并到 v3 |
| 注意力策略 | 中间进度、短 quiet、最长等待、阻塞 | 符合示例策略，不无限延期 |

[SQLite 事务文档](https://www.sqlite.org/lang_transaction.html)说明单库同时仅一写者。实验用 BEGIN IMMEDIATE 保护 scan 中匹配、INSERT wake 和更新 ready；唯一键 `(project, thread, generation)` 维护持久唤醒身份。生产分片数据库需明确它们的所有权与跨分片 outbox；单库串行化不能推出跨服务的原子性。由该事务和唯一键可得安全性质：对任意固定的 project/thread/generation，最终已提交 Wake 数量至多为 1；若事务中途失败，下一次成功扫描仍能找到 waiting。活性则有额外前提：目标提示已被接受或最终可核对，数据库最终可用，扫描器获得公平的执行机会；无限宕机或真正缺少外部查询能力时不能承诺唤醒。核心提交谓词是：

```sql
UPDATE threads SET state=?
WHERE project=? AND thread=? AND generation=?
  AND state='ready' AND target=?;
```

在同事务保存 resolution，避免状态先变而证据丢失。实验的 target 仅含 repo/head/run/attempt，Evidence 是受信的合成查询结果；没有真实 webhook 签名、CI API、轮询服务、lease/epoch、实际 PR 合并、记忆语义冲突解决器、推送发送器或跨租户 ACL。park 是单一参考流（失败后切换 target），没有完整目标修订、订阅删除与旧日志回收。状态 verified 只意味着这一项固定检查 fixture 已核对，**不是 PR 已合并，也不是整个任务已终态**。生产应在验收与外部合并间使用版本约束、实际授权以及最终合并 receipt，防止 TOCTOU；多个必需检查要按完整策略汇合。单次模型执行者重启如何恢复请继续使用已有 [Runtime Pool](../03-agent-runtime/pool.md) 和[按需激活](../06-cloud-agent/activation.md)机制。

## 7. 何时采用这一模式，何时不采用

| 模式 | 合适问题 | 主要代价 |
|---|---|---|
| 单 Session | 一个紧耦合的小任务、反馈频繁 | 长等待占用上下文，独立任务难并行 |
| 固定 DAG | 依赖与验收可确定的批处理/发布流水线 | 很难预先描述持续变化的探索任务 |
| 平行 Thread + Coordinator | 用户不断追加独立工作、异步反馈和共享决策 | 目标路由、唤醒幂等、共享写冲突、注意力与成本控制 |
| 人工任务看板 | 需要组织责任、审计与业务验收 | 过细的 Agent 动作不适合都变成手动卡片 |

Project Coordinator 不是 DAG 的替代。确定性的发布流程应继续由 workflow 管理，Thread 可根据失败证据智能修复；协调者管理目标与人的交互，Runtime 管理资源与恢复，Memory Service 管理版本，审批控制面管理权限。不要让 Coordinator 每次汇报都重新阅读完所有 Thread 的长 transcript，也不要让每个 Worker 隐式继承所有项目权限。

评估时用同一任务集合比较单 Agent 与 Coordinator 基线。至少测任务验收率、用户决策正确路由率、每项成功交付中的非必要通知次数、首次可验收结果用时、漏唤醒率、重复副作用率、每成功任务的模型/计算费用，以及记忆冲突和陈旧事实率。通知减少但验收率下降不算改进；并行更多但人类审核更慢也不算完成时间变短。以可审计 receipt 作为分母，不能以模型输出“完成”计成功。

## 8. 练习

1. 在早到事件实验之外，构造 webhook 完全丢失、远端已经完成的情况。实现一个 fake provider authoritative poll，写入稳定且有独立命名空间的 reconcile hint。验证定时核对可恢复，不会把 poll 失败当作成功。
2. 为实验新增 goal_revision 与 lease_epoch。构造 owner A 失败后由 B 接管、A 的查询迟到的时序；说明为什么等待 generation 本身不足以保护同代际不同领取者。
3. 给通知引入持久 outbox，模拟已送达但 receipt 未写入的故障。比较有幂等键的渠道与不可查询渠道，分别给出恢复契约。
4. 扩展共享记忆支持逻辑删除后重建，尝试用旧 incarnation/version 更新新文档。写测试保证 ABA 被拒，并讨论如何保留读取来源与删除边界。

本章把用户入口和后台执行解耦，并把协作状态作为持久数据。读完后回到 [第 IV 篇目录](../index.md)：只有在等待与恢复可验证之后，才值得将更多计算资源交给后台 Agent；下一篇的 Memory & Security 给出共享证据及权限约束。


接着在 [9.7 OpenAI EIM-1 案例](./eim1.md)中，用本节的 ProjectStore 验证同伴提议在恢复后能否继续执行。
