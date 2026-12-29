# 7.3 长期记忆：从原始事件到可追溯的检索

> V3 正文：L1 记忆证据、检索及删除协议；L4 两个独立 SQLite 库，实际测试权威/索引不一致、迟到写入、删除和同名项目。未部署真实向量数据库或评估 LLM 的提取与排序质量。

R1 完成时项目用 Python 3.12。一个月后，R2 从最新仓库读取配置发现 Python 3.13，但向量索引最相似的仍是上一轮“本项目使用 Python 3.12”。如果记忆索引更新迟到，Agent 又按 3.12 运行，错误将变成新的任务经验，被下一轮 Dreaming 再强化。

长期记忆的难点不是把一句话存入数据库，而是把该句的**适用主体、证据、生命周期、访问权**贯穿写入及读取链路。记忆可以让系统少读一遍资料，但不能让系统凭相似度选择事实。

## 1. 从数据到证据

设原始事件 e32 是工具读取 `pyproject.toml` 的结果，关联 repo-A、Workspace v7 和内容摘要 h1。提取候选“项目用 Python 3.12”时，应首先判断它到底描述什么：

| 类别 | 实际含义 | 证据与失效 |
|---|---|---|
| 用户偏好 | 用户希望默认用哪种语言回答 | 用户原话与范围，显式变更优先 |
| 环境/项目事实 | repo-A v7 的工具链约束 | 配置证据、版本、当前环境变更即须核验 |
| 经验 | 此前测试失败因数据库未启动 | 错误日志、排查路径、成功反证、适用前提 |
| 推断 | 模型怀疑某个依赖导致失败 | 保留假设和证据不足，不自动提升为规则 |

因此不用同一 confidence 排序解决所有冲突：用户授权由授权服务决定，配置由当前文件决定，执行结果由操作账本决定。置信分数只能用于候选优先级；相似度相同的两条陈述，可能一个是用户明确陈述，一个是模型推断。

```text
raw event/source_ref → normalized observation
→ task/entity projection → extracted candidate
→ evidence & policy validation → versioned memory record
→ derived search indexes → retrieval → revalidate → Context
```

在生产模型中，一个 memory_id 对应可纠正的逻辑事实，而不是向量 ID。应能回答：谁写的（用户/系统观察/模型候选），发生于何时，来源是什么，谁可以访问，何时失效，取代了哪一版。举例：

```text
scope=(tenant T1, repo A)
memory_id=toolchain.python
version=2
statement="Python 3.13"
source={workspace_manifest: h2, path: pyproject.toml, observation: e85}
observed_at=t2; valid_until=configuration_changed
status=valid
supersedes=version1
```

标识选择最好依赖规范化谓词、稳定资源 ID 和 scope，而非文字相似度；同一项目的不同分支也可能有不同工具链，事实的 scope 需足够细。如果来源是未受信任网页，记录“网页 X 声称 Y”不等于授予 Y 指令权限。将候选验证和授权变更设为不同接口。

## 2. 跨存储更新与迟到索引

权威记录和 outbox 在数据库同事务提交。全文/向量/图索引是派生存储，可能在提交之后数秒甚至数小时更新。不能凭一个分布式“两次写调用都返回成功”承诺它们永久一致，也不能用跨存储事务掩盖异步检索的降级需求。

![版本化记忆和迟到索引](/diagrams/v3-memory-revision.svg)

图 7-2：权限范围固定为 T1/repo-A，权威从 v1 发展到 v2 删除 tombstone；旧索引可见但权威回读拒绝，删除版本更新后又收到 v1 仍不可复活。[查看原图](/diagrams/v3-memory-revision.svg)。

设记录 M 的权威版本为 Va，索引版本 Vi。若 worker A 读取 v1 后卡住，B 写入 v2 并更新索引，随后 A 才恢复：无条件 upsert 让 Vi 从 2 回到 1。解决途径是让消费者按 (scope, id, version) 做单调条件写：

```text
IndexApply(M, revision, body):
    revision < stored_revision  => ignore
    revision = stored_revision  => compare content; duplicate / conflict
    revision > stored_revision  => atomically replace complete revision
```

这里要求消息携带完整 revision；若只携带差量字段，跳过版本会遗漏修改，必须按连续序列补齐，或从权威读取最新版。索引存储无法提供可靠 CAS 时，可用单写者分区、不可变 revision 文档加在线权威过滤、或在索引之外保存每对象的持久高水位。先读当前版本再无条件写不是 CAS。重试索引更新不应重新调用提取模型生成另一份事实；应绑定已经验证的版本与 payload。

另一个竞争发生在候选发布：Dreaming 在旧版本 v1 上提取新候选，用户已撤回或更正为 v2。发布要比较 expected_version=1，与当前2不一致时拒绝并重新验证证据。Compare-And-Set 能拒绝迟到 writer，但不能阻止一个逻辑上错误的 writer 主动读取 v2 然后再次误写；来源有效性和删除规则仍由治理层检查。

## 3. 测试：不让异步索引越权决定真相

`examples/v3_projections.py` 中 MemoryAuthority / MemoryIndex 用独立的 SQLite 文件演示该契约（不与 R1 RuntimeStore 假装端到端连通）。权威表保存 tenant/scope/id/version/content/source，changes 表代表可重放 outbox；发布及 outbox 一起提交。索引为简单子串候选查询，不是向量库。

```bash
python3 -m unittest discover -s examples -p test_v3_projections.py -v
cd examples
python3 - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from v3_projections import MemoryAuthority, MemoryIndex
with TemporaryDirectory() as root:
    a = MemoryAuthority(Path(root) / 'authority.db')
    i = MemoryIndex(Path(root) / 'index.db')
    v1 = a.publish('T1', 'repo-A', 'python', 0, 'Python 3.12', 'config@v1')
    i.apply(v1)
    def retrieve():
        return [m.content for m in i.retrieve(a, 'T1', 'repo-A', 'Python')]
    print('v1 indexed:', retrieve())
    v2 = a.publish('T1', 'repo-A', 'python', 1, None, None)
    print('delete committed, index stale:', retrieve())
    i.apply(v2)
    print('late v1 applied:', i.apply(v1), 'index version:', i.version(*v1.key))
    print('after tombstone:', retrieve())
    i.close()
    a.close()
PY
```

实际 Darwin arm64/Python 3.12.15 执行输出：

```text
v1 indexed: ['Python 3.12']
delete committed, index stale: []
late v1 applied: False index version: 2
after tombstone: []
```

测试另覆盖 T2 的同名 repo-A 不会返回给 T1；更正 v1→v2 后在索引落后期间返回空，补齐 v2 后准确返回 Python 3.13；同版本不同内容报 conflict；权威更新后提交前注入异常，记录和 outbox 都没有出现；删除后重开索引连接，旧 v1 消息仍被拒。另开权威连接读取持久 changes（没有投递通知），先投递 v2，再重开索引并迟到投递 v1、重复投递 v2，准确保留 v2。

这是**逻辑可见性**保证而非物理删除。实验 caller 已由可信服务解析 tenant/scope，不实现登录和真实 ACL；查询和返回之间若发生权限变更，只能说某次权威读取时刻验证通过，不能承诺跨整个模型生成周期无竞争。没有真实向量索引、embedding 服务、ACL 同步、broker、完整 provenance 验证或删除策略引擎；changes 表仍含历史 payload，磁盘与备份也未擦除。实验明确保留 tombstone 的高水位，不宣称数据已从所有介质删除。

## 4. 检索路径：候选与事实分开

首先由可信服务根据当前身份求出授权范围，再把租户、项目、资源等过滤下推索引。禁止全租户召回后把敏感候选交给模型裁剪，即使最终回答未泄漏，推理输入与 trace 也可能泄漏。返回至业务服务的候选可以只有 id、version、score；批量回读权威记录及 ACL，核对 version、scope、status、validity、source。模型真正读到的内容来自本次复核通过的记录，而不是搜索节点缓存。当检索服务不能确保 prefilter 时，不允许混租户敏感全文召回；可考虑独立租户索引或改用已授权数据的结构化查询。

这里有一个明确的取舍：版本校验会牺牲落后期间的召回率。对于旧记忆会诱发命令执行、费用或权限扩大等情况，宁愿漏检并重新读当前文件，不返回已失效内容。可用权威库按精确 key 兜底，或同步关键 tombstone 失效缓存。安全检查不得依赖索引 lag 恰好很小。

假设用户查询预算只有 150ms，检索召回 k=40，索引花 30ms；逐条串行权威查询若每次 5ms，仅 40 次回读就需要 200ms。批量 join 一次查授权/version（实际代价需测）既缩短尾延迟，也让候选一致性策略集中。并行逐条 RPC 则会把一个查询放大为 40 个下游请求，100 QPS 即 4000 RPC/s。应测 k、回读批量大小、失效率、读放大与召回准确性，不以平均向量延时作整体 SLO。

组合检索从具体查询出发：精确配置名用关键词、稳定资源 ID 用结构化键、模糊经验用向量召回、多跳关系确有瓶颈时再引入图。若全文与向量返回不同尺度得分，不能直接相加；可用 rank-based fusion 将每份候选列表的位置变成共同的优先级，再依据证据与时间重排。评分权重必须由留出的任务集确定，而不是在正文给出虚构效果。排序前后始终保留来源与版本，不根据排序直接合并真假矛盾的事实。

## 5. 删除的两个期限

- **在线不可见期限**：权威提交撤回，所有读取路径查状态，不再返回旧文档。处理缓存、顶部提示词注入、Wiki 和已组装但未运行的上下文；已发给模型的内容无法事后撤回。
- **物理清理期限**：按适用保留政策清理原始资料、提取候选、派生索引、缓存、日志、备份及 outbox 的历史 payload；记录执行证据。墓碑只需要最小身份与版本，不必保留被删除文本。

若删除索引行同时丢掉版本信息，迟到的 v1 消息会被当作从未见过的新条目。保留 fence 直到安全确认旧消息与旧快照不会再次输入；若数据删除规则不允许保留该标识，使用有范围的 generation、重新建索引及受控的事件截断等协议。备份恢复须在上线检索前应用撤回清单或更新的权威快照。只在 query 中做一个 filter 不是完成数据删除证明。

## 6. 练习：以证据评估而不是以记忆字数评估

构造含 ground-truth 来源的任务：重复正确事实、已升级配置、冲突提取、不同租户同名项目、无相关材料、已撤回条目、恶意网页内容。记录 Recall@k、授权失败返回率、过期事实使用率、证据准确率、最终任务成功率、上下文 token、后台成本。不应诱导模型强行使用任何召回结果；无证据时“重新查询”也是正确答案。

1. 将 MemoryIndex.apply 中版本检查删除，重放删除后旧消息，检查索引行；再移除权威复核，观察旧信息如何复活。恢复两个独立防线。
2. 改写为完整 revision 与增量 patch 两种消息，给出 v2、v4 先于 v3 到达时的安全规则。为什么完整版本可以跳进度而事件 fold 不能？
3. 设计清理 outbox、旧 embedding、摘要、缓存和备份的操作清单，并给一个故障恢复后重新验证 tombstone 的测试。
4. 若在线写入时只有模型推断，设计候选与已发布事实的状态机，说明何时应请求用户确认、何时重新读取配置。

下一章 [Agent 记忆与 Dreaming](./agent-memory.md) 讨论提取、维护频率和上下文注入怎样影响任务质量；本章的权威版本与检索边界依然有效。
