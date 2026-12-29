# 7.7 Agent 记忆：从会话笔记到 Dreaming

> V3 正文：L1 在线/离线记忆维护和预算推导；L2 [Anthropic《The components of agent memory》](https://www.anthropic.com/research/components-of-agent-memory)（2026-11-06）与 [Dreaming Cookbook](https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow)（2026-11-02），复核于 2026-12-29；L4 有界合成事实和 SQLite 的候选发布、撤回、上下文选择与非模型对照实验。早期阅读起点：[Chasen《讲透 Agent Memory：从怎么记，到为什么需要“做梦”》](https://x.com/chasen_liao/status/2132405033723379929?a=66HgzaEN2m2CuyBVZ3Q&s=20)。

R1 修复代码时确认 repo-A 使用 Python 3.12，后台分析 Agent 从历史中写出候选笔记。待分析完成，R2 已升级到 3.13；甚至用户可能删除这条记忆。上一章通过 revision 防止索引迟到覆盖新数据，但即使 Dreamer 读到**最新 memory revision**，仍可能拿旧来源生成一条新的 3.12 记忆。后台一遍遍重放历史，会把错误结论变成越来越自信的规则。

本章的核心问题是：怎样把模型提出的、有时很有用的经验转化为可受控撤回的长期知识？维护流程需要哪些状态和验证点？什么时候值得给记忆维护花费计算资源？

## 1. 哪些经验值得长期保存

每次写入都是一次对未来需求的预测。可以按信息是否易于重新读取、复用频率、错误成本和证据稳定性判断：

| 信息 | 推荐处理 | 理由 |
|---|---|---|
| 当前分支、退出码、外部发布状态 | 读 Git、CI、操作账本 | 旧笔记不能充当执行权威 |
| 用户明确确认的长期偏好 | 有范围、可撤回的高频笔记 | 能避免每个新会话重复询问 |
| 难从当前界面重建的经验（验证过的排查顺序） | 项目级记忆，附证据、前提、适用对象和版本 | 节约重复试错 |
| 无法重现的报错、模型假设 | 原始事实/候选；不提升为规则 | 先验证，否则可能积累错误 |

同一条「启动数据库」可能是环境事实、历史经验，或用户发出的操作授权。三者不可互换。即使记忆内容本身正确，模型也不能据此启动未授权进程；其能力许可仍要由[工具网关](../08-capabilities-and-protocols/gateways.md)决定。Session 压缩只是让当前任务继续，长期记忆则要服务未来尚未确定的任务，因此有不同的保留、冲突和使用策略。

在线路径应少而及时：记录可能有跨任务价值的 observation/candidate，保存足够定位来源的信息；耗时的多会话比对、冲突核验和知识整理尽量移到后台。除非任务本身需要立即更新当前有效偏好，否则不要把长时间的反思阻塞用户请求。

## 2. Dreaming 的输入账本与输出补丁

把 Dreaming 看作一项有边界的写任务，而不是定时把对话全文再交给模型。一个可恢复的 batch 可以表示为：

```text
dream_job(scope, input_partition, from_cursor, through_cursor,
          base_memory_revision, policy_revision, status)
candidate(fact_id, expected_memory_version, source_id,
          source_generation, proposed_value, evidence_kind, status)
cursor(scope, partition, last_committed_or_disposed)
```

输入 cursor 固定的是受授权的范围与已完成事件的边界；重复扫描不能让一个尚未处理的候选永久丢失。解析/提取可能超时、产生不同候选或调用模型产生费用，因此建议持久化 input batch、候选或明确的跳过理由，再推进水位。模型调用和写入不在同一事务：若模型响应丢失，可以重新提取候选，但不能因为文字相似就假定已经发布。在上一章的权威记录/outbox 上增加候选账本或稳定批次身份。若不同会话分区独立扫描，则必须分别保存水位。

同一 scope 多个整理 Worker 可以并行分析，输出以稳定 fact_id 归并。一条候选默认 proposed，不应直接进入在线检索。典型审核路径：

```text
proposed ── evidence check ──> eligible ── publish CAS ──> published
     │                            │                    │
     └─ insufficient ──> pending  └─ changed ──> stale └─ source revoked ──> hidden
```

pending 是无足够证据的假设，不是失败的操作；stale 要重新取证。用户撤回的事实须有独立 tombstone/禁止再收录规则。不要把“候选本轮未发布”误写成“用户想删除这项记忆”。

## 3. 在发布瞬间重验来源和记忆版本

![后台候选发布时的双重版本栅栏](/diagrams/v3-dreaming-fence.svg)

图 7-3：候选 C 读取 memory v1 与 source g7；当前 memory v1 不变但来源从 g7 更新为 g8。仅比较 memory 版本会放行错误候选；版本、源代与撤回状态必须一起重验。[查看原图](/diagrams/v3-dreaming-fence.svg)。

考虑两个独立竞争：

1. Dreamer 读 source g7（3.12），memory 尚 v1；用户更新来源 g8（3.13）但尚未来得及整理记忆。memory CAS 仍通过，**来源 generation 比较失败**。
2. Dreamer 读来源 g8、memory v1，另一 Worker 已发布 memory v2；即使来源仍有效，旧 candidate 的 expected_memory_version 不匹配，须重新核对。如果 v2 是用户撤回，即使故意把 expected 改成2，也不得绕过撤回规则。

最小出版约束可以写成：

```text
can_publish(c, now) =
    caller_authorized(scope, publish)
    && c.base == current_memory_version(scope, fact)
    && NOT withdrawn(scope, fact)
    && c.source_generation == current_generation(scope, fact, source_id)
    && source_is_valid_and_permitted(c.source, now)
    && source_supports_claim(c.source, c.claim)
```

最后一项不是简单的余弦相似度。模型不能通过写出 “source: config” 证明它读取过 config。若字段是精确配置值，可由可信解析器得到结构化观察，再严格匹配；若是经验类的概率性总结，要求关联真实测试与反例、标明适用条件、按风险分级审核，而不是自动证明因果。不同来源冲突时需要预先定义权威优先级（当前文件优先于历史观察，用户新偏好优先于旧偏好），或保留冲突候选并请求有权限的确认，不能简单选时间戳最大者。

证据与记忆在同一事务数据库时，可在锁定相关行后原子读验证，再写 memory 与 outbox；若来源是 Git/S3/其他服务，应绑定不可变对象 ID，提交时验证受控的 authority generation，无法实现原子跨服务验证则按风险缩短有效期或回读。不可变证据哈希可以证明内容未变，但不能证明“它仍是最新版本”或“用户仍允许使用”。必须清楚说明原子性边界。

### 可运行的教学 gate

`examples/v3_dreaming.py` 复用上一章 MemoryAuthority 与持久 outbox。可信观察者先写入已解释的 typed evidence：tenant、scope、fact_id、source_id、generation、kind、content。候选只能携带期望内存版本、源代与内容；它不能编辑 evidence。DreamingGate.accept 在实际 BEGIN IMMEDIATE 事务内完成版本匹配、撤回状态、证据类别/精确值检查、MemoryAuthority 写入及 outbox 写入。read select 同样在一个短事务中从 scope 读取当前 memory/证据并返回合格快照。

```bash
python3 -m unittest discover -s examples -p test_v3_dreaming.py -v
```

Darwin arm64/Python 3.12.15 的真实 SQLite 回归验证：

| 故障/边界 | 实际结果 |
|---|---|
| 合成证据 g1=Python 3.12，候选准备好，观察者改成 g2=3.13 | 旧候选拒绝，outbox为空；g2候选可发布 |
| memory v1 已发布，来源变化但 memory 未动 | 旧笔记不被选入；重新核验 v2 后才返回新版 |
| 假值/只有 inference/另一租户的 source_id | 全部拒绝 |
| 撤回 memory v2 后，候选把 expected 从1改成2 | 原始版本冲突；重基候选仍拒绝自动复活 |
| 写后提交前异常 | memory 与 outbox 共同回滚 |
| 两个独立 SQLite 连接同时从相同 base 发布 | 1 accepted、1 conflict、1条 outbox |

本实验仅验证一个可信事实来源的精确值，不是语义 entailment、跨来源冲突仲裁、真实 LLM 提取、完整 ACL/OAuth、永久删除或跨服务原子性。trusted observer 和 scope 授权是实验假设；实际 API 不应向模型暴露 record_evidence、底层 publish 或 withdraw。SQLite 本地事务保证此快照读取时的一致性，并不保证返回后直到工具执行都不会被撤回；高风险操作仍需执行时复核。源撤回后高水位与旧 payload 保留规则见[记忆流水线](./memory-pipeline.md)。

## 4. 从笔记到 Wiki，再到 Context

在线复用可分为三层：

- **小型高频目录**：当前任务常需要的已验证约束或链接。适合结构化定位，不是授权集合。
- **可检索笔记**：特定任务的事实/经验，保存来源及有效边界。根据范围、query 和预算召回。
- **跨笔记组织视图**：Wiki 或主题图，适用于综合多个文件、反复问及的关系；派生内容可以重建。

Wiki 边与索引应引用 memory_id/version 或 immutable source ref。发布新的 Wiki revision 前检查必要来源仍存在且允许访问；对过期节点提供 invalidation 或回查，而不是以一大篇摘要绕过治理。多 Worker 同步整理同一页面，要选择文件分配、分支合并或单一发布者；不宜同时覆盖同名文件。可生成草稿到 staging，验证链接及有效性后切换 published manifest，以[快照发布](../04-agent-sandbox/snapshots.md)的方式防止读取半份 Wiki。只读挂载只能防在线 Agent 修改当前视图，不等于视图内容可信或权限正确。

实际的 Anthropic [Dreaming Cookbook](https://platform.claude.com/cookbook/managed-agents-cma-dreaming-with-a-dynamic-workflow) 使用完成的会话记录作为分析输入，并将整理后的 Wiki 提供给后续会话只读使用。研究方 [Agent memory 报告](https://www.anthropic.com/research/components-of-agent-memory) 描述跨会话笔记、组织表示与预注入的不同用途，并展示过多记录造成查找成本增加的反例。本章借用这种分层思路，**没有执行其云端示例，也不将该产品内部权限、数据模型或实验效果归因于我们的 gate**。

Context 组装的顺序：保留不可丢失的系统指令、当前目标与工具 schema；计算剩余窗口，按授权/范围筛除，重验来源与有效期，最后按相关性与收益挑选小量完整记忆记录。记忆内容以 data/provenance 封装，不当作更高优先级指令；必要规则冲突必须由授权和策略处理。

本地 select 接收已排序的 fact_id，先验证，再按完整 JSON 行的 Unicode 字符数计入剩余预算，不能截断来源字段或把仅满足部分记录当作完整事实。同一 ID 只保留一次，无完整空间则省略。这个单位是字符，不是模型 token；生产需用相应 tokenizer、工具消息包装和输出预留重新计量，避免挤掉 [Context 投影](../02-agent-harness/context.md) 的必要工具调用/结果组。

## 5. 记住并不等于学会：三个对照组

同一个小型合成项目，四个按顺序出现的查询：

1. T1/repo-A 仍是已确认的 Python 3.12。
2. 当前配置升级到 3.13，缓存笔记仍是 3.12。
3. T2 的同名 repo-A 实际为 3.10。
4. T1 的来源已撤回（在该教学快照下没有可用值）。

```bash
python3 examples/v3_dreaming.py
```

实际输出（由脚本通过 SQLite 查询、没有模型参与）：

| 策略 | 正确查询数 | 原始事实读取次数 | 记忆权威检查调用数 |
|---|---:|---:|---:|
| raw_only：每次读当前事实 | 4/4 | 4 | 0 |
| stale_notes：无范围/有效性检查的固定旧缓存 | 1/4 | 0 | 0 |
| verified_notes：先重验，有效采用，否则重查 | 4/4 | 3 | 4 |

这是刻意构造的四个确定性反例，不是统计基准；连 raw_only 与 verified_notes 的检查本身也可能读取同一个 SQLite evidence table，所以表中的 fact_reads 只是**策略层的显式事实回查调用**，不表示底层 I/O 或延时减少。第 4 项将证据标记 revoked；不模拟用户删除后仍然可以从其它独立权威源读取事实的情形。原始事实曾经有权读取也不代表撤回后可以重新提取。

真正的验收要设置未见任务、按用户和项目隔离、统计无记忆基线与同样预算下的对照。最重要的指标不是 note 数量，而是正确采用率、过期/越权采用次数、证据可回指率、质量提升、上下文 token、维护及在线成本。高风险越权案例应使用独立硬门槛，不能用平均收益抵消。

## 6. 何时值得运行 Dreaming

设未来一段时间内某类任务重复次数为 N，记忆命中且仍有效概率 h，原始查证平均成本 Lr，记忆复核成本 Lv，维护成本 Cd（均转成同一单位，如毫秒/美元/Token 的统一成本）。对 verified-first 策略，一个简化的期望成本为 Cd + N × [Lv + (1-h)Lr]。相对直接读 N×Lr，只有

```text
N × (h × Lr − Lv) > Cd
```

才有正的纯成本收益，且要求错误与权限风险独立受控。例如在某个**假设场景**：一次远程综合查证成本 100 单位，快速复核 10，命中概率 0.6，维护成本 1000；需 N>20 才能摊薄成本。当当前文件读取只需 1 单位而复核也需 1 单位时，缓存可能永远无法节省这类查证。不应该所有历史每天重新蒸馏。相反，多份复杂材料的反复查找、难重建的经验、适用于大量任务的偏好可能很值得；冲突、来源变更、热点未命中可触发有界增量。还需要按租户配额控制峰值、避免同一批次重复收费，运行时沿用[Always-on 的 occurrence](../06-cloud-agent/always-on.md)和[持久唤醒](../06-cloud-agent/activation.md)协议，而非依赖永远存活的后台进程。

## 7. 读者练习

1. 修改 gate 只检查 memory version，不检查 source generation。让观察者在候选创建和发布之间升级配置，复现错误发布，然后恢复双重栅栏。
2. 给同一事实引入当前配置、历史观察和模型推断三种证据，显式定义优先级；实现冲突进入 pending，不由 Dreamer 的置信分数决定，并测试两种相反的到达顺序。
3. 用全新项目构造 20 个未被整理 Agent 看到的测试，记录带证据与不带证据的正确率、误用率、维护成本；在真实模型有 token/调用预算的条件下再替换脚本策略，保留测试与数据处理权限。
4. 给 Wiki manifest 添加每页引用的 memory revision；当 memory 撤回时确保旧 manifest 只能用于审计、不能通过读路径重新注入；解释如何限制备份保留和避免重放已删除历史。

至此，可以从会话记录提取有证据的知识，重建并筛选视图，但没有让模型成为权威事实库、凭据管理员或授权者。下一篇讨论[能力与协议](../08-capabilities-and-protocols/)：Agent 学到某个工具怎么使用，与平台是否允许这一次调用完全不同。
