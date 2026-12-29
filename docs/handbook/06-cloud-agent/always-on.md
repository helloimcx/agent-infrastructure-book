# 6.2 Always-on Agent：常驻的是义务，不是进程

> V3 正文 · L1 计划、积压与成本推导；L2/L3 IANA 时区语义及固定 Cloudflare Fiber 源码；L4 实际 Python zoneinfo 的 DST 与 occurrence 测试。没有实现全功能 cron 或部署真实 Always-on Provider。

R1 已经完成验证，Agent 还要在明天 09:00 检查 PR 状态。今天关掉 Worker，该义务仍应存在；反过来，保活一天也无法保证明天的检查恰好一次。进程重启、时钟调整、两台副本竞争，都可能漏掉定时器或重复发送结果。

Always-on 的问题是怎样在任意计算实例失效后仍保存未来要做的事，并按用户授权的业务时间与并发策略受理。

## 1. 逻辑身份、Run 和激活不是同一对象

Agent A1 包含租户、所有者、配置与授权引用；R1 表示具体目标；Activation 是某次计算执行者拥有处理权的时段。A1 可以创建多个 Run，同一 Run 可以跨 Activation，外部 Sandbox 还拥有独立生命周期。

| 模式 | 权威状态 | 适用与代价 |
|---|---|---|
| 每用户独占 CLI/VM | 进程与外部持久存储 | 复杂交互兼容；空闲成本随身份数增长，仍需故障恢复 |
| 共享可信 Runtime Pool | 数据库、事件、账本 | 自研多租户；需自己设计租户公平、并发与恢复 |
| Durable Actor | 稳定逻辑对象、持久数据 | 大量等待事件；激活、驱逐、快照及 hook 一致性 |

方式可组合：Actor 发起独立 Sandbox；CLI 是受控的执行组件；Runtime Pool 也可按 Session 串行化。个人 Agent 的身份数量不能推断永久进程数。

## 2. 业务时钟与接受状态

「工作日上午 9 点检查 R1 的 PR」至少有四种时间：

- 计划时间：IANA 时区中的 civil time，如 Asia/Shanghai 工作日 09:00。
- 逻辑触发瞬间：在固定计划 revision 下按规则解析出的 UTC instant。
- 实际接受时间：扫描器持久接受 occurrence 的时间，可因停机/排队延迟。
- 实际 claim 时间：Worker 开始推进 Run 的时间。

重试的通知到达时间会改变，不能作为幂等身份。每日固定本地 09:00 也不是固定 24h UTC interval。运行 timeout 使用单调时间，持久化目标时间及跨进程 lease 应有明确权威 UTC 时钟；单调时钟不能跨重启保存业务日期。

```text
schedule(scope, id, revision, zone, civil_rule, missed_policy,
         overlap_policy, enabled, next_due)
occurrence(scope, id, revision, logical_instant_utc, status, run_id)
unique(scope,id,revision,logical_instant_utc)
```

变更计划增加 revision；旧计划未受理的时间点须明确取消或迁移，不能因改时区而双跑。已受理 Run 按普通任务取消与恢复契约。记录 tzdata 版本和消歧规则，持久保存已解析 UTC instant，避免未来重新解析历史时间产生不同身份。

## 3. 日历缺口与折叠

![日历时间的 UTC 候选与稳定 occurrence](/diagrams/v3-schedule-occurrence.svg)

图 6-2：同一个 civil time 可能没有 UTC 候选或有两个。按策略选择真实瞬间后，重试复用 occurrence 身份。[查看原图](/diagrams/v3-schedule-occurrence.svg)。

春季当地时钟从 01:59 跳到 03:00，02:30 不存在（gap）；秋季时钟回拨，01:30 对应两个 UTC instant（fold）。[PEP 495](https://peps.python.org/pep-0495/) 定义 fold 区分两种读法，[Python zoneinfo](https://docs.python.org/3.12/library/zoneinfo.html) 使用 IANA 数据。直接附上 tzinfo 不一定验证 gap。

本书新增 `examples/v3_activation.py` 的 local_occurrences 分别尝试 fold=0/1，转 UTC 后再转回本地，仅在 round-trip 与原 civil time 相同才保留候选，去重排序。它只解析一个给定日期，不是完整 recurrence 引擎。

```bash
cd examples
python3 - <<'PY'
from datetime import date
from v3_activation import local_occurrences
print([x.isoformat() for x in local_occurrences(date(2026,3,8),2,30,"America/New_York")])
print([x.isoformat() for x in local_occurrences(date(2026,11,1),1,30,"America/New_York")])
PY
```

实际 Mac Darwin arm64/Python 3.12.15 与 Cloud Linux/Python 3.12.16 测试核对春季 gap、秋季双候选；Cloud 命令输出：

```text
[]
['2026-11-01T05:30:00+00:00', '2026-11-01T06:30:00+00:00']
```

同 UTC instant 换一种时区表示仍产生相同 occurrence_id，不同瞬间或 revision 得到不同 ID；naive datetime 拒绝。业务语义仍必须明示：gap 跳过或移到有效时刻，fold 选择最早/最晚或执行两次。时间库计算正确不等于平台已按时执行。

## 4. 漏跑、重试和积压

若每日 09:00 检查任务从 12 月 29 日至 31 日中午停机，恢复时有三个已过的计划时刻：

| 类型 | 缺失策略示例 | 理由 |
|---|---|---|
| 最新状态检查 | 合并为最新一次，前两次记 skipped/coalesced | 旧快照可能无独立价值 |
| 独立业务日期的结算 | 有界补跑每个逻辑日期 | 每次义务不能覆盖 |
| 过期即无用的提醒 | deadline 后记 skipped | 避免无效打扰 |

持久接受/跳过本次 occurrence 后才推进扫描水位；数据库与队列无共同事务时先持久 occurrence/outbox，再可重放投递。重复调度器只接受同一逻辑瞬间。若先前 Run 仍运行，另定并发策略：skip、排队、合并或有限 overlap。不要把下一天新的业务义务与昨日任务重试混淆。

假设 5000 个 Agent 同时整点触发，稳定 admission 每秒 100 次，提交本身至少 50s（不计执行）。若允许 5 分钟 jitter，平均 16.7 次/s，但必须尊重精确时限。设计观测 due-to-accept、accepted-to-claim、实际执行时长、积压年龄、跳过原因和待核对外部结果；只记录 cron 进程退出成功无法证明逻辑义务完成。

## 5. 成本与固定源码案例

10000 个身份每日各 4 次事件、平均占用 Worker 15s，总 Worker-time 600000s，平均约 6.94 个 Worker 等效单位。若 100 个事件同时到达且要求 30s 完成，假设每项 15s、无额外开销，则至少需要 50 个并发槽。平均值不能决定峰值。Sandbox 保有、存储、模型及网络需独立计费，空闲 CPU 近零不代表免费。

[Cloudflare Agents 固定研究](../../projects/cloudflare-agents.md) 的 [fiber-runs.ts](https://github.com/cloudflare/agents/blob/85b53f1340d2e8a0daf3dfc412cc72f5e8cf4c45/packages/agents/src/fiber-runs.ts)（85b53f1）把 Fiber 实现为 Tasks 的单步任务适配，不同于早期文档的旧表示意。源码区分 local closure 和 recover；后者从 checkpoint/业务 metadata 重建。startFiber 可关联既有任务身份/idempotency key，不代表任意外部效果恰好一次。keepAlive 降低闲置 eviction 风险，不是崩溃恢复机制。未部署 Cloudflare 或验证实际定时 SLA。

## 6. 练习

1. 将 Asia/Shanghai 的 09:00 转 UTC，验证同 instant 的两种表示产生相同 occurrence_id；比较纽约 fold。
2. 为三日停机分别设计合并、跳过和逐日补跑的账本记录，说明怎样原子推进水位。
3. 100 个事件、25 个槽、每项 15s，理想情况下最后一批何时结束？授权撤销后为何不能只停止本地 timer？

下一章 [激活控制面](./activation.md) 将用真实持久 inbox 验证通知丢失后如何继续。资料（2026-12-29 查阅）：[PEP 495](https://peps.python.org/pep-0495/)、[Python 3.12 zoneinfo](https://docs.python.org/3.12/library/zoneinfo.html)；固定 Cloudflare 源码见项目页。
