# 9.3 多 Agent 调度：依赖图、准入与公平

> V3 正文 · L1 DAG、资源向量、队列与公平性推导；L3 固定 tenant_command_store 和集群准入；L4 本机真实 SQLite 单 worker 父子任务持久等待实验，子结果为 fixture。没有完整 DAG scheduler、实际多租户共享池或生产压测。

R1 的失败有两个可能原因：算法本身错误，或者依赖版本变化。主 Agent 可以分别委派调查，再合并证据，修改并测试。假设平台只有一个 Runtime Worker。父 Run 领取它，提交子 Run，然后同步等待子 Run 的 Future；子 Run 已入队，可它永远无法获取那唯一的 Worker。

这个反例甚至不需要模型犯错：调度器的结构就保证了死锁。另一个租户若持续提交短任务，也可能让需要更大资源形状的测试一直得不到执行。我们需要让**任务图上的依赖合法、调度所需资源可用、租户分配有界**三个条件彼此独立。

## 1. 把模型计划变成持久、有版本的任务图

工作单元不等于模型的一条消息。参考结构：

```text
graph(id, revision, parent_run, policy)
node(graph_id, node_id, child_run_id, input_ref, budget,
     capabilities, state, acceptance_contract)
edge(graph_id, predecessor, successor, condition)
receipt(child_run_id, delivery_ref, input_ref, outcome_digest)
```

设 DAG 由两个调查节点 A/B、汇合节点 J、最终测试 T 组成：

![任务图与资源池](/diagrams/orchestration-dag.svg)

图 9-1：依赖关系只表明哪个任务满足输入条件，不代表采用同一个可变 Workspace 或已经分配计算资源。

节点初始 blocked；必需前驱均通过且固定产物存在，才进入 ready；获得 lease 和必要资源后 running。终态 succeeded/failed/canceled/skipped 必须具备可追溯依据。父 Run 可选择等全部、任一有效结果或显式替代，但不能靠消息到达顺序隐式决定。子任务结果需固定 version/digest，否则前驱满足后输入仍会变化。

固定 DAG 的循环检查可用 Kahn 算法：统计每节点入度，把入度 0 的节点入队，弹出并减少后继入度。最终移除数量不是 V 即有环，时间 O(V+E)，空间 O(V+E)（含图存储）。动态追加边也必须在同 graph revision 下完成验证与提交；两客户端各自读取无环图，一个加 A→B，另一个加 B→A，单独验证都通过但合并产生环。应使用 graph revision CAS 或锁来序列化修改，并限制最大节点、深度与总边数。

委派键由 `(parent run, graph revision or stable node identity, node_id)` 及固定输入绑定；重试不能每次创建新 child。如果 genuinely 修改任务输入，必须产生明确的新逻辑修订，避免将旧任务的迟到结果误用。

## 2. 一个 Worker 如何仍然完成父子任务

父等待不应持有独占 Worker：

![唯一 Worker 的等待死锁与持久恢复](/diagrams/v3-dag-wait.svg)

图 9-2：上半部分是同步等待死锁，下半部分是同一槽位按 parent→child→parent 顺序使用；child 完成后即使通知丢失，扫描权威终态可以唤醒父任务。[查看原图](/diagrams/v3-dag-wait.svg)。

关键不变量：父任务进入 waiting_child 前，子任务受理和等待条件必须同时成为持久事实。若子任务已入队但父的等待条件未提交，就可能孤立；若父先释放而子还未受理，系统可能永久等待。对于以同一个数据库保存的教学系统，可用一次事务完成：

```text
BEGIN
  assert parent currently owns execution and may delegate
  accept child with unique delegate_key and immutable input
  record dependency
  set parent waiting_child, release Runtime claim
COMMIT
```

生产必须核对 parent lease/epoch，并按具体资源独立释放：Runtime、模型调用可释放，父 Sandbox 的保留与续租另有策略。持有父独立 Sandbox 时，若子任务还需同一类型资源而池只有 1 个，仍会在新资源形成死锁；要么基于固定版本释放重建、显式共享只读能力、或预留子容量。

完成通知只是加速手段。子任务提交 terminal receipt 后，可有通知/事件驱动唤醒；父任务扫描尚未满足的等待条件作为恢复路径。检查和从 waiting_child 到 ready 的提交一起完成，重复通知不会重复运行同一父任务。也应防止取消父后被迟到 child 重新唤醒；许可 predicate 要求 parent 仍在预期等待代际/状态，不能用裸 update id。

## 3. 真实 SQLite 实验：通知故意不发送

本章新增 [v3_dag_wait.py](https://github.com/helloimcx/agent-infrastructure-book/blob/500735eac477c029c3c28b2e0ee988e8fc306c5b/examples/v3_dag_wait.py)。它只建 parent/child 两行及一个固定 slot，不构造另一套完整 DAG 引擎。使用真实 SQLite BEGIN IMMEDIATE 串行化 claim；park 在同一事务插入 child 和将 parent 置 waiting_child；一次 child terminal 提交后就关闭原连接，不发送任何通知：

```bash
python3 examples/v3_dag_wait.py
python3 -m unittest discover -s examples -p 'test_v3_dag_wait.py' -v
```

本轮 Darwin arm64、Python 3.12.15 实际输出：

```json
{"first":"parent","after_park":"child","before_scan":"waiting_child","woken":1,"duplicate_scan":0,"after_scan":"parent","result_ref":"fixture-report-v2"}
```

唤醒 SQL（节选）用权威终态与父等待状态限制更新：

```sql
UPDATE tasks SET state = CASE
  WHEN (SELECT state FROM tasks WHERE id='child')='succeeded'
  THEN 'ready' ELSE 'failed' END,
  result_ref=(SELECT result_ref FROM tasks WHERE id='child')
WHERE id='parent' AND state='waiting_child' AND EXISTS(
  SELECT 1 FROM tasks WHERE id='child' AND state IN ('succeeded','failed'))
```

4 项回归实际通过：释放槽位后 child 获得同一 slot；新连接无通知情况下扫描唤醒 1 行，重复扫描 0；在插入 child 后、park commit 前故意抛异常，两个写入全回滚，仍是 parent running 且 child 不存在；failed child 导致 parent failed，不重入 ready；两条独立 SQLite 连接并发竞争 child 槽位，只有一个领取成功（另一个返回 None）。

这里的 `fixture-report-v2` 是合成结果引用，未真实执行两文件测试；真实 Workspace 验收接缝参见 [5.2](../05-execution-environment/workspace-versions.md)。示例没有多子任务、graph revision、租户、lease/fencing、父取消、运行中的进程崩溃回收或实际远端副作用。它演示的是等待提交与恢复这一最小事务属性；生产必须结合 Runtime Pool 的 owner predicate、真实 Artifact 与预算规则。

## 4. 多资源准入：不能只数 Worker

把任务需求写成向量 d=(Runtime slot, Sandbox slot, 模型并发)。全局容量向量 C，已预留和未确认释放资源之和 U，任务可准入当且仅当每一维满足：

```text
∀ j: U[j] + d[j] <= C[j]
```

同样的队列长度不代表负载相同。假设平台 C=(8,4,8)。模型分析任务 dA=(1,0,2)，编译任务 dB=(1,2,0)，A 与 B 每项所需资源不同。若已经有 4 个 A 与 2 个 B，则 U=(6,4,8)，Runtime 还有 2 个槽位但 Sandbox、模型都满，任何该两类的新任务都无法立即运行。将 Worker 扩到 16 仍不增加当前系统瓶颈吞吐。

资源预留需避免「先占 Runtime 等 Sandbox，另一任务先占 Sandbox 等 Runtime」的循环等待。实现选项：

- 单权威库中一次原子预留多维资源，简单但锁热点，多拿的资源可能短时闲置。
- 统一资源获取顺序、有限申请和超时归还，不在不确定外部操作之后无条件释放。
- 分层协议：Worker 只在能够推进小步时持有，外部执行由独立资源账本跟踪；进入 waiting_resource 时释放可安全释放的资源。
- 若外部 provisioning 未知，已预留部分保持占用，直到实际核对；不能为了通过下一次准入忽略它。

队列也必须有限。若服务有效完成速率为每秒 4 Run，而持续新任务速率为每秒 5 Run，忽略其他变化，60 秒至少积累约 60 条新未完成任务；无限队列只延长等待，无助于恢复。通过有界 admission、request_key 重试、明确 retry-after、租户额度、排队 age 与真实阶段吞吐来控制过载。不将以秒计的 slot 并发与不可再生的 token 消费混在同一资源维度。

## 5. 公平性：租户轮流领取不一定公平

先看一个实数示范（假设资源完全同质、可分，暂不考虑节点布局与时间）：共享池 12 CPU、12 GiB；租户 A 的任务每个 (3 CPU,1 GiB)，B 每个 (1 CPU,3 GiB)。若两租户各完成一次 admission，则 A/B 的 dominant share 都为 3/12=25%，总用量 (4,4)。每人第二个任务后用量 (8,8)，dominant share 均为 50%；第三个后整体满载 (12,12)，均为 75%。而固定每任务相同 slot 假设每个 slot 3 CPU/3 GiB，只能并发 4 个任务，浪费每个任务中未使用的维度。

当 A、B 的权重以及形状不同，简单 round-robin 会给予相同领取次数，却可能提供非常不同的资源份额。例如每次 A 取 (4,1)，B 取 (1,1)，两者各取两项时 A 占 CPU 8/12，B 的主导份额仅 2/12；相同次数不是相同用量。

对共享池可以考虑主导份额启发式；定义租户 t 的已分配向量 u_t，归一化份额 s_t=max_j(u_t[j]/C[j])。权重 w_t 的策略可按 s_t/w_t 从小到大找当前**具备依赖、资格且可容纳**的租户，随后选择满足形状的请求，提交后刷新用量。这一思想源于 [Dominant Resource Fairness, Ghodsi et al., NSDI 2011](https://www.usenix.org/conference/nsdi11/dominant-resource-fairness-fair-allocation-multiple-resource-types)。此处只是可解释的简化选取规则；有限整数 slot、异构节点、权重、不可抢占任务、长期租约与任务时长均会改变性质，不能宣称实现了论文证明的全部公平保证。

另一个问题是 head-of-line blocking：B 的大任务需 4 sandbox slot 尚无连续可用容量，而 A 的小任务不断申请 1 个 slot。严格 FIFO 可能让本可运行的 A 无谓空等；无限跳过大任务则会饿死 B。可用 aging 使 B 等待超过阈值后占用未来释放的槽位，逐渐积累 4 个（只为明确具备资格的请求做保留）；这会降低短期利用率，还要有保留 TTL，避免 B 已取消或不再可运行仍浪费资源。生产应记录从 ready 到真实 start 的租户分位数、最长等待、资源闲置率与预留失效率，而不是只看结束 task 数。

Reference 的现有多租户实现没有共享池 DRF。固定 [tenant_command_store.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/tenant_command_store.py) 是独立 Cell 的配额边界：

- submit_owned 先以 tenant policy 行锁串行化，再按 principal scoped key 查既有 Run。只有新的请求才检查 outstanding quota，避免授权重试在已满时重复扣费。
- outstanding 统计非终态 Run，以及虽然终态但还未 destroyed 的 Sandbox；未回收的真实资源继续占用。
- reserve 在同 cell policy 锁下检查全租户 usage_ledger 数量与每 Run 的未知/未应用调用状态，达到 max_model_requests 时记录 quota exhausted 并结束新预留。已有未决预留沿原路径处理。

这是一种有界静态隔离：简单、获得配额的主体明确，却不可借用其他 Cell 的空闲容量；没有生产公平算法或可扩展吞吐实测。真实 PostgreSQL 配额竞态需 [Multi-tenant command agent](../12-hands-on/multi-tenant-command-agent.md) 专用栈；标准库 contract 三项与本章 SQLite 等待四项是不同实验。

## 6. 父子预算与汇合

调度资格不等于可以消耗父任务全部预算。比如父任务最多 20000 token，已消耗 6000，并行 A/B 若各查询余额 14000 后分别预留 10000，未来可能超支 6000。应在同一可串行化账本下原子检查 `spent + reserved + child_budget <= limit`，绑定唯一委派键；在确认用量后按约定结算，未知消耗保持预留或由保守策略约束，不按取消时间倒推已消耗 token 免费。时间期限、并行槽、成本上限独立记账。

子任务结果成功不代表父任务最终通过。A/B 在同一 Base ref 上派生隔离分支，J 汇合时核验分支 commit、报告及 scope，若语义冲突则人工/确定性/模型辅助解决；生成新 Workspace ref 后 T 必须重新运行最终验收。把两个旧报告拼接，不能证明合并结果。详见 [Workspace 版本](../05-execution-environment/workspace-versions.md)。

取消先持久父意图、拒绝新增节点，按策略向子节点发稳定 cancel；已经产生的外部效果要走对账，不能自动删除。遇到重试，应保留原逻辑节点与新 Attempt；如果确实要求变更输入，则以明确新节点版本和新预算执行。

## 7. 练习

1. 扩展本章单槽实验，使 child 成功/失败与父取消同时出现；写出 wake 事务前置条件与不允许的状态转换，而不是增加一条无条件 update。
2. 对 C=(8,4,8)，U=(6,4,8)，尝试让需要 d=(1,0,0) 的只读控制任务工作；这是否代表可扩大模型并发？为什么？
3. 大任务 reservation 使空槽保持预留直到攒够 4 个，但申请者已经取消。设计 TTL/reconcile，把不可用的预留安全释放，同时确保已 unknown 的远端实例仍占容量。
4. 两租户在同一个 cap 下并发 reserve 最后一个 token/slot，写一个测试说明为什么「先 read 再单独 update」不足；对照 tenant_store 的 policy row lock 或原子条件 UPDATE。

参考：Ghodsi et al., NSDI 2011（2026-12-29 查阅）；既有源码固定基线 3a8cb5a。新增例子随 V3 分支发布。编排是 Cloud Agent 控制面从一条 Run 走向多个相关 Run 的延伸，应先做单 Agent 性价比基线，再为真正独立工作引入额外执行者。

当依赖不是事先给定的 DAG，而是持续出现的用户目标、外部事件与项目知识时，继续阅读 [9.6 Project Coordinator](./project-coordinator.md)。
