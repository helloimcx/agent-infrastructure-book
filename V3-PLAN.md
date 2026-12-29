# Agent 基础设施 V3：从知识库重构为计算机系统教材

批准日期：2026-12-29（北京时间）。基线：`3a8cb5a3122838edf04aa14056c16f4e01f70da6`。
用户要求：记录计划，分阶段自主推进，全部完成后统一汇报。中途不按章通知或重复要求批准。
工作分支：`book/v3-system-textbook`。保留 v2 原有 URL、公开研究材料和历史提交，不覆盖主分支的未合并工作。

## 目标与非目标

把本书改造成一部读者可连续阅读、理解并实现的 Agent 系统教材，以问题、原理、反例、运行机制、源码与实验为主线。参照 DDIA 的机制与取舍、OSTEP 的问题驱动、MIT xv6 的教学系统实践；学习组织方式，不复制原书内容。

- 主线：同一个教学 Agent（MiniAgent，暂名）从单进程循环演进至可持续运行、可隔离、多租户、可恢复的系统。复用 `examples/`、`reference/` 已有可靠代码、SQLite / PostgreSQL、HTTP、Docker 契约与集成实验，避免生成另一套脱节的大框架。
- 保持用户已有 Pi、Codex、E2B、OpenSandbox、Cloudflare、Claude Managed Agents 等固定版本研究，但它们属于旁证、案例或附录。停止扩充项目数量与动画数量，优先正文。
- 不把字数、章节数、截图、CI 绿灯、mock 或模拟测量冒充深度、独立审读、真实模型效果或生产验证。新章节应以可理解、可检验的论证为目标。
- 不上传私有代码、真实账号与数据、环境凭据；CodeLoop 经验仅匿名化为教学反例。
- 不删除旧实验或 URL，不凭空宣称生产能力；V3 目录用六篇逻辑阅读路径串联原有文件，保留旧编号映射。

## 六篇主书及写作切片

| 篇 | 核心问题 / 参考系统里程碑 | 主要覆盖现有路径 | 状态 |
|---|---|---|---|
| I Harness | 任务、消息、工具调用、非确定性、控制循环、预算 | 01-fundamentals/*、02-agent-harness/loop、tools、context | 核心正文及本地实验完成；S7 总审待完成 |
| II Runtime | 持久 Run/Session/Attempt、事件日志、SSE、领取消费、fencing、结果不确定 | 03-agent-runtime/*、07-state-and-memory/event-store | Runtime 六章已深化；Event Store 联合 S5 深化，S7 总审待完成 |
| III Sandbox | 从 Linux 原语到隔离边界、生命周期、远程执行、Workspace 版本、快照与产物 | 04-agent-sandbox/*、05-execution-environment/* | 核心正文完成；S7 总审与真实集成 CI 待完成 |
| IV Cloud Agent | 多租户 Worker/资源准入、节点调度、按需唤醒、跨设备、编排与异步任务 | 06-cloud-agent/reference、always-on、activation、09-orchestration/scheduling | 核心正文完成；S5a 已补验两页浏览器，S7 总审与真实集成 CI 待完成 |
| V Memory & Security | 可重新查证的知识、记忆生命周期、协议、能力授权、凭据、租户隔离 | 07-state-and-memory/memory-pipeline、agent-memory、08-capabilities-and-protocols/gateways、10-security/* | 核心正文完成；S6a 已补验凭据页 Chrome，S7 总审与真实集成 CI 待完成 |
| VI Production | 指标与成本、公平容量、评估、灾备、外部对账、生产演练 | 11-production-engineering/*、12-hands-on/* | S6a/b/c 核心正文、综合实战导读与本机复演完成；S7 总审与 CI 待完成 |

旧章节中行业案例、专题实验、术语表和雷达保留现有路径；在六篇中作为适时的旁证或延伸阅读，不计核心机制章节完成度。第十二篇的 reference 集成路径迁到对应主书的动手入口，现有独立实验仍可直接访问。

## 章节验收协议

每个核心章必须有以下内容，形式按问题调整，不能机械填充小标题：

1. 用具体问题、最小反例或失败轨迹引入，写出前置知识和读者获得的能力。
2. 从失败推导抽象和至少一项不变量/可检验契约；明确谁拥有状态、信任谁、什么保证不成立。
3. 用具体数据、代码、事务、协议、算法或执行日志走完至少一条真实路径，并将本章与同一 Run/Workspace 串联。
4. 用必要的图展示状态转换、消息时序、资源/信任边界或性能测量。不是装饰或名词连线；图必须有图注、编号、输入和输出，避免移动端难读。
5. 正常路径与至少一个有意义的失败或边界条件；实验用可运行命令，列明环境和实际证据。注明未执行的真实厂商、规模或生产验证，不伪造结果。
6. 解释替代方案与成本、机制何时不适用；提供可验证的练习、期望性质及参考实现入口。
7. 固定源码版本和路径；区分 L1 设计推演、L2 官方文档、L3 源码、L4 可复现实验，保留引用日期。

技术验收：链接/SVG、Python 示例全套、VitePress 打包与渲染检查，以及实际运行教学入口和故障实验。相关变更必须有回归测试。GitHub PR CI 验证 reference 集成。无法运行的环境公开注明。阅读验收：逐章按上面 7 条作实质审读，交叉验证章节的代码、图与论证，修正不一致与重复。代码验证并不代替审读。最终检查移动端、目录顺序、旧链接和样章。

## 执行顺序与持久检查点

- [x] S0 抽查当前正文、目录、reference 和已有门禁，确立目标。
- [x] S1 保存计划、建立 V3 章节映射和编辑规范；完成两个样章贯穿最小循环与外部效果恢复、通过本地质量门禁。独立审读与最终 PR CI 仍需在 S7 完成。
- [x] S2 深入 Harness 与 Runtime，完成 01 基础导读、02 核心三章与 03 六章主线；Event Store 与多存储投影在 S5 处理，最终集成与独立审读待 S7。
- [x] S3 深入 Sandbox 和执行环境；隔离、生命周期、快照、选型、Workspace、远端执行及 Artifact 核心正文已完成，真实集成 CI 与 S7 总审待完成。
- [x] S4 深入分布式 Cloud Agent；节点调度、公平、唤醒、跨设备与异步协作核心正文完成，浏览器补验/真实集成 CI/总审待完成。
- [x] S5 深入 Memory、协议与安全；记忆投影与来源撤回、流协议、能力授权、凭据代理核心正文完成，真实 PG 身份集群及凭据页 Chrome 补验、S7 总审待完成。
- [x] S6 深入生产工程与 reference 导读；六站可复验路线、身份/版本接缝、真实故障注入、容量与成本推导完成。
- [ ] S7 全书结构重组、术语/图表/交叉引用/重复论述审校；构建及相应 CI 全绿、真实实验验收、全书 PR。保持主书可读，不把仍未验证的生产能力写成已成立事实。
- [ ] S8 完成发布流程后统一汇报，或若发布需明确额外批准，交付完整且通过门禁的待合并 PR，并准确报告边界；不提前宣称完成。

每次批次更新本文件的状态和实际证据。不把“完成样章”“提交 PR”误报为 V3 全书完成；若环境限制，保留已完成工作并等待可恢复，不清除失败记录。

## 已交付章节与验证记录

### S1 · 2026-12-29（北京时间）

- 计划与编辑标准已推送（commit `31cad84`）。两节完整样章已推送（`56e6f2d`）：`02-agent-harness/loop.md` 与 `03-agent-runtime/durable-execution.md`，保留原 URL；补充两个 SVG、实验入口。
- 同一 R1 教学任务：真实本地 Python unittest 先失败再通过；运行预算不足时不执行补丁。复用既有 Harness，模型为脚本。独立进程在本地 intent 提交后、provider 效果提交后、result 提交后退出；两个 SQLite 持久文件区分本地 pending 与真实效果。重试时持久幂等条件产生两次请求、一次效果；非幂等模式保持 pending；禁止事后更改 provider 契约。
- 验证：Python 3.12.15 示例全套 73 项通过（新增 6 项），链接/registry/SVG 105 页通过，VitePress 1.6.4 build + rendered checks 通过；Chrome 真实加载 390 及 1280 CSS 像素宽度，两样章无整页水平溢出且 SVG 已加载，人工检查截图和两幅图。没有真 LLM、GitHub 外部写、分布式 provider/deadline/生产规模验证。
- 下一批 S2 从 tools.md、context.md 与基础 01 目录的重复论述和 Runtime 的 agent-server/session/event-stream/pool 入手；以此样章深度为标准逐章节推进，不再扩写已完成的两个样章。独立技术审读、GitHub PR CI 在完整稿件阶段统一开展。

### S2a · 2026-12-29（北京时间）

- 深入 `02-agent-harness/tools.md` 与 `context.md`：从 R1 旧版本覆盖、重复 JSON 键与工具批次截断的反例推出参数绑定、CAS、调用身份、资源冲突及有限历史投影的正确性约束。压缩是有损派生视图，不能改写操作账本；新增两幅状态/数据流 SVG，删除篇章目录中的重复浅论述。
- 已实跑 Python 3.12.15 全部 79 项 examples 测试（其中新增投影测试 6 项）、现有 registry 4 项单测及 binding 参数摘要实验（同语义等摘要、不同版本变摘要、重复键拒绝）。预算 8 的实际 输出保留 goal/note/latest，整组省略 a1/t1/t2；不完整与必需组超预算均拒绝。未实跑 PostgreSQL 竞争、真实供应商 tokenization/LLM 或权限边界；相关 PostgreSQL 断言引用固定版本，不冒充当地实测。
- `npm run check` 验证 105 页，`PAGES_BASE=/agent-infrastructure-book/ npm run docs:build` 及构建检查通过；Chrome 390/1280 CSS 像素加载两章、图已解码、无整页水平溢出。最终独立审读、真实集成 CI 仍待 S7。
- 下一批先整理 01-fundamentals 的基础问题、术语和演进路径，逐节重写 Runtime 的 agent-server/session/event-stream/pool，并与已完成的 durable-execution 对齐；S2 尚未完成。

### S2b · 2026-12-29（北京时间）

- 深入 `03-agent-runtime/agent-server.md`，由首次请求持久提交而响应未读取的反例推导 request_key 的作用域、接受映射不变量、事务提交点、SQLite/PG 并发区别、数据库扫描与外部 broker/outbox 的取舍。新增接受时序 SVG；校准 01 基础四章的 R1 导读、替换契约、依赖关系、取消竞争与身份/容量例子；将重复 outbox 推导归到 Runtime。保留视频和原 URL。
- 新增 `examples/v3_acceptance_demo.py`，实际 loopback HTTP 发送 POST 后关闭连接不读响应，独立观察 SQLite 已接受；同一 key 重试 HTTP 200、变更 goal HTTP 409、requests 仅 1 行、初始 seq=1、纯计算完成 words=3、游标 2 追赶事件 3/4。新回归 2 项（含初始事件写入故障时三表回滚），已有 lifecycle 8 项及 server 7 项通过，全套 81 项 examples 通过。实验没有真实模型、broker、PostgreSQL 或跨租户实际请求，也不宣称这个纯计算 Worker 已实现 R1 的完整远端修复。
- 105 页链接/SVG/registry、VitePress Pages base 构建与 rendered checks 通过；Chrome 390/1280 CSS 像素真实加载 agent-server、lifecycle、overview 三页，内文图全部已加载、无整页横向溢出。原视频未改，本次未验收播放。
- S2 仍未完成：下一批 session.md 与 event-stream.md 优先，结合已有事件日志、历史树与 cursor 的具体可复现实验；随后审读和补齐 pool/separation、统一 Runtime 目录与图号。

### S2c · 2026-12-29（北京时间）

- 深入 `03-agent-runtime/session.md` 与 `event-stream.md`，由旧模型结果在用户回退后晚到的 ABA 反例推导不可变 parent 历史、head/revision CAS、Workspace 版本绑定与 Run/Session 权威状态分离；从先查历史后订阅的 46 号事件缺口推导连续 cursor、原子投影、保留期 snapshot、慢客户端背压。新增两张矢量机制图，与现有 Pi 固定版本源码及 Agent Server HTTP 路径相对照。
- 新增 `v3_session_history.py` 复用 SQLite RuntimeStore 事务：实际两个独立连接竞争只一方成功；回退 a1 后旧 revision 被拒，旧分支 [u1,a1,u2] 与新分支 [u1,a1,u3] 均可追溯。新增 `v3_replay_client.py`：收到 46 时 cursor 保持 40，权威追赶 41–46 后才推进，重复 46 不再应用。两个新增回归组各 4 项通过，全套 89 项 examples 通过；重跑实际 HTTP/SSE 提交和游标 2→3/4 及既有 server 7 项通过。Workspace 为合成引用，消费者非完整持久 UI；没有实际 LLM、远程 Workspace 恢复、跨实例消息总线或真实生产慢客户端压测。
- 105 页链接/registry/SVG、Pages base 构建及渲染门禁通过；Chrome 390/1280 CSS 像素实际加载两章、图片解码、无整页横向溢出。
- 下一批 S2d：补齐 pool、separation 现有深度正文与 R1 机制的衔接，真实 Worker/expiry/远程调用边界实验，统一第三篇阅读顺序和目录重复内容、图号与术语；完成 S2 后进入 Sandbox/Workspace。独立技术审读仍保留 S7。


### S2d · 2026-12-29（北京时间）

- 深入 `pool.md` 的权威 lease 判定谓词、实际旧 Worker 进程退出与进程尚活两种接管证据；深化 `separation.md` 的 Provider identity、稳定 operation/执行 ID、实际 Runtime进程退出后的查询式接管和迟到取消；新增真实实验时序 SVG。两章保留已有源码、容量公式及信任边界图，新增练习。
- 新增 `v3_remote_takeover_demo.py`，实际旧进程在 Provider fixture 已持久化执行且本地尚无 execution_id 时 kill；另起子进程获得 epoch=2，查询原执行，若误调用 start 则显式退出失败。Provider 两次均 1 行、同一 execution ID、原 Task running/dispatching/epoch1/null → succeeded/completed/epoch2/sandbox-ok；新回归 1 项、既有真实进程 3 项和 remote 9 项通过，全套 90 项 examples 通过。两个 SQLite 文件与进程是真实的；逻辑时钟和只读 Provider 执行为 fixture，不证明真实云 Sandbox 网络或外部副作用保障。
- 两篇正文导航按 Loop→Tool→Context，及 Server→Session→Event Stream→Pool→Durable Execution→Separation 重排侧栏，保留旧 URL/编号链接；Runtime 图号按阅读顺序统一 3-1 至 3-11，重复论述收纳至核心章节。105 页链接/SVG/registry、Pages base 构建和渲染检查通过；Chrome 390/1280 CSS 像素真实加载 pool、separation、durable-execution 三页及其图，无整页水平溢出。
- S2 核心正文切片完成（尚非 V3 全书完成或生产平台已经组装）。下一批 S3a 深入 04-agent-sandbox/isolation.md 与 lifecycle.md：从实际进程/文件、Linux 隔离和资源身份出发，确认本机可执行环境与真实实验边界；其后快照、Workspace 版本、remote-execution 与产物。Event Store 的跨存储投影在 S5 联合其他状态/记忆章节完成。S7 统一审读、完整集成门禁和 PR。

### S3a · 2026-12-29（北京时间）

- 深入 `04-agent-sandbox/isolation.md` 与 `lifecycle.md`：由 cwd、清空环境和资源约束不能互换的反例推导 namespace、身份、seccomp、cgroup、普通容器/gVisor/MicroVM 的调用边界，直接对照固定 DockerBackend 配置及真实测试；由 create/delete 回执未知推导稳定资源身份、单次分配、tombstone、reconcile、容量与 Warm Pool 限流。核对 Linux 5.15 内核文档、Linux man-pages、gVisor 和 Firecracker 官方资料，保留已有固定 E2B/Kubernetes 上游源码案例。新增两张矢量机制图与练习，基础重复内容收纳到正文。
- 新增 `v3_isolation_probe.py` 本机实际 POSIX 子进程实验：只读取合成临时目录和 /dev/null；清空 env 后合成变量不可见但同一 UID 的邻居 fixture 仍可读；子进程自身 RLIMIT_NOFILE=32 实际返回 EMFILE（本次先成功打开 22 个描述符，次数不作为跨平台保证）。新增 2 项回归，全套 92 项 examples 通过。本机为 Darwin 27.0.0 arm64、Python 3.12.15，无 Docker CLI；未执行 Linux 容器、gVisor、KVM 或真实云隔离。本机不得用来推断 Linux 5.15 兼容性，最终 PR CI 观察实际 Docker 集成。
- 实跑现有 `reference/test_sandbox_pool.py` 全部 15 项：真实进程退出 71/72、相同 Journal 创建/销毁对账、竞争一槽、身份替换拒绝、过期操作回执拒绝、固定测试由失败至 4/4 通过并导入报告。LocalProjectDriver 的目录/Journal 和进程是真实的，非安全 Sandbox 或集群。
- 105 页链接/registry/SVG、Pages base 构建及 rendered checks 通过；Chrome 390/1280 CSS 像素真实加载两章，三张内文图全部解码、无整页溢出。
- S3 尚未完成：下一批 snapshots.md（文件状态与 VM 状态、实际 manifest/CAS/快照验证、跨节点恢复与外部副作用边界）及 workspace-versions.md（同版本结果、CAS 和原子导入）。再推进 workspace.md、remote-execution.md、comparison/导航/产物。

### S3b · 2026-12-29（北京时间）

- 深入 `04-agent-sandbox/snapshots.md` 与 `05-execution-environment/workspace-versions.md`：从 VM/磁盘/文件不同快照边界、manifest 可见但依赖缺失、两个 Agent 基于同一旧版本与报告晚到的反例，推导恢复资格、对象发布、CoW/增量的带宽下界、RPO/RTO、全 snapshot CAS、报告与真实输入版本绑定和原子导入。复用已固定 E2B/CubeSandbox/LayerFS 源码；查阅 Firecracker 官方快照与版本兼容资料。新增 2 幅矢量机制图，收纳 Sandbox 目录重复论述。
- 新增 `reference/v3_snapshot_publication.py` + 1 项回归，使用两个本机独立 ManifestCAS 临时目录实际先复制 manifest/一份 blob，缺另一份时拒绝；补齐后内容与物化字节一致；目标合成 blob 损坏后拒绝且源版本不受影响。两个内容对象被修复版本复用，manifest ref 不同。测试加入既有 lifecycle-local workflow，未触发或宣称远端 CI 通过。没有实际跨节点对象存储、VM capture、KVM、LayerFS 集群或断电实验。
- 实跑 `reference/smoke_sandbox_pool.py`：1/4→4/4 passed，报告版本 2，旧租约 fenced；project runner 7 项、SandboxPool 15 项、快照新回归 1 项及 examples 全套 92 项通过。现有报告旧 head 拒绝、原子导入失败回滚、重复导入不推进 head，皆由实际 SQLite/文件和固定测试子进程验证；没有真实任意代码隔离。
- 105 页链接/SVG/registry、Pages base 构建及 rendered checks 通过；Chrome 390/1280 CSS 像素加载两章，四张内文图全部解码，无整页水平溢出。
- 下一批 S3c：workspace.md 与 remote-execution.md，进一步串联文件接口、真实受控 HTTP/日志游标、执行取消和实际结果；其后比较/导航和产物，完成 S3。预留 S6/S7 实际 S3/远端 CI 与全书审读。

### S3c · 2026-12-29（北京时间）

- 深入 `05-execution-environment/workspace.md` 与 `remote-execution.md`：从名字合法但实际链接越界、文件版本与操作账本的提交点、分层目录的删除标记与 copy-up 成本推导文件接口；从 HTTP 回执丢失、重启身份、取消 tombstone 与终态提前到达推导执行身份、独立日志字节流与 PTY 输入不宜重放。新增两幅机制图，延续 5-1…5-5 图号，调整执行环境导航及旧条目。复用固定 WorkspaceStore、ProjectRunner、ExecutionJournal、真实 Provider 接口；查阅 Linux 路径解析、OverlayFS、PTY 官方资料。
- Mac mini 本轮离线，在 Cloud Linux 6.18.64 x86_64 / Python 3.12.16 的独立 clone 实际新增 `v3_workspace_path.py` 和 `v3_log_cursor.py`；各 2 项新回归先缺实现失败、实现后通过。前者使用合成临时目录，前缀通过但普通 open 读到 neighbor-fixture，逐级 fd 拒绝中间与末端链接，合法文件读 workspace-fixture，超限拒绝；不是一般文件系统隔离。后者合成字节帧 2→缺口保持2→收到终态仍不完整→4→8，成功恢复 A修复，冲突重叠、越界帧及不一致终止偏移拒绝；不是实际远程日志服务器。
- 实跑既有 HTTP Provider 9 项（实际 HTTP 断连、独立进程 kill/restart、同 ID 找回、身份替换/旧 epoch 拒绝、TLS 测试证书），固定执行器 6 项（退出 1→0、版本绑定、取消 tombstone 与未知恢复），registry 4 项，examples 全套 92 项均通过。重跑真实 SandboxPool smoke 1/4→4/4、版本 2 报告及旧 lease fenced；实践接缝 `test_head_conflict_and_import_transaction_rollback` 1 项通过：旧输入报告不能推进后来 head，导入记录故障使事务整体回滚。工作目录、SQLite 与子进程是真实的，未执行真实云供应商、任意 shell/PTY、实际 Linux OverlayFS 挂载、PostgreSQL 或 Docker。
- 105 页链接/registry/SVG，Pages base 构建、rendered checks、diff whitespace 检查通过。Cloud Chromium wrapper 的底层二进制缺失，Playwright 官方下载源 403；本轮没有完成 390/1280 真浏览器检查。S3d 在 Mac mini 恢复后补验 workspace、workspace-versions、remote-execution 三页及新图，S7 再统一审读。两组新回归接入 lifecycle-local CI（尚未执行 PR CI）。
- S3 未完成：下一批 S3d 比较与选型、产物/环境迁移、目录与浏览器补验；不能将已有有界文本 runner 误写成通用 Sandbox。然后进入 S4。

### S6/S7 补充验收：读者亲手走完系统演进，而非把多个 fixture 冒充同一个实例

在最终阅读导览增加一张从干净 clone 开始的实际可执行路线表：每步列命令、前置输入、可观察结果、下一步真正携带的身份/版本/产物，以及需要重新 seed 的独立 fixture。S1 math 循环、外部发布 SQLite 账本、Runtime words=3 和远端 Provider fixture 现阶段只是共享教学问题与契约，不能把不同 SQLite 文件或合成任务说成已经端到端接通。至少保留并验收一个真实跨层接缝：SandboxPool 的 publish_head → submit_head → 实际执行 → import_execution_report，当前 Workspace report 与输入 ref/执行身份绑定；先将 head 推进，旧 report 必须被拒，且失败导入事务不改变权威 head。复用既有 `smoke_sandbox_pool.py` 与 `test_head_conflict_and_import_transaction_rollback`（S3c已实跑），在 S6/S7 以读者命令从新 clone 复演，并逐步对照各章机制，不另建一个框架。

### S3d · 2026-12-29（北京时间）

- 深入 `04-agent-sandbox/comparison.md`：将隔离、控制面、数据面、状态分为四个不可互换的契约，从真实 fixed upstream placement/adoption/后端路由/远端快照协调源码判断选型边界，再用明确假设推导 cold/warm p95、峰值库存、未决回收占位和端到端故障验收矩阵。新增 `05-execution-environment/artifacts.md`：从可变目录、已上传但未记账、坏对象、过期票据与 GC 竞争推导交付权威、不可变内容地址、条件创建、回读、短期授权与持久 retirement。引用固定 ArtifactObjects/Broker/LifecycleBroker/Collector 源码，明确与 S3 本地 Workspace 报告接缝，非独立 fixture 已整合。新增两幅机制图，收纳重复目录内容。V3 Sandbox 阅读顺序 4.1 隔离、4.2 生命周期（含原 4.3 预热）、4.3 快照（原 4.4）、4.4 选型，保留旧 URL；执行环境新增 5.4 Artifact，Browser 与迁移作为 5.5/5.6 延伸。本轮没有重新部署四个供应商，不提供虚构的兼容、性能或安全排名。
- 新增既有 `test_artifact_contract.py` 中的回执丢失回归：合成对象客户端首次条件 Put 存在后抛 TimeoutError，第二次同 key 条件 Put 返回 412 并回读 17 字节，2 次请求、1 个对象；既有损坏对象不覆盖、跨作用域票据与过期测试均通过（4 项），沿现有 CI 测试入口执行。该对象端为字典/BytesIO 替身，未运行真实 PostgreSQL/MinIO、生产对象存储、云 Provider 或 Docker。
- Mac mini 恢复，Darwin arm64/Python 3.12.15 实际重跑 examples 92 项、SandboxPool 15 项、HTTP Provider 9 项、新路径与 byte cursor 各 2 项，全部通过；smoke 两文件 1/4→4/4、报告 version 2、旧 lease fenced，旧 head 报告及原子导入回滚单项通过。106 页链接/SVG/registry、Pages base 构建、rendered checks 与 diff 检查通过。补验 S3c 欠缺的 Chrome 浏览器：390/1280 CSS 像素真实加载 selection、workspace、workspace-versions、remote-execution、artifacts 五页、全部 7 张内文图解码且整页无横向溢出。
- S3 核心正文完成，继续 S4a：优先 `06-cloud-agent/reference.md` 与 `09-orchestration/scheduling.md` 的分布式控制面、节点放置 / 资源准入、容量和租户公平。复用 `cluster_control.py` / `cluster_nodes.py` / tenant 和 command cluster reference 与已验证 lease/CAS，区分实际多节点实验和本地逻辑状态机。随后深入 always-on 与 activation、跨设备恢复与异步协作。S7 仍须独立技术总审、完整端到端读者路线、最终 PR CI。

### S4a · 2026-12-29（北京时间）

- 深入 `06-cloud-agent/reference.md` 与 `09-orchestration/scheduling.md`：从 A 已受理操作却失联、B 仍有空槽的反例推导控制面与数据面独立权威、Run/资源绑定、全局容量锁、健康 probe epoch/TTL、固定 Provider identity 与原执行查询；从唯一 Worker 被父任务同步等待占满的死锁推导持久委派、等待释放、终态扫描与 graph revision CAS。新增两张机制图。读取固定 cluster_control/cluster_nodes/tenant_directory/tenant_command_store 源码，比较静态 Cell 与共享池，推导多资源准入、队列稳定性、主导份额启发式、资源保留防饿死、预算不可重复预留；查阅 DRF NSDI 2011 原论文。公平规则与公式是明确假设推导，并非生产实现/压测。目录收纳已深入的重复部分。
- 新增 `examples/v3_dag_wait.py` 及 4 项回归，先测试因未实现失败后通过。Darwin arm64/Python 3.12.15 的真实 SQLite：parent 占第一槽 → child 受理及 parent 等待同事务 → child 同槽完成 → 关闭连接、无通知，另开连接扫描 parent waiting_child，唤醒1行/重复0行，parent重新领取；子 result_ref=fixture-report-v2（合成，不是真实报告）。插入后提交前故障整个事务回滚、子失败不唤醒 ready、两个独立连接并发 claim 仅一个成功。不是完整 DAG/lease/取消或远端执行器；直接由现有 examples CI 发现。
- 实际运行 `test_cluster_nodes.py` 四项全部通过：真实两个 loopback HTTP 与两个持久 registry，A 停 listener 后原 O1 查不到，B 无原 S1、可建新资源；A 原目录/端口重启查回同 execution ID、固定测试 passed；更换 registry identity 隔离且 stale health 判 healthy 仍拒绝。容量排序、重复 registry/配置拒绝通过；tenant_contract 三项通过。全套 96 个 examples 通过。跨物理机、多租户共享公平、PostgreSQL 并发准入、真实 LLM、Docker、实际生产容量与延迟没有在本轮运行。
- 106 页链接/SVG/registry、Pages base 构建及 rendered checks、diff 检查通过；实际 Chrome 390/1280 CSS 像素加载 cloud reference 和 scheduling 两章，四张图解码、整页无水平溢出。
- S4 尚未完成：下一批 S4b 深入 `06-cloud-agent/always-on.md` 和 `activation.md`，从时区/漏触发/重复 occurrence 或事件唤醒、sleep→resume、不同设备恢复及实际状态所有权入手；优先复用本书已有持久 Runtime/事件/云端 Agent 案例固定源码，最小可运行的唤醒/重放故障实验。随后消重并完成 Cloud Agent 篇导航及跨设备/异步审批的阅读验收。S7 仍统一真实集成 CI 与独立审读。

### S4b · 2026-12-29（北京时间）

- 深入 `06-cloud-agent/always-on.md` 与 `activation.md`：从关机后的计划义务、civil time gap/fold、停机漏跑与重试身份推导 schedule revision/UTC occurrence、水位/积压及峰值计算；从空闲检查后通知丢失推导 durable inbox、原子 Run materialization、重复扫描、激活 lease/epoch、跨设备 cursor 与审批/取消竞争。复用 RuntimeStore/AgentStore、固定 Cloudflare Fiber 与 Substrate resume 代码证据；核对 PEP 495/Python 3.12 zoneinfo，保留两个新机制图和既有激活图。Cloud Agent 顺序 6.1 集群、6.2 Always-on、6.3 activation（原 6.4），9.3 多 Agent 调度，目录消重，保留 URL 和案例。
- 新增 `examples/v3_activation.py` 与 4 项回归，在 Darwin/Python3.12.15 先测试缺实现失败再通过；Mac mini 中途掉线，在 Cloud Linux x86_64/Python3.12.16 独立 clone 复写同样文件并重跑通过。真实时间库纽约 2026-03-08 02:30 无候选，11-01 01:30 对应 UTC 05:30、06:30；换时区表示同 instant ID 不变，不同 revision/fold 改变 ID。真实 SQLite：idle claim=None、接受事件后断开连接且无唤醒，重开 pending=1，重复 accept false、materialize 1 / duplicate 0、初始事件 queued→claimed→succeeded。写入 Run/event 后 marker 未提交故障整体回滚；两个连接竞争物化仅一个成功。事件/权威时钟为 fixture，未实现真正 recurrence、webhook/cron daemon、完整 Agent identity lease 或真实 LLM。
- Cloud 实跑 7 项 HTTP Server、8 项生命周期；SSE 游标2只返回3/4，9拒绝；HTTP 错误审批409，批准/取消后不运行；新 Worker 接管 epoch2/words=3，迟到结果被 fence；取消等待拒绝迟到批准。全套 100 个 examples 通过，106 页链接/SVG/registry、Pages base 构建及 rendered checks、diff 检查通过。Cloud Chromium wrapper 仍缺真实二进制，本轮无法真浏览器 QA；S5a 恢复 Mac 后先补验两章 390/1280 与图。本轮启动时 Mac 已写同样两个新 examples 文件，未提交；若 Mac 工作树阻碍 ff-only，先核对这些文件与远端 blob 是否完全一致，若不同或有其他改动先保留并核对，不覆盖他人工作。
- S4 核心正文完成（不是全书完成或生产验证通过）；S5a 先深入 `07-state-and-memory/event-store.md` 与 `memory-pipeline.md`，从权威事件与有损可重建投影、重复/迟到更新、版本/来源/删除一致性出发，真实本地事务/检索实验。之后 agent-memory、能力协议、权限、凭据隔离与安全。S7 仍保留独立审读及完整 CI。

### S5a · 2026-12-29（北京时间）

- 深入 `07-state-and-memory/event-store.md` 和 `memory-pipeline.md`：从 Run 已成功但列表与背景记忆仍旧的反例推导领域事件权威、纯 event sourcing 与状态表+事件的区别、稠密游标与投影 fold 原子性、版本化重建及组合 checkpoint 的恢复资格；从 Python 工具链更新和删除被迟到索引复活推导 scope/source/revision、原子 outbox、单调完整 revision、读路径权威验证、候选 CAS、在线不可见和物理清理的不同期限。容量、追平速度、回读放大等是假设推导，不冒充实测。新增两张机制 SVG，目录消重；沿固定 RuntimeStore 及已实跑 Workspace/快照接缝解释边界。
- 新增 `examples/v3_projections.py` 与 7 项回归：测试先因缺实现失败再通过；真实本机 Python 3.12.15 / Darwin arm64 独立 SQLite 文件。RuntimeStore 3 个权威事件，投影更新后 commit 前异常仍为 (1,queued)，新连接只重放 2、3，变成 (3,succeeded)，重复不应用，gap 2 不越过 1。另一独立记忆 fixture：权威 record+outbox 注入故障整体回滚，独立连接读取持久 changes，v2→v1→重复v2 保持 v2；同版本冲突拒绝、不同租户同名 scope 隔离、更正后 stale index 返回空直至新版索引、tombstone 与迟到 v1 拒绝。实际命令输出旧版本 ['Python 3.12'] → 删除提交但 index stale: [] → late v1 applied: False / index version 2 → []。检索子串替身，非真实向量/ACL/模型提取/broker；outbox 历史仍含旧 payload，不宣称物理删除。真实 Runtime 既有 6 项回归和全套 107 个 examples 通过。
- Mac mini 恢复后先核对 S4b 工作树：两个 activation Python 文件与 Cloud 推送 blob 完全一致；本机掉线前的 always-on 和图稿备份保留，未覆盖他人工作，fast-forward 到 8900a9b。106 页链接/SVG/registry、Pages base 构建、rendered checks、diff 检查通过；补验 Chrome 390/1280 CSS 像素实际加载 always-on、activation 两页，以及本轮 event-store、memory-pipeline 两页，五幅内文图全部解码、整页无水平溢出。未执行真实向量检索、LLM、分布式事件总线、跨存储生产规模/权限及删除治理。
- S5 尚未完成：下一批 S5b 深入 `agent-memory.md` 的在线候选与后台 Dreaming（真实可复验的证据核验、冲突/撤回 fence、上下文选择评测，沿现有代码）；随后进入 08 能力与协议、10 安全信任边界、凭据代理/隔离。S7 仍保留独立审读、完整读者复演、PR 集成 CI。

### S5b · 2026-12-29（北京时间）

- 深入 `07-state-and-memory/agent-memory.md`：从后台拿旧来源却基于最新 memory revision 重新发布的反例推导候选账本、输入水位、源代与 memory CAS 双重栅栏、撤回后禁止自动重基、证据类别和跨来源冲突、Wiki 发布和完整 provenance 预算。新增机制图；复核 Anthropic 2026-11-06 研究报告及 11-02 Dreaming Cookbook，明确官方研究/工作流与本地实现的证据界限。用实际查询策略对照及假设成本公式 N(hLr−Lv)>Cd 推导何时值得维护，不把记忆量或模型宣传作质量指标。
- 新增 `examples/v3_dreaming.py` 与 8 项回归，先缺模块失败再实现通过。复用 S5a MemoryAuthority 原有事务写入，抽取仅可事务内执行的内部方法；SQLite 真实测试：source g1→g2、memory v1 未动也拒绝旧证据；旧笔记在线隐去、新证据可纠正；模型推断/跨租户 source/不等值拒绝；withdraw tombstone 后 expected 重基也不能复活；提交故障回滚；两个独立连接竞争仅 1 accepted、1 conflict、1 outbox；完整 JSON 字符预算不足时不返回半份笔记。四个刻意构造的查询真实脚本输出 raw_only 4/4、4次事实回查；stale_notes 1/4、0次；verified_notes 4/4、3次事实回查+4次核验。非模型质量基准或 I/O 节省证据；可信观察者、单一权威来源、已授权 scope 是 fixture 假设，未实现多来源冲突仲裁、ACL、tokenizer、真实 Dreaming provider、永久物理删除。
- Mac Darwin arm64/Python 3.12.15：8 项新回归、7 项 S5a 投影回归、全套 115 个 examples 通过；106 页链接/SVG/registry、Pages base 构建及 rendered checks、diff 检查通过；实际 Chrome 390/1280 CSS 像素加载 agent-memory 与 memory-pipeline 两页，两张内文图均解码且整页无水平溢出。
- S5 的 State & Memory 正文核心完成；下一批 S5c 深入 `08-capabilities-and-protocols/gateways.md`，从消息/事件边界、能力绑定、参数增量、provider schema/protocol 协商、截断/出错及权限撤回的实际 adapter/HTTP 测试出发；之后安全篇的凭据代理、授权和租户/信任边界。S7 独立总审、整合读者路线与实际 PR CI 仍待完成。

### S5c · 2026-12-29（北京时间）

- 深入 `08-capabilities-and-protocols/gateways.md`，从模型流分片交错、首项 JSON 完整时断连的反例，推导三类身份、版本化 capability manifest、发现与授权分离、Chat/Responses 的 item/call/index 映射和响应终止边界、用量独立结算、背压及容量。核对 MCP 官方 2025-11-25 transport 与 2026-07-28 正式 versioning、authorization（现行规范实际指向 2026-07-28，修正早期仅引用候选稿的时效边界），及 OpenAI 官方 function-calling/chat API 文档。新增机制图，保留现有网关图，消重篇章目录；复用固定 ChatAdapter、LLMCommandModel、BrokerModel。
- 新增 `examples/v3_model_stream.py` 及 9 项回归，先缺实现失败后通过。Mac Darwin arm64/Python 3.12.15 实际 loopback HTTP SSE，handler 每7字节 write+flush，响应分片中含多字节 UTF-8。两个调用 index0/c0、index1/c1 交错拼出「你 好」「a b」，finish、usage、[DONE] 后实际纯计算2次，第二次 HTTP 请求携带两个正确 tool_call_id，合成最终回复 done。移除[DONE]而保留完整 JSON/finish/usage 后服务器关闭连接，拒绝且执行0次，已确认 fixture usage(r1,3+2=5)仍回调；第二项参数整数不合 schema，即使完整流也执行0次。重复键、ID变化/重复、错误终止、半帧/上限、未知工具和不支持内容拒绝。仅受限单choice/单data行/固定 analyze/8调用/1MiB 模式；不是完整SSE、Responses互转、MCP SDK、真实LLM、实际计费或持久外部操作/授权。
- 实跑既有 adapter 6 项、metered 8 项、reference model proxy contract 2 项（实际 HTTP grant/complete claim 与 capability，没有发送合成 private-history 或上游 key；服务端 fixture，非实际 broker）；全套 124 个 examples 通过。106 页链接/SVG/registry、Pages base 构建及 rendered checks、diff 检查通过；实际 Chrome 390/1280 CSS 像素加载 gateways 及两张图，解码且整页无横向溢出。没有执行真实厂商 SDK、实际 PostgreSQL broker 撤销、生产吞吐/令牌账单。
- S5 尚未完成：下一批 S5d 深入 `10-security/capability-authorization.md` 和安全篇信任边界（权限从发现到执行、真实 principal、申请/撤回与独立执行者 generation、外部操作已接受后取消不等于撤回），复用 tenant/managed/identity reference，按真实环境新增最小可复验防御性用例；随后 S5e 凭据代理/隔离（`credentials.md`）。S6 生产工程与 S7 全书总审、读者复演、完整 CI 未开始。

### S5d · 2026-12-29（北京时间）

- 深入 `10-security/capability-authorization.md` 及安全导读：从批准后权限撤回/旧 Worker 仍持原批准的反例推导可信 principal 与真实资源、委派交集、audience/TTL 与撤回区别、policy_generation 和 lease_epoch 两个 fence、审批摘要及原子消费/受理点、跨系统中不能承诺的撤回与对账；补充多租户读写、缓存、审计及四处信任边界。核对 RFC 8707/9068/7009 官方版本，复用固定 tenant_contract、sandbox_http_service、test_managed_control 源码与既有授权/执行/存储接缝，新增受理时序 SVG，非真实 OAuth 或安全认证。
- 新增 `examples/v3_authorization.py` 与 7 项回归，TDD 先缺模块失败后通过。Mac Darwin arm64/Python 3.12.15 复用 RuntimeStore 的 SQLite 事务、Run 与 lease，真实 scope/policy/approval/admission 同库：跨租户同名 repo/改参/错误ID拒绝、合法字段换序接受；撤回再重新授权不复活旧批准；先 admission 再撤回+取消仍保留(O1,admitted,1)；真实独立连接在逻辑时钟110接管，旧epoch1拒绝新epoch2受理；过期/取消拒绝；提交前注入故障共同回滚、另开连接可重试；两个连接竞争仅1 admitted/1 denied/1 ledger。已认证 principal、lease 及受控 clock 为 fixture，批准/策略/审计 API 可信入口假设，admitted 是本地意图而非真实外部效果，没有实际 GitHub 写或 bearer/JWT/跨服务撤回。
- 实跑 tenant contract 3 项（真实 scope/静态 grants）、remote Sandbox HTTP 9 项（401/403/400、旧 epoch 和 provider 替换拒绝、实际 TLS fixture/回执恢复及固定执行）、lifecycle 8 项（重复批准、取消/迟到批准 fence）；全套 131 个 examples 通过，106 页链接/SVG/registry、Pages base 构建及 rendered checks、diff 检查通过。实际 Chrome 390/1280 CSS 像素加载授权正文、两张图解码、整页无横向溢出。未执行真实 PostgreSQL managed control / identity、OAuth provider、跨主机集群及生产安全隔离。
- S5 尚未完成：下一批 S5e 深入 `10-security/credentials.md` 的可信 Runtime/不可信执行环境、真正的请求预留与一次性消费、凭据泄露与代理边界、撤回后的未知结果/额度。复用 model_secret_broker/model_proxy_client/identity reference 及真实 loopback broker/HTTP 或本地事务可验收实验；验证后完成 S5，继续 S6 生产工程。S7 独立审读、读者路线、完整 CI 和 PR 尚待。


### S5e · 2026-12-29（北京时间）

- 深入 `10-security/credentials.md` 与安全导读：从长期 Key 注入包含不可信程序的执行环境、代理合法能力仍可滥用、消费前后故障不可区分推导可信 Runtime 与整个 CLI 代理两种信任拓扑，及第三种权威 Checkpoint/Reservation-bound Broker；短期 bearer/受众/发送者约束、固定 profile/输入、一次性消费、额度预留与未知账单。核对 RFC 6750/9700，复用固定 SecretBroker/BrokerModel、identity PG 测试与 MeteredStore 源码；明确 PG reservation 读取与取消提交竞争的验证边界，SQLite 事务不能直接代替 PG 证明。新增机制 SVG，目录消重；没有声称通用 CLI 可以自动采用绑定权威 checkpoint 的协议。
- 新增 `examples/v3_model_capability.py` / 10 项回归，测试先缺模块失败后实现通过。Cloud Linux 6.18.64 x86_64 / Python 3.12.16 实际 SQLite 文件与 loopback HTTP 合成 provider，客户端只持请求与一次性句柄、服务重读权威 goal，固定 test-model/合成 Key；错 worker/request、policy 轮换、输入改写、expiry、取消、旧 epoch 拒绝，并发两个独立连接仅一个 returned/一个 denied/上游1请求。事务提交前异常回滚 issued/pending，重试有效；消费后发出前异常及 provider 回执后记账前异常，实际上游0/1次，本地重开均 consumed/pending，禁止重放，确定同步调用退出后显式标 unknown，接管后新预留仍拒绝。正常用量 3+2=5。真实 provider 是本机 HTTP fixture，故障是异常注入不是进程 kill；已认证 Lease 参数、可信数据库、固定 first-model goal 与逻辑时钟为 fixture，不是远端认证协议/账单系统/实际厂商调用。只用合成凭据；SQLite 文件原始 Key、票据字节检查不是全系统安全证明。
- 实跑 141 个 examples（包括既有 metered 8 项及新增10项），reference proxy contract 2 项（`PYTHONPATH=../examples python3 -m unittest -v test_model_proxy_contract`），106 页链接/SVG/registry、Pages base 构建及 rendered checks 通过。Mac mini 离线，Cloud Chromium wrapper 底层二进制仍缺失，本轮未做真实浏览器 390/1280 QA；Mac 恢复后补验 credentials/security index 两页。未执行真实 PG identity/Docker cell、OAuth、真实外部 Key 隔离或生产测试。
- S5 核心正文完成，下一批 S6a 深入 `11-production-engineering/observability.md` 与指标/失败域，优先按权威事件、model request/usage/attempt/operation 等实际账本区分 SLI（业务完成、外部 receipt、延迟、容量与费用），用真实重复/乱序或部分失败验证。随后 reliability-cost 与 12 hands-on 的统一读者命令与真实跨层接缝；S7 总审、CI、PR 尚待。


### S6a · 2026-12-29（北京时间）

- 深入 `11-production-engineering/observability.md` 与索引：由真实 Run 1次受理、2次 claim、1次 terminal 与合成遥测3次 claim/0 terminal 的差异，推导多种业务身份、权威事件与遥测各自用途；只读一致快照、固定 gauge 枚举、归档后的 counter、跨 cell freshness；成熟 cohort 的截止 SLI/错误预算、延迟边界与 histogram 聚合/基数、告警到权限受限的对账证据。新增机制图，核对 OpenTelemetry 1.64.0 Tracing API、Prometheus 官方 histogram/instrumentation，固定 ops_observer/ops_metrics/observability_db 源码；明确最近 parked event age 不是首次停放时刻，未知枚举与指标不可达不能冒充0。本地 seq 无 timestamp，不伪造90秒 SLI、生产流量或延迟。
- 新增 `examples/v3_observation.py` + 6项回归，先缺实现失败后通过。Mac Darwin arm64/Python3.12.15 复用 MeteredStore/RemoteStore 两个独立 SQLite fixture：真实旧 lease 到期接管、合成结果成功事务及已知5 token；重复 claim 与丢 terminal 的合成遥测列表得到3/0，权威1/2/1。真实 WAL 读事务内另一连接先结算再完成，旧读者仍为running/pending/0，新快照succeeded/known/5。失败 Run 保留5已报告 token；unknown 不代表已知零；未知枚举/错 mode 拒绝。另一个真实 RemoteStore 仅预留意图，接管停放/unknown/succeeded=1/1/0，Provider fixture 无执行行。合成 usage、逻辑时钟、模拟遥测传输；只读 metadata 不是完整端点认证或真实 Collector。
- 实跑 147 个 examples、reference observability contract 2项（固定 labels 补零及 dashboard 对应查询；非实际 Prometheus/Grafana）、106 页链接/SVG/registry、Pages base 构建及 rendered checks，diff 检查通过。Mac 已恢复且工作树以 FETCH_HEAD ff-only 到 S5e 远端，保留既有未跟踪 package-lock。实跑 Chrome 390/1280，observability/production index 及 S5e credentials/security index 四页标题加载、三张内文图解码，无整页溢出，已补验 S5e；没有真实 PG/Docker、OTLP、告警投递、LLM、费用或生产规模。
- S6 尚未完成。下一批 S6b 深入 `11-production-engineering/reliability-cost.md` 与评测/容量/预算/恢复边界；用确定 workload 或实际 reference 的资源与恢复接缝及可复验证据区分容量预测、真实资源计量、账单不确定性。随后 S6c 完成第12篇读者实际命令路线、从干净 clone 复跑跨层 SandboxPool publish/submit/execute/import，S7 全书结构/独立技术审读、完整 CI 与 PR。


### S6b · 2026-12-30（北京时间）

- 深入 `11-production-engineering/reliability-cost.md`：按资源持有时间而非 Run wall time 分解负载，从相同平均利用率、不同突发期限达成率推导调度/扩缩容控制；限制重试，按同成熟 cohort 区分绝对成本、每成功任务/按期成功成本以及未知费用假设区间。由数据库恢复点早于 intent、外部效果不随恢复副本回滚的真实本机反例推导多水位恢复资格、三个门禁、旧部署身份隔离及不同 RTO；区分独立任务评测、确定性软件回归和容量评估，保留旧索引标题/路径，迁正文消重。核对 Python 3.12 SQLite backup 与 PostgreSQL16 逻辑备份、PITR 文档，固定 recovery_readiness/external_recovery_evidence/SandboxPool 源码。新增按计算结果绘制的槽位时间图，明确不是真实生产指标。
- 新增 `examples/v3_capacity_cost.py` / 4 项回归：测试先缺实现失败，实算8任务/4秒、32秒窗、8秒deadline。均匀2槽 p95等待0/按时8/占用32/预留64，突发2槽为12/4/32/64，突发4槽为4/8/32/128；确定整数时间 FCFS 模型非真实压测。真实 MeteredStore 独立 Run 写入 known(3+2)、unknown、pending 各1，假设单价2、3报告 known12；仅在外部假设每未决上界20时算 upper52，未声明则 None，非真实账单。
- 新增 `examples/test_v3_restore_cut.py` 1项：实际用 SQLite backup 创建 intent 之前恢复副本，原 RemoteStore 随后通过独立合成 provider 完成并持久化相同 Run 的执行ID，恢复副本只读显示queued/epoch0、remote_ops=0、1个事件；原 provider completed 行=1 且未改变。禁止在恢复副本启动 Worker 或重发；源 Provider 是固定 SQLite 状态机，不是真实外部效果或 PG/PITR。实际重跑 11项 external evidence 纯比较，5项 recovery readiness 纯摘要/比较（默认 Python 缺 psycopg，临时独立 venv 安装 repo 固定 psycopg[binary]3.2.13 后通过，未连接 PG），SandboxPool 15项真实本机回归。全套152项 examples、106页链接/registry/SVG、Pages base 构建及 rendered checks 通过；Chrome 390/1280 加载 reliability-cost 和 production index，两张图解码、无整页溢出。未跑真实模型评测、厂商账单、跨主机负载、PG/Docker灾备或物理隔离。
- S6 尚未完成。下一批 S6c：整理第12篇动手路线，按六篇顺序提供从干净 clone 实际执行命令、输入/输出/真实身份传递与独立重 seed 的区别，复演 SandboxPool smoke 与旧 head/原子导入接缝，识别可重用已有 reference CI 路径。随后 S7 全书目录/术语/交叉引用、独立技术总审、PR 和 CI；主分支保持不动。


### S6c · 2026-12-30（北京时间）

- 新增 `12-hands-on/v3-walkthrough.md`（六站实际命令、输入/输出/身份/新建 fixture、失效保障和 reference CI 深入路线）及机制图、侧栏入口；保留第12篇旧四站和25个独立实验 URL，以参考谱系而非假装一个已集成系统来组织。更正旧 12.2 对纯 SQLite outbox 的笼统陈述：当前接受事务是 request mapping + Run + 初始事件，broker outbox 属扩展。第11篇恢复正文链接新实战导览。
- 从远端 31871bf 的干净 clone 在 Mac Darwin arm64/Python3.12.15 逐一路线执行：加法真实 tests exit1→0、c1..c4；HTTP 不读首次响应后同 key 200、变参409、1 Run、words=3、cursor2→3/4；子进程 kill 后原 Provider 1行、同执行ID、epoch1→2；两个真实本地账本故障退出71/72 均 pending、外部效果0/1，非幂等重试退出2保持1行；context/session/replay 14项、snapshot/path/log 5项、cluster nodes 4项、activation/DAG 8项通过，独立 inbox reopen pending1→materialize1→repeat0；memory/protocol/auth/model capability 41项、observation/capacity/restore 11项、external evidence 11项均通过。全套152个 examples 通过且 clone 无工作树更改（不读真实凭据、无真实厂商推理/费用/部署）。
- 实际跨层接缝：干净 clone 原 `reference/smoke_sandbox_pool.py` 运行真实多文件固定测试1/4→4/4、报告 version2、旧 lease fenced。重跑 `test_real_execution_and_diff_import` 与 `test_head_conflict_and_import_transaction_rollback` 两项均通过，验证迟到未导入报告拒绝与回滚 head、历史 replay 保留当前 head。增强现有 smoke（已在 lifecycle-local job 中），打印并断言同一真实 assignment、resource/journal identity、提交与查询实际 operation/execution ID、CAS ref/manifest_id/payload_digest、exit、报告版本和摘要、导入后的权威 head；实际输出 H0 17781ea92f42…→H1 f706afc9afcb…，修复发布 H2 008654455e92…→H3 d8634aa6d25d…，失败v1/exit1、成功v2/exit0、历史重放不回退当前 head、新 Journal 与旧 lease 分离。此接缝是真实本机文件/SQLite/固定测试子进程，不是独立 HTTP/Memory fixture 已整合或安全 Sandbox。
- 107页链接/registry/SVG、Pages base 构建及 rendered checks、diff 检查通过；Chrome 390/1280 真浏览器加载 walkthrough、实践目录，机制图解码无整页溢出。Mac 无 Docker，本轮未执行 PG/Docker 等真实集群 CI，已在实战章节精确映射 job；最终 PR CI 仍待。
- S6 核心内容完成。下一阶段 S7：先整合六篇正式书籍目录/序言/导航、旧编号路径映射与术语/图号和相邻章节交叉链接，避免重复与把 V2 的原旧目录当新书目录；然后独立技术审读（检验全部核心正文的七条契约与代码图证据，不以 lint 代替），解决真实问题、从干净 checkout 重跑完整门禁、提交 PR 并等待全部 CI 通过。继续保留主分支与审批门禁。

### S7a/b · 2026-12-30（北京时间）

- 书籍入口、序言、README、首页、VitePress 侧栏与前后篇链接按 I–VI 六篇统一；Event Store 放入 Runtime，任务调度放入 Cloud Agent，授权先于凭据；案例、旧 12.x 参考实验与十二篇旧导航全部归附录。旧 URL、章号、图号未重命名；新增从各篇问题进入正文、下一篇依赖、旧编号映射和实际六站复验的导览。术语表校准 Run/Attempt/Activation、两种 CAS、不同世代、Receipt/Unknown 与恢复口径。
- 独立技术审读基准 `500735eac477c029c3c28b2e0ee988e8fc306c5b`：逐篇阅读 I–VI 核心章、六站、关联实现与实验，检查七条编辑契约/反例推导/公式/安全与证据边界；在独立干净 clone (Darwin arm64, Python 3.12) 实跑 152 examples（22.670s）和选定 44 reference tests（1.354s）全部 OK，未修改被审版本。独立审读发现六类具体问题，本轮已更正：① workspace/remote-execution/scheduling/activation 四个可变分支源码引用固定到该完整 commit；② observability 中外部 request mapping 与所有受理 Run 不是同一量（内部子任务/inbox Run 无映射）；③ pool 的未知 allocation 不释放预约；④ durable-execution 的 absent 只在完整有效账本内允许推出未发送，不能用于旧备份；⑤ context 累计 token 公式明确请求前后两套索引及 n(n±1)/2；⑥ SQL 扫描工作量的假设改为每15秒 scrape，而非每秒。未以独立阅读代替生产认证，未运行真实 PG/Docker/云 LLM/负载；完整 PR CI 仍待。
- 本轮通过 107 页 Markdown/registry/SVG 与 Pages base 构建。增加渲染后真实 HTML fragment 校验，解析每个页面 id 与 local anchor，844 条唯一（按每页链接去重）全通过；将一个不存在 anchor 注入生成的 HTML 后实际拒绝，恢复原始字节后通过。Chrome 390/1280 两端实际加载全书目录、序言、术语、Context、Pool、Event Store、Observability 七页，9 张正文图均解码且无整页横向溢出；侧栏六组和跨篇 next 链接实测符合阅读顺序（序言→overview、context→server、event-store→pool）。构建的 chunk size 警告仍存在，不作为测试失败。
- S7 仍需最后从新 checkout 验证最终候选的全部本机门禁及真实 SandboxPool 接缝、PR CI。不得将当前独立审读通过和本地验证当成正式集成 CI 已通过。


### S7c · 2026-12-30（北京时间）

- 独立复核 `1e206dcded7d5706d30abc4a83a0c2c72fc90437`：六类审读问题均已修正，四处固定源码引用使用 git cat-file 证实目标存在；六篇依赖阅读顺序、旧映射和关键术语无阻塞问题。
- 从该精确 commit 新建无工作树变更的独立 checkout：Python3.12.15 的 152 examples（22.564s）与 44 项选定 reference 回归（1.398s）全部 OK，另外 11 项 command registry 全部通过。真实 SandboxPool smoke 从 1/4→4/4，前后两次执行 ID 不同、报告绑定可查的真实 input_ref/manifest_id/payload_digest，导入 head 分别为 f706afc9afcb…/d8634aa6d25d…，历史 replay 保留当前 head，旧 lease fenced、新 Journal 身份验证通过。一次误用 scripts 下 unittest discover 无测试被发现（exit 5），随后运行实际 reference/test_command_registry.py 11 项成功；未将零测试当通过。
- 新 checkout 完成 npm install、107 页链接/SVG/registry、Pages base build、844 条渲染 fragment 及 diff whitespace 检查；生成的未跟踪 package-lock 未提交。Mac 无 Docker，因此 PostgreSQL/Docker、真实集成以 PR CI 为准；未测试生产环境、真实模型或收费、真实安全认证。
- 准备正式 PR，CI 结果与最终可合并性待查。主分支不得自行合并或发布。
