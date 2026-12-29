# 11.4 可靠性、容量与单位任务成本

> V3 正文：L1 资源排队、成本区间、恢复资格与评测推导；L2 Python 3.12 SQLite backup、PostgreSQL 16 恢复文档（2026-12-30 复核）；L3 固定 recovery readiness、external evidence 与 SandboxPool 源码；L4 有限确定性调度计算、真实 SQLite 用量账本与恢复副本、合成独立 Provider。不是性能压测、真实费用、模型质量或生产灾备证明。

R1 需要在约定时间内完成修复并交付。两个控制面方案吞吐相同、测试都通过，却有不同的等待时间；另一个方案把失败的调用重试了三次，让首 token 很快但没有提交结果。甚至一次灾备恢复之后，所有 Run 状态都能读取，旧数据库显示任务 queued，外部命令却早已完成。只优化局部延迟、重启速度或 token 单价，无法保证平台更可靠。

本章沿用[可观测性](./observability.md)的独立验收与成熟 cohort：评价对象是从接受到真实交付的业务任务，而非成功 HTTP、模型回复、命令退出或恢复服务进程。

## 1. 容量从资源持有时间推导

把一个 Run 拆成排队、活跃执行、外部等待、用户审批、资源回收等阶段。对于每种资源 j，记录每 Run 累计持有时间 D_j（秒/Run），同一 Run 多次领取要累加，若同一资源同时持有两个单位则按资源秒累计；不同资源可能重叠，不直接把它们相加当作用户延迟。

在稳定到达且有限均值、系统不长期积压时，平均并发工作量满足 Little 定律 L_j = λE[D_j]（λ 的单位为 Run/秒）。假设平均接受5 Run/s：

| 资源 | E[D_j] | 平均占用 |
|---|---:|---:|
| 模型请求并发 | 12 秒/Run | 60 个 |
| Runtime 执行槽 | 20 秒/Run | 100 个 |
| Sandbox 实例 | 45 秒/Run | 225 个 |

这些数不是最大并发，也不是 SLA。对均质槽位 C_j，平均利用率约 ρ_j = λE[D_j]/C_j；在相应稳态假设下需 ρ_j<1，仍须为突发、资源异质性、长尾和故障保留余量。模型服务还可能限制 token/s、请求频率与单次上下文；节点还有 CPU、内存、I/O 和租户限制。不可只按实例数量规划，参见 [分布式准入](../06-cloud-agent/reference.md) 和 [Runtime Pool](../03-agent-runtime/pool.md)。

如果模型可重试的失败概率 p=0.1、每次独立同分布、至多 k=3 次，期望尝试次数为 1+p+p²=1.11，最终仍失败的概率 p³=0.001。风险在于独立假设：区域故障时大量任务同时失败，后台无界重试使到达率放大；而未知外部写入根本不是可自动重试事件。采用分类预算、指数退避与抖动、对外负荷限制、按请求身份对账；准备未决请求容量且不能以释放租约为由抹掉原用量。模型逾时或异步 Run 等待审批也不该继续占用活跃 Worker，见 [持久委派](../09-orchestration/scheduling.md)。

### 反例：平均利用率相同，按时完成率不同

在一个32秒的完整窗口内，8个任务各自独占固定槽4秒，截止时间是各自到达后8秒（包含排队与执行），所有完成都视作通过合成验收。方案 A 有2个槽，负载均匀到达0,4,…,28；方案 B 槽数不变但8个任务均在0到达；方案 C 在同一突发下保留4个槽。采用相同非抢占 FCFS 策略。

```text
free, slot = heappop(available_slots)
start = max(arrival, free)
end = start + duration
heappush(available_slots, (end, slot))
```

`examples/v3_capacity_cost.py` 计算出的队列结果：

| 方案 | p95 等待（最近秩） | 截止内通过 | 占用槽秒 | 预留槽秒 | 空闲槽秒 |
|---|---:|---:|---:|---:|---:|
| A：均匀、2槽 | 0 | 8/8 | 32 | 64 | 32 |
| B：突发、2槽 | 12 | 4/8 | 32 | 64 | 32 |
| C：突发、4槽 | 4 | 8/8 | 32 | 128 | 96 |

![同样资源用量下的到达形态和等待时间](/diagrams/v3-capacity-burst.svg)

图 11-3：A 均匀到达与 B 突发使用相同总 work、相同容量与窗口；C 扩容换取截止内完成。槽条按实际计算的 start/end 绘制，非生产采样。[查看原图](/diagrams/v3-capacity-burst.svg)。

A/B 平均利用率均为50%；B 却有四个超时。C 平均利用率降为25%，但解决该突发 fixture 的期限问题。如果预留槽每秒花费1个假设单位，另有固定窗口成本16，则 A 80/8=10，B 80/4=20，C 144/8=18（每截止内成功任务单位）。C 在突发下比 B 的单位按期成功成本低，绝对成本更高；A 的低成本依赖到达形态，不能要求真实用户均匀提交。

这项模型的排队是离散确定的，未处理随机服务时长、预热、优先级、节点故障、租户竞争、限流，也不是实际 p95 延迟。生产需使用真实到达 trace 与任务耗时分布做回放和隔离压测，同时观察 deadline SLI、队列最老年龄、重试放大、拒绝数与退出原因。不能把模型算出的槽数直接当成配置建议。自动扩缩容根据有效资源瓶颈与 backlog 调整，扩容创建要有明确速率和上限；缩容不应释放仍在执行或未对账的资源。CPU 低但在等模型限流或冷启动时，CPU 利用率未必是正确控制量。

## 2. 成本要分母一致、账本可追溯

在成熟 cohort 的同一观察窗口比较两种 Agent 方案。若只比较每次模型调用的单价，便忽略重试、失败任务、无效模型反馈、冷启动和空闲资源。简化总成本为：

```text
C = C_model + C_runtime + C_sandbox + C_storage + C_network + C_shared
C_per_good = C / number_of_independently_verified_deliveries
```

这里 C 的分摊范围和分母必须同一 cohort/窗口，跨窗长任务与共享资源要声明分摊规则，不能把本月失败任务或上月已接受但本月完成的部分费用凭空丢弃；若分母为0则未定义，而不是免费。比较 deadline SLI 时可再计算每按期交付成本，区别于最终交付成本。

模型成本按供应商实际计费类别计算。Runtime 与 Sandbox 按资源单位乘持有时长，实例预留采购按整个窗口而非活跃时长；空闲、失败、overprovisioning 需要分摊。不同 CPU/GPU 形状不能仅以槽秒直接价格等价。外部 Provider 可能有固定费用、token 类别、缓存写读、模型工具额外费等，实际对账按供应商规则。可测量的已报告 token 不是结算账单。

令 U 为同一 scope 下 unresolved 请求集合。若只有 known usage 的报告价值 K，最多可以报告 K 与 |U|。只有在 independently established 的每次成本上界 b_i 成立时，才允许给出模型成本的假设区间：

```text
K = Σ (input_tokens_i*price_in + output_tokens_i*price_out)
upper = K + Σ_(i in U) b_i
```

即使 K 可算，这里依赖假设价格，不能保证真实费用下界/上界（供应商折扣、退款和额外费用可能改变）。不要将已消费但没有用量的票据设置为零，也不要使用历史阈值当作硬上界，见 [凭据与额度](../10-security/credentials.md)。

本机测试复用真正的 MeteredStore，三个独立 Run 保留 known(3输入+2输出)、unknown、pending 各一个。假设每 token 价格分别2、3单位，则 known=3×2+2×3=12；如果另有经过独立确认且涵盖全部未决计费的上限20/调用，假设区间上界=52，否则 upper=None。该上界是 fixture 入参，代码没有凭空发明实际账单或校验厂商成本上界。SQLite 用量留存、只读查询是真实的；usage/价格/验证标记是合成数据。

费率版本、单位、请求 ID、资源 lease、分摊依据与原 invoice 对账记录须能追溯；旧 lease 的已知用量可独立记账，但它无权提交任务终态。重复到达的计量记录需要事件身份与幂等合并，不能因强行丢弃旧 worker 观察而把已发生费用抹掉。

## 3. 数据库恢复不等于业务可恢复

对一个 Agent Cell，需要至少区分数据库、Workspace/CAS 和外部效果三个恢复水位，以及身份与授权版本。旧数据库与远端执行之间没有原子恢复事务。一个有效恢复点 C 至少满足这些条件：

- 事务和事件可恢复，Run/Checkpoint/操作账本互相对应，schema 兼容；
- 所选 Workspace manifest 可验证且依赖齐全，结果绑定原输入版本；
- 外部效果、资源身份与供应商查询证据覆盖恢复窗口，无不可解释的原提交；
- 旧部署已被隔离/撤销，恢复代际可被权威远端验证；重新发放最小能力，并经独立放行条件允许，不能复用全部旧 token。

例如数据库和 Workspace snapshot 都在10:00备份完成，Provider 在10:03执行命令，10:05 故障。数据库 RPO 若是5分钟，不意味着外部效果也能回退5分钟。RPO 是恢复点滞后指标，不是保证某个未记录操作不存在；RTO 至少拆为发现、隔离、数据库恢复、内容/回执校验、身份重建与放行。新任务服务 RTO 与旧任务安全续跑 RTO 不同。外部无法查询的动作应保留停放，不能为缩短 RTO 忽略证据。

![恢复验收的三个边界](/diagrams/recovery-validation.svg)

图 11-4：恢复数据库后还需外部证据/身份恢复与受控放行。匹配的账本不自动授权执行。[查看原图](/diagrams/recovery-validation.svg)。

### 恢复点早于意图的真实本机反例

`examples/test_v3_restore_cut.py` 使用真实 SQLite 文件及 Python [Connection.backup](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup)，在 source 中受理 Run 但还没有任何远端意图时创建独立恢复副本；随后 source 真实执行 RemoteStore/FixtureProvider 状态机，独立 provider.db 写入 completed execution，source 成功。最后只读取恢复库，不允许新 Worker 连接该 Provider，也不发任何外部请求。

```text
restored queued, local ops=0; original provider completed rows=1
```

同一 Run ID 在恢复副本的 epoch=0、只有第一个 queued 事件，原 source 已有 execution ID。独立 Provider 的真实持久行仍存在且未改变；恢复库根本没有原意图。Provider 是合成 SQLite 状态机，没有真实云指令或外部业务。若真实系统在这里仅“重新 claim queued”，甚至连原 intent 的未知状态都没有，因此恢复前必须有外部证据窗口，而不是等 lookup 找不到才意识到问题。

固定参考源码 [42e8d00](https://github.com/helloimcx/agent-infrastructure-book/tree/42e8d0029027a0535e528b3dbbd15e0b8adeeed5)：

| 源码 | 验收范围 |
|---|---|
| `reference/recovery_readiness.py` | 以13张表有限 metadata 读取比对摘要和保守检查，限制行数；匹配仍不授权 resume |
| `reference/external_recovery_evidence.py` | 显式传入 cell、Provider generation、recovery_window 与完整性声明；比较外部 operation 或 artifact 版本/摘要，外部仅存在、缺证据、代际变化等 HOLD；即使 EVIDENCE_MATCHED 仍 resume_allowed=False |
| `reference/test_sandbox_pool.py` | 真正本机目录、Journal/SQLite 及固定执行，验证旧 head、事务失败与过期 lease 的安全拒绝；不是云集群灾备 |

PostgreSQL [逻辑 dump](https://www.postgresql.org/docs/16/backup-dump.html) 提供单库一致读取，但不自动封存 Provider；普通 pg_dump 与物理 base backup+连续 WAL 归档的 [PITR](https://www.postgresql.org/docs/16/continuous-archiving.html) 是不同机制，不能使用逻辑 dump 接续 WAL 回放。版本、角色、数据与恢复证据必须分别绑定。实际 PG 集成指南见 [灾备验收](../12-hands-on/recovery-readiness.md)、[PostgreSQL 冷恢复与 PITR](../12-hands-on/postgres-disaster-recovery.md)、[外部恢复证据](../12-hands-on/external-recovery-evidence.md)；本机没有运行这些 PG/Docker 集成或真实云恢复。

## 4. 发布门禁：比较系统能力和任务质量

不能把单元测试通过等同于模型推理质量，也不能把模型一次成功当成状态机正确。对 R1 类代码修复至少保留两类实验：

| 维度 | 控制变量与证据 | 不能用来证明 |
|---|---|---|
| 软件/故障回归 | 固定输入、工具约束、状态转换、故障位置、原始账本与验收断言 | 真实 LLM 泛化效果 |
| 技术任务质量评测 | 固定起始 repo/版本、任务与独立验证测试、预算，记录模型/Harness/工具/环境版本；多次运行 | 单凭模型自报 success、训练过程中的反馈指标 |
| 平台容量/成本 | 固定 arrival/cohort，观测期限、实际资源、账本及费用未决项 | 模拟槽位等于生产 p95、报告 token 等于账单 |

固定任务集需要含正常修复、多文件改动、工具或模型错误、空结果、恶意外部输入、丢回执、接管与长等待。运行时用于推动修复的反馈测试和真正用于验收版本的 holdout 独立：只通过 agent 可见测试可能意味着过拟合。对同一任务的随机重复报告样本数、成功比例、耗时和成本分布，控制预算/环境/评测器，不用挑最漂亮的一次。模型变更也须检查工具协议及安全回归。可参照 [Prompting Playbook](../02-agent-harness/prompting-playbook.md)；本轮未开展真实模型 benchmark。

故障验收矩阵的关键是反例是否能可靠失败：

| 注入位置 | 不变量 | 本书已有路径 |
|---|---|---|
| API 响应丢失 | 一个 request key 仍映射唯一 Run | [Agent Server](../03-agent-runtime/agent-server.md) |
| Worker 失联 | 过期世代不能提交，原执行查询 | [Runtime Pool](../03-agent-runtime/pool.md) |
| 外部回执丢失 | 保留意图与未知，不重发 | [Durable Execution](../03-agent-runtime/durable-execution.md) |
| 节点丢失或报告迟到 | 依赖完整、版本匹配、原子导入 | [Snapshots](../04-agent-sandbox/snapshots.md)、[Workspace 版本](../05-execution-environment/workspace-versions.md) |
| 恢复点早于 intent | 外部窗口证据与身份隔离 | 本章恢复副本实验、[外部恢复证据](../12-hands-on/external-recovery-evidence.md) |
| 策略撤回与接管 | 不复活旧批准或旧凭据 | [权限](../10-security/capability-authorization.md)、[凭据](../10-security/credentials.md) |

代码回滚不回滚数据库 schema 和外部效果。长期 Run 绑定 Profile/协议、工具 schema、Workspace 版本及 checkpoint 格式。采用扩展→迁移→收缩策略：新旧 Worker 都能安全读取必要字段；迁移期间以版本门禁拒绝不兼容的接管；只有旧版本流量、活动任务和回滚需要都消失后才收缩。若格式不可兼容，则暂停/排空、隔离备份及显式迁移，而不是强行恢复。灰度观察成熟 cohort 成功率、延迟、预算、权限异常与未知外部操作积压；只要任一安全不变量破坏就停止放量，不等待均值劣化。

## 5. 实验命令和练习

Mac Darwin arm64 / Python 3.12.15，本轮在仓库根目录运行：

```bash
PYTHONPATH=examples python3 -m unittest discover -s examples -p 'test_v3_capacity_cost.py' -v
PYTHONPATH=examples python3 -m unittest discover -s examples -p 'test_v3_restore_cut.py' -v
PYTHONPATH=examples:reference python3 -m unittest discover -s reference -p 'test_external_recovery_evidence.py' -v
```

前一段计算有限任务排队并检验真实 SQLite 的用量记录，恢复实验复制真实数据库、对照独立合成 Provider；最后一组纯 Python 比对11种外部证据边界。另在仅安装固定 psycopg 3.2.13 的独立临时解释器运行 recovery readiness 5项纯比较/摘要回归，并重跑 SandboxPool 15项本机实验。本轮没有真实 LLM、厂商计费、物理 Sandbox 或多机故障。[综合实战导览](../12-hands-on/v3-walkthrough.md)将从干净 clone 实际复跑真实工作区版本接缝，串起前文的机制。

练习：在突发到达样本中将每个任务的 deadline 从8秒改为12秒，用程序计算2槽与4槽的截止成功数、单位成本（固定窗口成本16），解释为什么长期平均占用不变。再构造 backup 在 local intent 提交后、provider 完成前的恢复点，写出恢复前所需的证据；若原 execution ID 查询不到，能否证明未运行？在明确的安全边界内设计一项拒绝测试，而非发出新的外部命令。

[上一篇：可观测性](./observability.md) · [下一篇：工程实践](../12-hands-on/)
