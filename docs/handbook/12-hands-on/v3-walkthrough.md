# V3 综合实战：一次修复任务的六个系统边界

> 阅读目标：先亲手验证一个故障任务的确定性契约，再将其推进到版本绑定的实际执行与恢复。所用的合成输入、测试命令和本机文件均可在无云凭据条件下复现。没有把多个独立实验包装成一个已经端到端部署的 Agent。

从序言的 R1 出发：一个小项目有错误，目标是得到通过验证的变更。若用户离线、Worker 失联、远端回执未知、文件版本推进、权限撤回或数据库从旧备份恢复，为什么仍不能把绿色测试或模型答复直接当作完成？六篇正文给出了六个互相依赖的约束；下面将它们落到具体可运行的代码。

先区分**教学情境的连续性**与**程序状态的连续性**：前两篇的 R1 是脚本化加法修复、独立词数服务和远端 Probe 等各自新建的 fixture。它们的 Run ID、SQLite 文件和测试产物不自动跨程序传递。第三站实现一个真实连通的本机跨层接缝：同一 assignment、同一 Journal、同一 CAS 和同一权威 Workspace head 经过两次执行与报告导入。后续站点改变故障维度并独立重新 seed；如果要把前几站扩展为统一网络、数据库和真实模型的系统，须沿已有 reference 集成路线，而不是复制随机 ID。

![六站教学路线与真实跨层接缝](/diagrams/v3-reader-walkthrough.svg)

图 12-V3-1：六站共享问题而不共用一个数据库，实线表示第三站本身的真实数据传递，虚线表示学习依赖。箭头不是部署拓扑。[查看原图](/diagrams/v3-reader-walkthrough.svg)。

## 0. 从干净 checkout 开始

需要 Git、Python 3.12 和 POSIX 本机环境（Linux/macOS）；第 III 站会在临时目录执行仓库中固定的合成算术测试程序。不要将未知项目、生产数据库、真实用户文件或模型 Key 放进实验。所有临时 fixture 当次创建，脚本完成时多数自动清理。若要查看日志，重定向或复制输出到独立实验目录。命令在仓库根目录执行。

```bash
# V3 尚在审阅分支时（合并后使用包含本页的正式版本）：
git clone --branch book/v3-system-textbook --single-branch \
  https://github.com/helloimcx/agent-infrastructure-book.git agent-book-v3
cd agent-book-v3
git rev-parse HEAD
git status --short
python3.12 --version
# 之后使用同一个 Python 解释器；以下简写 python3.12
```

如使用 uv 而没有 python3.12 命令，可将每条命令的解释器替换为 `"$(uv python find 3.12)"`。本文实跑环境为 Darwin arm64 / Python 3.12.15（2026-12-30，北京时间）。先在远端独立分支提交 `31871bf640a9e068b0c60cd1077cab36c5a608c6` 的干净 clone 中执行各站原有 fixture；本章增加的 smoke 身份链输出沿原路径补充断言，发布前再用新 checkout 验收。随机 UUID 和某些环境相关输出每次可能不同，比较同一轮的关系而不是硬编码 ID。

## 1. 六站概要：输入、结果和身份怎样传递

| 站点 / 读者目标 | 输入与实际输出 | 真正继续使用的东西 |
|---|---|---|
| I Harness：[循环](../02-agent-harness/loop.md) | 固定源文件与测试，真实子进程 exit 1→0，test/read/patch/test | 同一内存消息历史和 call ID、实际修复文件摘要；此站临时文件清理，下站独立新建 |
| II Runtime：[接受](../03-agent-runtime/agent-server.md)、[持久执行](../03-agent-runtime/durable-execution.md) | 本机 HTTP 重发同 key 只1个 Run，200/409；另一个 fixture kill 旧 worker 后原执行查询 | 同一 HTTP Run ID 和 seq；另一个远端例子在自己的两库共享 operation/execution ID。与 I 的文件不接通 |
| III Sandbox：[Workspace 版本](../05-execution-environment/workspace-versions.md)、[生命周期](../04-agent-sandbox/lifecycle.md) | 一次 assignment、2个源文件、测试 1/4→4/4，report version 2 | **贯穿同一 CAS head、资源 ID、journal identity、operation/execution ID 以及原 manifest**，真实导入/旧 head 拒绝 |
| IV Cloud Agent：[集群](../06-cloud-agent/reference.md)、[激活](../06-cloud-agent/activation.md) | A 失联，B 不能接管原执行；另一个持久 inbox 无唤醒消息仍物化1次 | 测试各自保持原 Provider 身份或 inbox occurrence/Run；不是 III 的 pool 被搬到真实云 |
| V Memory/Security：[记忆](../07-state-and-memory/agent-memory.md)、[凭据](../10-security/credentials.md) | 旧来源笔记拒绝，截断模型流不能执行工具，已消费票据不可重放 | 同一各自事务的 scope/version/reservation/epoch；数据和 HTTP 模型均固定 fixture |
| VI Production：[观测](../11-production-engineering/observability.md)、[恢复](../11-production-engineering/reliability-cost.md) | 遥测3/0但权威1/2/1；恢复副本没有原 intent，Provider仍完成 | 同一各自权威账本对照独立遥测/恢复副本及原执行。不是跨站共享费用/租户账户 |

每一站都先问一个失败问题，再执行代码并用权威数据判断；下面提供一条精简动手路线及扩展入口。不必先部署完整的 Docker/PG 参考集群。

## 2. I · Harness：先证明循环真的修了文件

```bash
python3.12 examples/v3_loop_demo.py
PYTHONPATH=examples python3.12 -m unittest -v test_v3_context_projection
```

观察：

```text
test_exit_codes: [1, 0]
tools: ["test", "read", "patch", "test"]
patched: true
terminal: run_completed
artifact_sha256: ba1a531f581d2e6094e978ed6f7aca7a8d92eeb62c6e7ad73ee692f7f18bc772
```

同一子目录的 add.py 实际从减法修成加法，固定 unittest 第一次失败，第二次通过。这个摘要是源文件字节，不是 Run ID；确定性模型只调用固定四项工具步骤，不是评测 LLM 会不会修 Bug。Context 测试再观察完整调用/结果组合不会被预算投影截断。下一站从另一个纯词数 Run 开始，保留的只是“已接受、已执行、已验证”的判定契约。

## 3. II · Runtime：故障发生后能否恢复同一意图？

```bash
python3.12 examples/v3_acceptance_demo.py
PYTHONPATH=examples python3.12 -m unittest -v test_v3_session_history test_v3_replay_client
python3.12 examples/v3_remote_takeover_demo.py
```

读 HTTP 输出：`retry_status=200`、`changed_goal_status=409`、`same_run=true`、`requests_count=1`、`final_result=words=3`、`replay_after_2=[3,4]`。真正复用的是第一次持久接受的 Run ID，并从 cursor=2 返回连续事件3、4。Session 的回退/旧 revision 和 replay 缺口使用不同 fixture，不要把历史树与上述词数 HTTP 的数据库视为已整合。

remote takeover 中真实杀死旧子进程，观察以下状态顺序：

```text
before: ["running","dispatching",1,null]
provider_rows_before: 1
after:  ["succeeded","completed",2,"sandbox-ok"]
provider_rows_after: 1
same_execution: true
```

同一 Run 的租约从 epoch1到2，独立 Provider 表中的原 execution ID 在接管前后相同；逻辑 clock 控制 expiry，Provider 是固定 SQLite Probe，不是物理 Sandbox。新执行者若误调用 start，测试会直接失败。故障窗口还可通过两个互不相干的本地账本观察：

```bash
A=$(mktemp -d)
B=$(mktemp -d)
# 以下进程故意退出 71 / 72，不能将非零退出误认为测试本身意外失败。
python3.12 examples/v3_publish_demo.py "$A" run --crash before-send --unsafe
echo "$?"  # 71
python3.12 examples/v3_publish_demo.py "$B" run --crash after-effect --unsafe
echo "$?"  # 72
python3.12 examples/v3_publish_demo.py "$A" inspect
python3.12 examples/v3_publish_demo.py "$B" inspect
python3.12 examples/v3_publish_demo.py "$B" run --unsafe
echo "$?"  # 2：needs_reconciliation
python3.12 examples/v3_publish_demo.py "$B" inspect
```

A/B 均 local=pending，但 effects 分别0/1；B 停放后 effects 和 requests 仍为1。没有任何真实 PR 发送。两个目录仅为合成故障证据，先不要删除，确认对比后自行清理；不能把这些账本导入下一站的 SandboxPool。若需要更多背景，参见 [持久执行](../03-agent-runtime/durable-execution.md)。

## 4. III · Sandbox：把真实测试绑定到精确版本

从前两站抽象到固定两文件项目。这里不再只有合成结果：LocalProjectDriver 启动固定测试子进程，ProjectJournal 持久保存提交与结果，ManifestCAS 保存确切源文件和报告，SandboxPool 管理真实 SQLite 权威 head。它**不是安全隔离器**，也不执行任意用户命令；模型补丁为固定脚本：

```bash
python3.12 reference/smoke_sandbox_pool.py
PYTHONPATH=examples:reference python3.12 -m unittest -v \
  test_sandbox_pool.PoolTests.test_real_execution_and_diff_import \
  test_sandbox_pool.PoolTests.test_head_conflict_and_import_transaction_rollback
PYTHONPATH=examples:reference python3.12 -m unittest -v \
  test_v3_snapshot_publication test_v3_workspace_path test_v3_log_cursor
```

源码 `reference/smoke_sandbox_pool.py` 中，观察这一条真实连续链：

1. Pool reconcile 后 acquire(`demo-tenant`, `demo-run`,60)，输出 resource ID、epoch=1、journal identity。这个 request_id 是 Pool 资源分配身份，与前面 HTTP Run ID 不同。
2. `publish_head(lease,None,initial)` 写入两份 v1 源文件，返回 CAS manifest ref H0，设 head=H0。随后 `submit_head(lease,"test-before",H0)` 确认当前 head 并选出真实 payload；Journal 分配 execution ID X1、计算完整 payload digest D1。
3. `execute_one(lease)` 在新临时目录 materialize H0 中的实际文件并执行固定 suite；真实结果1/4通过、exit=1。它携带 X1、D1 和输入 manifest_id M0。通过 `lookup` 取回原 receipt 后 `import_execution_report(lease,"test-before",H0)` 检查原始 head 及摘要，原子导入 v1 失败报告，得到 H1。
4. 从 H1 重新构造 manifest，只将 calculator.py 内容改为加法、版本从1提升到2，保留 adjustment.py 与前一次失败报告。CAS `publish_head(lease,H1,repaired)` 得到 H2。**不能直接复用 X1/M0 去声称修复后的测试结果**。
5. 新 operation `test-after` 提交 H2，真实执行得4/4通过、exit=0、X2 沿同一个 Journal 生成，M2/D2 对应新输入。导入将报告推进到 v2 并发布 H3；旧报告历史 replay 返回 H1 但当前 head 仍是 H3。最后释放，下一 assignment 不能查旧 operation，旧 lease fenced。

新 smoke 打印每一条操作的 input_ref、manifest_id、payload_digest、execution_id、exit_code、report_version、report_sha256、imported_head、status，并实际 assert submit 返回的 execution ID/摘要等于执行和 lookup 的值、报告绑定正确输入、imported_head 是当前权威 head。注意三个摘要不同：

- H = CAS compact manifest 对象内容地址；
- M = 文件 path/version/content hash 列表摘要（suite 固定）；
- D = 完整规范化 payload 摘要，绑定 Journal 的 operation。

实际本轮示例（截取前12位用于阅读，验证代码用完整值；execution ID 重新生成）：

| Operation | 输入 ref | 输入 manifest_id | payload digest | 报告 | 导入 head |
|---|---|---|---|---|---|
| test-before | 17781ea92f42… | ffdf3800c83f… | 43f36dbdfc49… | v1 / failed / exit1 | f706afc9afcb… |
| test-after | 008654455e92… | ebbdff104c79… | 9f3ce177c8c4… | v2 / passed / exit0 | d8634aa6d25d… |

期望看见 `historical replay preserved final head`、`head report version 2 status passed` 和 `old lease fenced; fresh journal verified`。这才是单一连续真实接缝中一个修复结果的本地交付证据，不代表发出 PR 或任意程序可安全运行。

两项回归不是重复用例：其一确认实际 Journal、CAS 与 report import 跨层和正常 replay；其二先推进 head、再拒绝尚未导入的旧报告，即便旧测试通过也不能覆盖新 head。随后向独立临时 SQLite 的 report_imports 表注入 INSERT 失败，验证权威 head 未变，移除故障后导入成功，再次重试不推进版本。CAS 中可能残留无权威引用的内容地址对象，应另行安全清理，不将本地事务回滚描述为全存储擦除。

扩展路径：[Project Manifest](./project-manifest.md)、[Sandbox 生命周期](./sandbox-lifecycle.md)、[远端执行](../05-execution-environment/remote-execution.md)。真实隔离需选择经验证的 Sandbox runtime 与身份/网络边界。

## 5. IV · Cloud Agent：从单工作区到独立节点和休眠

```bash
PYTHONPATH=examples:reference python3.12 -m unittest -v test_cluster_nodes
python3.12 examples/v3_activation.py
PYTHONPATH=examples python3.12 -m unittest -v test_v3_dag_wait test_v3_activation
```

第一个测试创建真实 loopback HTTP 节点 A/B 和独立 registry，A 不可用后 B 可接受全新的资源，却不能替代 A 正在执行的原资源；A 原 registry 恢复可查回原执行 ID。替换 registry identity 时隔离，旧 health 信息不能证明当前可路由。两个本地 listener 不是两台物理机。

第二个 fixture 则重新 seed inbox，空闲 Worker claim=None、不依赖 transient wakeup，重新打开 SQLite 得 `pending_after_reopen=1`、`duplicate_created=false`、`materialized=1`、`repeat_scan=0`、事件 queued→claimed→succeeded。Schedule civil-time fold/gap 与单槽父子等待释放各自另测。不能把第三站的 Lease ID 伪造成这些节点或 inbox 的已部署资源。目标是理解调度放置、持久唤醒和执行权都以权威身份为准。

## 6. V · Memory、协议、安全：调用者改变后仍守住边界

```bash
python3.12 examples/v3_dreaming.py
PYTHONPATH=examples python3.12 -m unittest -v \
  test_v3_projections test_v3_dreaming test_v3_model_stream \
  test_v3_authorization test_v3_model_capability
```

Dreaming 的四条合成查询输出 raw/旧笔记/核验后正确数4/1/4；核验后3次事实回查+4次权威检查，不宣称模型质量或检索 I/O 改善。Projection 的真实事务回滚、墓碑、来源 generation 和记忆 CAS 保证不复活旧来源。另一个真实 loopback SSE fixture 交错分片2调用；缺 [DONE] 时虽然已收到完整参数/usage，执行仍为0次。授权用 SQLite 当前 policy/lease/批准摘要共同受理；模型代理实验只让合成 HTTP provider 接触合成 Key，票据并发消费仅1次通过，未知用量不能盲目再次预留。

这些模块互相映射原理，却是独立实验，而不是已把 Dreaming/流协议/PG 授权/凭据代理接入第三站项目。真正身份与数据库角色边界的进一步参考：[多租户 Cell](./multi-tenant-command-agent.md)、[Artifact](./secure-artifact-infrastructure.md)、[密钥与工作负载身份](./secret-identity-infrastructure.md)。

## 7. VI · Production：把完成、恢复和费用分别核实

```bash
PYTHONPATH=examples python3.12 -m unittest -v \
  test_v3_observation test_v3_capacity_cost test_v3_restore_cut
PYTHONPATH=examples:reference python3.12 -m unittest -v test_external_recovery_evidence
python3.12 -m unittest discover -s examples -q
```

观测实际账本，合成遥测 count3/0 vs 权威 accepted/claims/succeeded=1/2/1；真实 SQLite WAL 快照旧 running/pending/0，新 succeeded/known/5。突发2槽与4槽的截止达成4/8和8/8、p95等待12/4是有限确定性计算，不是生产延迟。未知费用不填0。最后一个恢复副本实际在外部意图前备份，原 Provider 已完成1行，副本仍 queued/ops=0。只读核对，不启动恢复 Worker。外部证据比较仅说明 HOLD 或 EVIDENCE_MATCHED，绝不自动授权续跑。

至此本地完成了六站概念主线、独立 fixture 验证和一个真实跨层交付接缝。本轮152个 examples 测试全部通过。若只看通过数量，仍不能断言真实模型效果、生产多租户隔离或生产灾备能力。

## 8. 从本机实验进入 reference 集成

先完成前述验证，再使用专用、隔离、可回收的 Docker/PG 环境。不要直接在生产已有命名空间、共用数据库或带真实用户凭据的机器执行 compose、故障注入或清理命令。项目的 [reference workflow](https://github.com/helloimcx/agent-infrastructure-book/blob/31871bf640a9e068b0c60cd1077cab36c5a608c6/.github/workflows/reference.yml) 含各层独立验收；V3 PR 中应查看当前分支对应工作流与实际 job 结果，旧 run 或配置文件不能证明当前通过。主书选出最接近连续参考系统的路线：

| 扩展目标 | 建议进入的实践章节 | 对应 CI job（当前分支中定义） |
|---|---|---|
| PostgreSQL/多 Worker、完整 Harness | [12.11](./postgres-reference.md)、[12.12](./unified-agent.md)、[12.13](./durable-harness.md)、[12.14](./durable-workspace.md) | postgres-compose / unified-compose / harness-compose / workspace-compose |
| 独立容器、远端 RPC、多节点、项目交付 | [12.15](./real-execution.md)、[12.16](./project-manifest.md)、[12.18](./managed-control-plane.md)、[12.19](./remote-sandbox-service.md)、[12.20](./multi-node-scheduler.md)、[12.21](./production-command-provider.md)、[12.22](./unified-command-cluster.md)、[12.23](./llm-command-agent.md) | execution-compose / project-compose / managed-compose / remote-managed-compose / cluster-compose / command-cluster-e2e / llm-command-e2e |
| 多租户、制品授权、生命周期、身份 | [12.24](./multi-tenant-command-agent.md)、[12.25](./secure-artifact-infrastructure.md)、[12.26](./production-lifecycle.md)、[12.27](./secret-identity-infrastructure.md) | tenant-cluster-e2e / secure-tenant-artifact-e2e / lifecycle-e2e / model-identity-e2e |
| 只读观察、对账、备份与外部证据 | [12.28](./observability-reconciliation.md)、[12.29](./recovery-readiness.md)、[12.30](./postgres-disaster-recovery.md)、[12.31](./external-recovery-evidence.md) | observability-contract / observability-reconciliation-e2e / pitr-recovery-lab / external-recovery-evidence |

重复练习所需资源与环境变量见对应章。上表是 reference 中已定义的测试边界，不是本次 Mac 运行结果；本机无 Docker，未跑真实 PG/Docker 集成、真实云 API、真实 LLM 或批准后的外部写入；只有前述本机与合成证据通过。真实端到端容器验证需看最终 V3 PR 的 CI；即使通过也不能替代生产厂商、安全、容量、成本和恢复验证。所有实验结果和引用均应保持其独立 scope，不能把一个 fixture 通过的断言作为另一个未执行环境的证明。

[返回工程实践目录](./) · [返回全书目录](../)
