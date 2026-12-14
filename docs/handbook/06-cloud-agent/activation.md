# 6.4 持久身份与按需激活：Always-on Agent 的控制面

一万个长期 Agent 身份不等于一万个常驻进程。真正需要常驻的是身份、配置、待处理事件与恢复条件；计算可以在收到消息、定时触发或外部回调时按需分配。

## 1. Activation 与 Run

Agent identity 保存用户授权、策略和长期设置；Inbox 保存输入事件；Run 表示具体用户目标或自动化任务；Activation 表示某次计算资源获得执行权的时段。一次 activation 可以处理有限数量的事件，也可以仅驱动一个 Run；一次 Run 可以跨多个 activation。

![持久身份与临时计算](/diagrams/agent-activation.svg)

例如定时检查代码仓库的 Agent，在 9 点收到计划触发事件，先持久接受 occurrence_id，再创建 Run。它查询 PR，生成报告并写入结果，之后释放计算。如果需要用户批准，则保存待批准状态，在收到批准事件后重新激活。

## 2. 从 inbox 到调度

接收事件时验证来源、租户及 payload，使用稳定 event_id 去重。在同一事务保存 inbox 记录与 wake intent，或采用能够扫描未处理记录的可靠队列。wake 可能重复，不应直接导致多个 activation 同时写同一身份的状态。

激活流程先读取是否已有有效执行者；若有则向其交付事件或等待，若没有则申请 lease 与容量。路由层的 singleflight 只合并同进程内重复唤醒，跨实例仍需持久所有权。Substrate 的 [Actor Resume](../../projects/substrate.md) 展示了 lease、Worker epoch 与入口合并的不同作用范围。

## 3. 空闲回收与竞争

一个常见错误是 Worker 发现 inbox 为空后直接关闭，而新事件恰好在检查之后到达，导致丢失唤醒。可以在事务中检查队列水位并将状态切换为 idle，新事件提交时根据权威状态记录 wake intent；或者由周期 reconcile 扫描未处理事件。关键是空闲判断和新事件接受不能存在不可观察的缝隙。

释放计算之前，保存最后事件序号、未完成操作、Workspace 版本、恢复条件与必要快照。不是所有等待都能安全释放：若远端工具无查询接口且必须保留连接，需先改进执行契约或接受资源占用。

## 4. 定时与外部回调

定时计划记录 timezone、schedule_id、计划触发时间、漏跑策略与并发策略。将 schedule_id + logical fire time 作为 occurrence_id，可以区分调度器重试与下一次真正触发。遇到夏令时、停机与积压时，应明确跳过、合并或补跑，而不是全部触发。

外部回调验证签名、来源及对象关系；同一事件重复到达时只推进一次业务状态。回调可能早于 waiting 状态写入，因此先保存 inbox，进入等待后再次匹配。

## 5. 分层选型与成本

Cloudflare Durable Object 与 [Fiber](../../projects/cloudflare-agents.md) 关注应用身份和任务检查点；Substrate 关注隔离执行身份与 Worker 资源调度。这两层可组合，不能简单替换。若任务主要操作文件，文件版本和逻辑 checkpoint 可能已经足够；复杂桌面任务才需要保留完整机器状态。

假设 10,000 个身份每天触发 4 次，每次平均占用逻辑 Worker 15 秒，则平均活跃计算为约 6.94 个 Worker 等效单位（40000 × 15 / 86400），未考虑峰值、并发模型调用与恢复成本。该数字不是实际部署容量。按时间分布、任务长尾和预算分别计算各资源池。

## 6. 验收

验证重复 wake、跨路由竞争、空闲回收时新事件、计划漏跑、回调早到、租约失效、恢复时权限撤销。观察 wake-to-run latency、空闲成本、积压年龄、重复执行和恢复正确率。真实部署还需测试持久消息与跨节点恢复。

本章为参考设计，现有本地 Agent Server 实验只涵盖单用户 Run 领取与重启接管，不实现持久 inbox 和定时唤醒。延伸：[Always-on Agent](./always-on.md)。
