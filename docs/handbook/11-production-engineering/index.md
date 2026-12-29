# 第十一篇：生产工程

能运行一个 Agent Demo 与能运营一个稳定平台之间存在很大差距。生产工程关注任务是否可靠完成、用户是否得到可解释的进展、系统能否在负载和故障下控制成本。本篇建立指标、评测、容量与发布方法。

## V3 阅读路线

- [11.1 可观测性与 SLO](./observability.md)
- [11.4 可靠性与成本](./reliability-cost.md)

## 11.1 可观测性：沿 Run 追踪

详见 [11.1 可观测性](./observability.md)：权威账本、遥测身份、一致快照、成熟 cohort 与可恢复故障归因。用户交付需要独立验收，Trace 和进程存活不是业务成功。

## 11.2 评测与软件回归是两套体系

[独立任务验收与发布门禁](./reliability-cost.md) 区分固定软件故障回归、随机模型质量评测及真实平台容量。

## 11.3 容量与弹性

[容量推导与突发反例](./reliability-cost.md) 从各资源持有时间估算并发需求，用同窗口的确定性队列实验解释平均利用率与截止成功率的差别。

## 11.4 RPO、RTO 与故障演练

[恢复资格](./reliability-cost.md) 由恢复点早于外部意图的真实 SQLite 副本推导。进一步动手：[恢复验收](../12-hands-on/recovery-readiness.md) 与 [外部恢复证据](../12-hands-on/external-recovery-evidence.md)。

## 11.5 成本归因

[单位交付成本与未知费用](./reliability-cost.md) 使用相同成熟 cohort、资源持有与已报告用量，明确费用上界假设。

## 11.6 发布与运营

[发布门禁](./reliability-cost.md) 需要独立验收和兼容性的证据，不用 HTTP 200、模型自评或本地回归替代。

[上一篇：Agent Security](../10-security/) · [下一篇：工程实践](../12-hands-on/)
