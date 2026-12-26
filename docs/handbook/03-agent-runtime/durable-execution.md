# Durable Execution：如何在故障后继续 Agent 工作

> 2026-12-13 · L2 文档对照与参考设计；实验仅验证本地逻辑。

<script setup>
import { ref } from 'vue'
import { withBase } from 'vitepress'

const lesson = ref(null)
const sections = [
  [0, '00:00', '持久执行'],
  [27.708, '00:28', '三种恢复'],
  [77.958, '01:18', '持久化意图'],
  [126, '02:06', '重放与检查点'],
  [206.167, '03:26', '副作用与幂等'],
  [272.375, '04:32', '新进程接管'],
  [331.750, '05:32', '事务与实验'],
  [388.875, '06:29', '邮件练习']
]
function jump(seconds) {
  const player = lesson.value
  player.currentTime = seconds
  player.play().catch(() => player.focus())
}
</script>

**动画课 · 06:58**　**Agent 持久执行：如何在故障后恢复任务**

进程崩溃后，Agent 如何判断任务执行到了哪一步，哪些操作可以安全重试？本节用事件日志和检查点还原任务状态，再通过一次寄书任务，讲解如何用操作账本和幂等键避免重复发货。

<video ref="lesson" controls playsinline preload="none" style="width: 100%; aspect-ratio: 16/9; border-radius: 12px" aria-label="Agent 持久执行：如何在故障后恢复任务" :poster="withBase('/videos/durable-execution.jpg')" :src="withBase('/videos/durable-execution.mp4')">
  <track kind="chapters" srclang="zh" label="课程章节" :src="withBase('/videos/durable-execution.chapters.vtt')" />
  <track kind="captions" srclang="zh" label="简体中文" :src="withBase('/videos/durable-execution.vtt')" />
  <a :href="withBase('/videos/durable-execution.mp4')">下载本章视频</a>
</video>

<nav class="lesson-index" aria-label="跳转到视频章节">
  <button v-for="[seconds, time, title] in sections" :key="seconds" type="button" @click="jump(seconds)">
    <span>{{ time }}</span> {{ title }}
  </button>
</nav>

<style scoped>
.lesson-index { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 6px; margin: 12px 0 24px; }
.lesson-index button { text-align: left; padding: 9px 7px; font-size: 14px; background: var(--vp-c-bg-soft); border-radius: 6px; }
.lesson-index span { color: var(--vp-c-brand-1); font-variant-numeric: tabular-nums; margin-right: 3px; }
.lesson-index button:hover, .lesson-index button:focus-visible { outline: 2px solid var(--vp-c-brand-1); }
</style>

## 区分三种恢复

进程恢复是重启进程；会话恢复是重建模型上下文；任务恢复是从已持久化的动作边界继续。三者不能互相替代。Agent 每轮模型输出包含随机性和外部数据，不应在重放时默认重新调用模型并接受不同的计划。

将已提交模型响应记录为事件，工具执行保存稳定 operation_id、参数哈希、状态和结果。Checkpoint 只加速恢复，不替代事件日志；保留 checkpoint 指向的事件序号和 schema version。

## 用四条事件还原一次任务

给任务 R7 准备一张空白状态表。每次只读一条已提交的事件，问自己凭这条记录能填上哪一栏。表里用 `#07` 表示 R7 的发货操作，用 `S42` 表示仓库返回的物流单号。两者产生的时间不同。

| Run 内序号 | 这一步保存的事实 | 读完之后的本地状态 |
|---|---|---|
| 1 | 接收寄书任务 | 目标已知，方案待定 |
| 2 | 模型选择普通快递，收件地址已确定 | 可使用原方案 |
| 3 | 提交发货意图、操作号和参数摘要 | `#07` 等待确认 |
| 4 | 提交仓库回执 | 已发货，可以回复单号 `S42` |

在这个设计里，重放器只做状态更新。读到第 2 条时直接取出当时的决定，读到第 3 条时把操作标为待确认。假如重放器在这里顺手调用了仓库，即便第 4 条已经保存在日志里，也可能多发一本书。**先把历史读到已提交的末尾，再决定是否需要访问外部服务。**

试着把第 2 条之后的状态保存为 Checkpoint，附上 `run_id=R7`、`seq=2` 和格式版本。新 Worker 先验证快照及其引用，再按序应用第 3、4 条，应该得到与完整重放相同的单号。快照越频繁，恢复时通常要读的事件越少，正常运行时却要多付出写入与校验成本。若快照不可用，只有保留了足够的历史或更早的可信快照，才能回退重建。详见 [Event Store、Checkpoint 与一致性投影](../07-state-and-memory/event-store.md)。

### 两种起点，为什么能得到同一状态？

设 `S₀` 是空状态，`Eᵢ` 是第 i 条事件。每次只做一次状态更新，`Sᵢ = apply(Sᵢ₋₁, Eᵢ)`。检查点保存的 `S₂` 已经包含前两次更新的结果。因而只要快照对应同一段历史，后续事件完整且更新规则一致，以下两次计算就等价。

```python
from functools import reduce

# events[0] 是第 1 条事件，events[2:] 从第 3 条开始。
full = reduce(apply, events, empty)
snapshot = reduce(apply, events[:2], empty)
resumed = reduce(apply, events[2:], snapshot)
assert full == resumed
```

动画把事件画成蓝色模块，读头移到哪一格，屏幕就显示这一条事件如何更新状态。金色标记指向快照覆盖的最后一条事件。两条路径都还原了配送方式、操作号和单号 `S42`。少应用两条事件并不意味着耗时减半，加载和验证快照也需要时间。

**动手验证**　在仓库根目录执行 `python3 videos/durable/replay.py`，对比完整重放、快照和恢复后的三个状态。再看只有前三条事件时的断言，发货操作号已经存在，单号仍为空。这个本地例子只演示状态更新，快照的来源与完整性需要由实际存储系统校验。

## 典型不确定窗口

现在遮住第 4 条，假设仓库按这个标识区分请求，且能查到已完成的发货记录。Worker 先提交 `pending`，再联系仓库。如果在第 4 条提交前断电，无论请求还在本地，还是包裹已经出库，重启后看到的都可能是同一行 `pending`。这行记录只能说明本地还缺结果。

如果新 Worker 给同一笔发货分配 `#08`，仓库就可能把它当作第二笔订单。沿用 `#07` 查到已发货，便可以保存原回执，继续后续步骤。**查询暂时没有结果，也不能据此断定发货失败**。先确认下游是否仍能对相同参数和原幂等键去重，再决定是否重试。

| 崩溃位置 | 恢复动作 |
|---|---|
| 记录 intent 前 | 可重新规划，尚未发起执行 |
| intent 已提交、请求未发出或状态未知 | 查询下游 operation_id；按工具策略决定重试 |
| 下游已执行但结果未持久化 | 查询结果或带原幂等键重试 |
| result 已提交 | 直接使用持久结果，禁止重复执行 |

对于不支持幂等或结果查询的写操作，不能保证自动安全恢复。标记 needs_reconciliation，保留审计材料并要求人工核对。Fencing 保护接受该 token 的资源，不会凭空阻止外部服务已收到的请求。

## 两种持久模型的对照

Temporal 保存工作流历史，通过确定性工作流重放恢复控制流；外部工作放入 Activity，失败可能导致 Activity 再执行。Agent 应把模型推理、外部工具与网络请求放在可记录结果的边界，不能把非确定性直接写进需要确定性重放的工作流逻辑。

Cloudflare Agents 的 Fiber 模型使用持久任务记录和显式 checkpoint，恢复函数由开发者编写，不等同于 Temporal 的历史重放。两者都需要业务层处理外部副作用。

## 自研最小设计

持久表 runs、run_events、tool_operations、outbox。工具请求和 outbox 同事务提交；执行器先查询下游，再依据工具的 capability policy 选择重试、恢复或核对。幂等键绑定租户、Run 和逻辑工具调用 ID，而不是 Worker attempt；参数改变必须生成新操作或拒绝冲突。

对于只读查询，重试仍可能返回不同值，因此已提交的结果需要保留。对于支持幂等写入的工具，重试安全性取决于下游去重范围与保留期限。对长命令维护 execution_id、stdout/stderr 游标、退出码；不要在断线后自动重启命令。

## 从仓库迁移到邮件服务

如果把发货换成发送邮件，服务既不能按操作号查询，也不能去重，发送后连接就中断了。即使新 Worker 能完整恢复邮件正文、收件人和请求时间，也无法凭这些信息判断对方是否已经收到邮件。此时应保留未决操作及相关证据，暂停自动重发，交给人核对。多保存一份进程快照也不会改变邮件服务的能力。

## 实验

[持久执行故障注入](../../labs/durable-recovery.md) 模拟下游成功后 Worker 崩溃、参数冲突和不具备幂等能力的工具。视频中的实验走的是同键重试分支。第一次调用在模拟服务生效后中断，重新打开 SQLite 账本后再次调用，累计两次调用、一次生效。把同一键的参数从 `book` 改成 `other` 后，账本在调用下游前抛出 `ValueError`，两个计数都不变。模拟服务的去重字典一直留在进程内。这个实验没有验证真实仓库查询，也不证明分布式 exactly-once。

资料（访问 2026-12-13）：[Temporal Durable Execution](https://docs.temporal.io/durable-execution)、[Activity Definition](https://docs.temporal.io/activity-definition)、[Cloudflare long-running agents](https://developers.cloudflare.com/agents/concepts/agentic-patterns/long-running-agents/)。

## 版本化源码补充

[Cloudflare Agents Fiber 源码研究](../../projects/cloudflare-agents.md) 在固定 commit 核实 Fiber 基于 Tasks 的单步 Task 适配，不应把文档遗留的旧运行表结构视作当前实现；恢复依赖显式 checkpoint 与业务 hook，而非原 closure 的自动重放。
