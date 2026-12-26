# 6.8 业界案例：Pi Roam —— 从持久化 Harness 到可演化的 Agent 应用平台

> 研究日期：2026-12-23。Pi Roam 于 2026-12-21 发布 Public Alpha。本章以 [v1.11.0 固定 commit](https://github.com/earendil-works/pi/commit/968e93846beaa5c881d32ed95dd8b7be072e323f) 的限定源码（L3）和官方文档（L2）为证据；参考方案与实验设计为 L1，未运行上游或部署测试（无 L4）。图中架构为本书重绘，官方产品图采用原站链接并注明来源。

## 1. 从一个交互场景理解 Roam

想象一位工程师在桌面端让 Agent 构建一个 PR 看板，随后在手机上继续审查。他把同一项目分享给同事，同事可以加入会话但不一定有权限修改模型、机器配置或安装插件。看板不是一次性的 Markdown 表格，而是可持续使用、可修改、与 Agent 共享状态的应用。要实现这种体验，仅给一个进程内的 Agent Loop 添加 WebSocket 不够：系统需要持久执行、应用数据、跨端对象访问、按资源授权以及应用扩展生命周期。

![Pi Roam 官方发布文章展示的 3D 打印插件：会话和参数编辑器同屏](https://earendil.com/static/posts/pi-roam/pi-roam-demo.webp)

*图 6.8-1：官方实际产品截图，来自 [Pi Goes Roaming（2026-12-21）](https://earendil.com/posts/pi-roam/)。左侧是会话导航，中间为对话，右侧的 3D 模型及尺寸、厚度等参数可交互。用户在对话中要求调整模型尺寸，应用视图呈现结果。截图证明的是一种交互形态，不证明任意应用的并发一致性。*

传统 Coding Agent 的交付物通常存在文件或终端中；Roam 将应用本身纳入 Agent 能修改的对象。默认 Coding App 只是平台上的一种应用。Pi CLI 不因此被替代；它仍适合终端工作流。Pi Roam 则回答从工具到平台的另一个问题：**哪些机制应保持稳定，以允许 Agent 不断修改上层软件而不破坏底层数据、执行与权限？**

| 组件 | 职责 | 不应混淆为 |
|---|---|---|
| Pi AI | 模型提供方适配 | 多租户模型网关 |
| Pi Durable | 持久运行、对话、工具任务 | 机器快照或分布式调度集群 |
| Chord | 跨 Host 对象、引用、事务与插件 | Linux 内核或 Sandbox |
| Pi Roam | 自托管应用宿主、协作与工作机器接入 | 通用公有云控制面 |
| Radius | 可选远程访问服务 | 必需的推理和存储依赖 |

官方定位 Agentic OS，是应用平台意义上的操作系统，而不是替代 macOS/Linux 的内核。Radius 的远程连接可由自建访问通道替代；宿主上的数据自主权也不意味着模型上下文不出网。

## 2. 源码揭示的进程拓扑：一个 Pi，一组按会话启动的 Worker

![Pi Roam 的 Server、按会话分配的 Worker、独立状态存储和远程工作环境](/diagrams/pi-roam-topology.svg)

*图 6.8-2：v1.11.0 的逻辑与默认进程关系。箭头代表主要调用关系，非逐包网络时序。工作机器不是 Worker 的同义词。*

公开源码提供了比发布宣传更明确的回答：

- [server.ts L611–638](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/src/server.ts#L611-L638) 建立 Session 路由，在 admission 后通过 runner 解析 Session 地址，按 session 标识跟踪当前 Worker。该路由并不是一个抽象的任意任务 FIFO。
- [worker.ts L183–223](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/src/worker.ts#L183-L223) 为特定 Session 打开自己的 `store.sqlite`，创建以 Session 为地址的 Chord Host，再通过 IPC 连接 Server；文件头指出启动取得进程锁，避免旧 Worker 仍在关闭数据库时打开竞争写入。
- [runtime.ts L474–504](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/plugins/harness/runtime.ts#L474-L504) 在 Session Worker 的 Store 上建立 StoreStorage 再打开 Pi Durable 的 Harness；注入可变的 Model Registry 和工具环境解析器。并非把终端 CLI 作为每次请求都启动的新进程。
- [plugins.md](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/docs/plugins.md) 说明 Server facet 每个 Pi 一份、Worker facet 每个 Session 一份、Web facet 每个页面 Tab 一份。

Server 保存资源目录和应用级数据，Session Worker 负责该 Session 的 Harness。Session 内的多个 Conversation（主 Agent、子 Agent）共享这一级宿主，但各有独立 transcript 和执行选择。Server 上的 Agent Thing 保存期望模型、工作位置与观察到的执行摘要；仅查看 Session 列表不需要为每条会话启动 Worker（见 [sessions.md](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/docs/sessions.md)）。这是一个重要的读路径优化：目录状态不依赖所有计算实例常驻。

对 Cloud Agent 的关键影响是激活单位的选择。Session-affine Worker 可以避免跨会话抢占复杂性，代价是活跃 Session 数量增长时进程与内存开销也要测量；它不同于一组任意 Worker 领取短任务的池化设计。Roam 的 Server 默认空闲窗口为 5 分钟（[server.ts L294–295](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/src/server.ts#L294-L295)）；是否真正退出取决于活跃任务、持有的引用和等待状态。特别是 [runtime.ts L284–287](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/plugins/harness/runtime.ts#L284-L287) 将 runnable 或存在唤醒期限的状态都计入 WorkerBusy：持久化等待在通用 Harness 可让出调用，不代表当前 Roam 能让所有定时等待的 Worker 彻底释放。不能把它直接称为 Serverless 或多节点 Runtime Pool。

从一个最小公式理解容量：若 Server 基线 RSS 为 S，有 A 个当前活跃或被持有的 Worker，每个 Worker 真实内存为 Wᵢ，则总内存还需考虑 S + ΣWᵢ + 文件缓存和其它进程；不能凭注册用户数推算，也不能把每个 Conversation 等同于一个进程。启动延迟应拆成 fork、插件/状态加载、Harness ready、模型首 token 四段分别度量。

## 3. Pi Durable 的真正恢复单元：Commit 与 Task Phase

普通消息历史只保留模型看到过什么，未必保留哪些任务已启动、正在等待或已完成。Pi Durable 将 transcript、带类型的 JSON Document、可恢复 Task 和提交记录纳入持久存储边界。

| 对象 | 状态内容 |
|---|---|
| Conversation / Entry | 不可变的会话记录、输入、工具调用结果等 |
| Document | 当前模型配置、活动生成状态、inbox、usage 等可变投影 |
| Task | 所属 Conversation 或父 Task、当前 phase、checkpoint、终态 |
| Commit | 原子更新 Entry、Document 和 Task |
| Submission | 已接受的输入，可按标识重新获取与等待 |

![Pi Durable 的任务提交、工具阶段与崩溃恢复](/diagrams/pi-roam-durable.svg)

*图 6.8-3：依据 [Pi Durable 官方文档](https://docs.earendil.com/pi/latest/durable) 绘制。外部效果不在本地事务内。*

例如，用户提出「检查 PR 并比较测试结果」。系统先持久接纳 Submission；生成任务调用模型，在一次提交中记入相应记录并推进工具任务；工具可并发查询多个来源，父生成任务等待结果后再发起下一次推理。浏览器离线不应该决定任务是否存在，已提交状态可以由后来的观察者读取。

官方 API 提供 `requestId` 对重复提交去重，`harness.submission(id)` 可重新获取句柄。Roam 自身进一步将请求 ID 与发送人关联（[agent-conversation.ts L123–165](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/plugins/sessions/agent-conversation.ts#L123-L165)），避免两个协作者碰巧选了相同客户端请求 ID 时互相吞消息。它还区分运行中 steer 与 queued follow-up；发送者撤回自己的 queued input 时会重新核对身份（同文件 L167–180）。网络重试、消息作者、任务推进分属不同问题。

可用下面的伪代码理解阶段边界（不是上游可直接执行 API）：

```ts
phase prepare:
  commit({ operationId, phase: "dispatch" })

phase dispatch:
  result = await externalSystem.lookup(operationId)
  if (result.isMissing) result = await externalSystem.execute(operationId)
  if (result.isUnknown) return parkForReconciliation()
  commit({ phase: "done", result })
```

Pi Durable 文档中，phase 中断后可以从 phase 起点重新执行，而非从任意 JavaScript await 的机器指令处续跑。中断的模型请求按失败尝试处理、进入重试策略；反复中断达到配置的 restartLimit 会结束任务而非无限重启。持久睡眠记录截止时间与下一阶段 checkpoint，唤醒可由时间、信号或子任务终态触发。

| 故障位置 | 可恢复的事实 | 尚未解决的事实 |
|---|---|---|
| 接纳前连接断开 | 可重复提交稳定请求 ID | 客户端需保留 ID |
| 接纳后未返回 | 从持久 Submission 查询 | 客户端是否显示过中间态 |
| 模型调用中进程退出 | 按失败尝试和重试策略续跑 | 供应商已产生费用、输出可能变化 |
| 外部工具成功后结果未提交 | Task 仍为待处理或重试 | 外部写入是否已经发生 |
| Session Worker 退出 | 重开持久 Store、恢复 Harness | 工作机器的未保存文件及进程不自动恢复 |

例如工具创建 PR 成功而 Worker 在提交结果前崩溃，Task checkpoint 无法证明 GitHub 上不存在 PR；恢复应查询操作账本、远端标识或人工核对。**Durable Execution 保证的是受其存储协议覆盖的执行状态，不是任意外部操作的 exactly-once。** 可结合 [持久任务与故障恢复](../03-agent-runtime/durable-execution.md) 和 [远端执行账本](../12-hands-on/remote-operations.md) 实现完整语义。

## 4. Chord：对象引用如何跨越 Server、Worker 与 Browser

若把 Roam 理解为只有 Agent Loop，就无法解释多人共享同一个插件应用、状态变化的实时投影和运行期更换插件。Chord 在这里承担应用框架角色。

![Chord 的 Contract、Facet、Host 与状态订阅](/diagrams/pi-roam-chord.svg)

*图 6.8-4：基于 Chord 的公开对象模型绘制。示例对象为教学用 PR Board，并非官方内置插件。*

[Chord 文档](https://docs.earendil.com/chord/latest) 的关键抽象是有类型的 Contract，声明对象的名字、参数、宿主、状态、方法及版本。Facet 在一个 Host 声明可提供的对象和 Registry 贡献；客户端获取 Reference，而不是把对象实现复制到浏览器。Reference 初始化后可调用方法并观察状态，且持有引用影响对象生命周期。跨 Host 的连接可以是 WebSocket、IPC 等；每次调用具有 Principal，业务层再根据该身份决定可见资源和具体方法权限。

以 PR 看板为例，Card 对象可按 boardId 定位。浏览器 A 与 B 分别持有自己的视图；Agent 通过工具请求更新某条卡片，Server 先验证调用者、在事务中推进状态，再使观察者得到新投影。这里的重点是「权威状态在拥有它的 Host，客户端是有授权的观察者与方法调用者」，而不是让聊天 transcript 充当整个应用数据库。

Chord 的 Document 支持事务化 JSON 状态，Derive 计算派生值，Job 表达可超越发起调用生命周期的工作；这使插件可以复用应用层数据机制。它不是自动适配任意数据库的万能事务层，也不要将所有状态更新都解释为 CRDT；共享文本、普通事务状态与跨实例同步有各自实现和限制。官方的 [Chord API 文档](https://docs.earendil.com/chord/latest) 中跨 Store sync 单独标为实验功能。

一个可演化应用还要有明确 schema 版本。[data.md](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/docs/data.md) 规定已发布的表、文档、Thing Value 结构变化必须提供版本迁移，较新存储版本不能由旧代码直接打开。热加载可以改变代码，却不能承诺无条件数据回滚；升级测试应从旧库迁移，再检查新版本读写和权限，而非只截图新版页面。

## 5. 插件不是 Tool 集合：同一个功能横跨三个 Host

![Pi Roam 官方应用构想：编码、设计、邮件与移动端游戏](https://pi.dev/roam/craft-light.webp)

*图 6.8-5：来自 [Pi Roam 产品官网](https://pi.dev/roam) 的官方产品示意，不是四款经过本书实测的内置应用。*

参照固定版本的 [writing-plugins.md](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/docs/writing-plugins.md)，一个最小插件的文件组织可包含以下层次。以下是以 PR Board 为例的教学目录，非真实源码复制：

```text
pr-board/
  plugin.json       # 元数据与依赖
  plugin.ts         # 创建命名空间
  contract.ts       # Board/Card 的类型、方法与授权单元
  server.ts         # 服务端状态、事务、方法实现
  worker.ts         # Agent 工具与环境相关逻辑（可选）
  web.tsx           # 浏览器中的视图
  test/             # server、worker、page 测试
```

设计顺序应是先声明业务数据与不变量，再让 Agent 调用方法，最后创建人类 UI。例如 Board 卡片的状态只能从 open 进入 review 或 closed；权限检查必须在服务端，而不能只依靠前端隐藏按钮。Web 与 Agent 工具使用同一套业务服务，就不会因 Agent 绕过页面而丢失约束。

Roam 的插件可由代码生成、修改、测试，再通过控制工具或 Plugins 界面 Apply。源码中的 [app.ts](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/src/app.ts) 对三类 Facet 提供不同宿主包，固定 React/Web 依赖以避免页面出现互不兼容的上下文实例。[plugins.md](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/docs/plugins.md) 还区分必需插件与可禁用插件；因此“几乎一切是插件”并不等于任意核心插件都能无条件卸载，或任意第三方代码都可以无审查执行。Server facet 属可信代码，安装恶意插件相当于将代码执行权限授予它。

推荐的自研平台升级流程为：生成候选代码 → 依赖来源与权限审查 → 类型检查和服务端/页面测试 → 数据迁移预检 → Apply → 观察运行任务和旧客户端兼容性。若需要回滚，应在迁移前取得受控备份并验证恢复路径；不能仅把 Git commit 切回去。

## 6. 人、Agent、Workspace 与机器权限

![官方角色分享界面展示 Person 和 Agent 共同参与 Calendar](https://pi.dev/roam/roles-light.webp)

*图 6.8-6：官方角色配置示意，来自 [Pi Roam 官网](https://pi.dev/roam)。Pi（Agent）和不同人可以获得不同角色。*

Pi Roam 的业务资源以 Global → Workspace/Project → Session 组织。Thing 是某个插件定义的业务资源实例，可表示文档、配置、模型提供方及机器。角色在 Place 上继承，私有空间有自己的继承规则；资源类型使用更细的 tick 表达可执行能力。

[app.ts L1–23](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/src/app.ts#L1-L23) 定义 person、worker、server 三类 Principal；身份本身不包含角色权限。 [session.ts](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/plugins/sessions/session.ts) 在 Session 创建时一并建立固定的 Agent Thing，并检查启动位置与模型条件。[sessions.md](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/docs/sessions.md) 给出的会话 Agent 权限中，Viewer 可读 transcript，Participant 具备发送和停止等权限，Editor 可配置模型或位置；会话自身 Agent 是其 Session 的 Editor。具体能力以资源定义、调用者类型和实时准入为准，而非所有 Editor 在整台机器上拥有相同能力。

权限边界须分开讨论：

| 边界 | Roam 已公开设计 | 仍需额外约束 |
|---|---|---|
| 浏览器 → Server | 身份、资源与方法授权 | TLS、网络访问策略、会话管理 |
| Server → Session Worker | 按 Session 路由、准入、执行身份 | OS 信任边界、资源配额 |
| Worker → 工作机器 | Location 与获授权的环境工具 | 文件、进程、网络的 OS 隔离 |
| Worker → 模型提供方 | 模型配置与适配 | 实际上下文脱敏、密钥隔离与计费控制 |

**2026-12-21 发布公告明确说明 Alpha 尚无内置 Sandbox；在获准使用的机器上，Agent Shell 具有该执行身份的系统权限。** 业务角色不会约束任意 bash 所能读取的文件。因此不宜把 Roam 直接开放给互不信任的企业租户。独立低权限测试账户、隔离 VM、禁用不可信插件、最小命令与出网权限是部署评估项；即使在 Docker 内，也必须验证挂载、Capability 和网络，不以容器名称证明安全性。

## 7. Runtime 与工作机器：远程执行是否等价于 Sandbox？

[固定版本 runtime.ts L495–498](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/plugins/harness/runtime.ts#L495-L498) 的 Harness.open 接收 env 回调，由 Conversation ID 查找 Location 再解析工具环境。[contract.ts](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam/plugins/harness/contract.ts) 中 Location 由 machine ID 与 folder 组成。官方文档列出本机、SSH 主机和 Radius machine。由此可确认 Roam 具有 Agent 逻辑与文件/命令目标解耦的接口；**Shell 所在机器可以与运行 Session Worker 的机器不同**。它并不自行等价于 E2B 的隔离环境资源、租约、快照和销毁 API。

| 维度 | Pi Roam Alpha | 本书共享 Runtime + Sandbox 参考模式 |
|---|---|---|
| 运行位置 | 默认按 Session 激活 Worker | 独立可信 Worker，可按 Run 调度 |
| History | Session Store + Durable | Event Store 与独立运行账本 |
| 工作环境 | Location 指向可用机器与目录 | Sandbox Provider 根据租约分配环境 |
| 执行状态 | Durable Task 恢复 | Task 与 Remote Operation Ledger 对账 |
| 多人 | 内建 Place/Thing 权限 | 业务层需额外实现 |
| 隔离 | 无内置 Sandbox | 需要另行验证内核、网络和租户边界 |

远程工作机器换了，旧机器上正在运行的测试进程、未持久化文件、网络连接都不一定可以迁移。尤其是模型密钥是否只存在 Worker、是否进入远端环境、是否可以通过插件读取，需要逐工具链路验证；本次未审计整个凭证与 SSH 后端实现，不能据此宣称密钥隔离。

## 8. 从官方产品到自研 AgentDock：如何取舍

如果要让自建 Agent 平台具有 Roam 的可塑性，不建议一开始就复刻操作系统式的完整插件框架。按以下三阶段推进更可控：

1. **可靠性底座**：Session 目录与 Worker 状态分离，稳定 Submission ID、每步事务、独立工具操作账本。测试客户端掉线后仍能读到任务、Worker 被重启后可核对外部操作。
2. **能力与 UI**：为自定义资源定义类型、方法和权限，让 Agent 工具与 Web UI 共用服务端业务操作；先做一个 Issue Board，而非允许任意代码直接热加载到可信 Server。
3. **运行期扩展**：插件版本、依赖审查、兼容性、迁移和故障域设计成熟后再引入可编程 UI 与动态插件部署；对多租户提供独立 Sandbox 与资源配额，而不是复用业务 RBAC 作为安全隔离。

值得借鉴的是“状态与权限由平台持有，变化留给应用”，而不一定照搬每 Session 一个 Node 进程。若目标是数万间歇活跃 Session，可比较 Session-affine Worker、共享 Runtime Pool 和 Actor/按需激活模式：先确定任务最长执行时间、状态恢复成本、并发上限和允许的故障范围，再选调度模型。

## 9. 可复现实验计划（尚未执行）

建议在无真实业务凭证的隔离测试机上取得固定版本，确认实际安装依赖后使用官方 [下载页](https://pi.dev/download) 与 [Roam 文档](https://docs.earendil.com/pi/latest/roam)。不要直接在生产主机执行未知安装脚本。测试时记录版本、OS、Node 版本、日志、各进程 PID/RSS、任务 ID 和远端效果证据。

| 实验 | 操作和观察量 | 验收条件（目标，不是已测结果） |
|---|---|---|
| E1 Worker 生命周期 | 创建 A/B 两个 Session，A 创建子 Agent；观察进程、SQLite 路径；关闭所有观察者等待空闲阈值 | 明确实际激活粒度、空闲退出与保持原因，无跨会话记录混淆 |
| E2 持久恢复 | 使用可重试的假 LLM/工具，在纯读取或计算阶段中断 Worker，再重新进入 Session | 同一 Submission 可查询；重试或终态明确，不把部分响应当已完成 |
| E3 外部效果 | 假工具写入独立账本后故意断开回包，检查重试 | 使用稳定操作标识核对，识别重复/未知结果 |
| E4 协作权限 | 两个角色分别访问同一项目，尝试越权读写、重复请求与撤回其它人的 queued input | 授权在服务端生效，身份与去重范围正确 |
| E5 插件演化 | 先加载一个测试看板，添加 schema 字段并 Apply，同时另一端观察 | 无丢失已提交数据；迁移失败有明确错误，不盲目降级 |
| E6 机器边界 | 使用独立测试 VM/账户作为 SSH 工作机器，放置无敏感信息的标记文件 | 明确 Shell 执行身份、文件和网络边界；检验凭证是否被传入 |
| E7 资源容量 | 逐渐增加活跃/闲置 Session 数，记录 RSS、激活/首 token 时间与退出时间 | 得到容量曲线和限制，不用营销材料代替测量 |

## 10. 参考资料与证据边界

- [Pi Goes Roaming](https://earendil.com/posts/pi-roam/)（2026-12-21）：发布、截图、自托管与 Sandbox 限制（L2）。
- [发布公告](https://earendil.com/posts/announcing-roam-and-seed/)（2026-12-21）：Radius 与产品定位（L2）。
- [Pi Roam 官方文档](https://docs.earendil.com/pi/latest/roam)（查阅 2026-12-23）：资源、角色、机器与插件（L2）。
- [Pi Durable 官方文档](https://docs.earendil.com/pi/latest/durable)：持久化、phase、重试与存储契约（L2，实验 API）。
- [Chord 官方文档](https://docs.earendil.com/chord/latest)：对象、Facet、Host、Watch、Document 与插件生命周期（L2）。
- [v1.11.0 固定源码](https://github.com/earendil-works/pi/blob/968e93846beaa5c881d32ed95dd8b7be072e323f/apps/roam)：Server、Worker、Harness Runtime、Session submit 与插件/数据文档的限定核实（L3）。
- [官方产品页](https://pi.dev/roam)：本章官方插图使用原始公开图片 URL，保留来源；不在本仓库重新分发图片文件，外链未来可能变化。

未验证：上游完整测试、精确 Worker 调度性能、插件隔离强度、模型密钥传递、SSH 细节、Radius 网络协议细节、跨物理主机灾备与生产多租户部署。不要将 L3 静态核实视为 L4 实验结论。

延伸阅读：[Pi 核心 Harness 源码研究](../../projects/pi.md) · [Runtime Pool](../03-agent-runtime/pool.md) · [Session 恢复](../03-agent-runtime/session.md) · [凭证隔离](../10-security/credentials.md) · [Durable Agent Harness 参考实验](../12-hands-on/durable-harness.md)。
