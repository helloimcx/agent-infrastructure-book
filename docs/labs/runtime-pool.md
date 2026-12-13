# Runtime Pool：Lease 与 Fencing

假设 Worker A 领取 Session，随后由于暂停或网络分区失去 lease；Worker B 接管后，A 恢复并尝试写入。只依赖 lease 超时不能避免 A 覆盖 B 的状态；存储层必须检验单调递增的 fencing token。

仓库 `examples/runtime_pool.py` 提供内存模型，用可注入的逻辑时间避免真实等待。执行：

```bash
python -m unittest discover -s examples -v
```

覆盖：有效 lease 拒绝重复领取；过期 Worker 不可提交；新 Worker 接管后拒绝旧 token；不同 Session 独立。

该实验仅验证逻辑规则，不代表分布式并发、数据库事务、消息队列或 Sandbox 调度已实现。生产需要原子 compare-and-set、数据库时间、续租、审计和外部副作用治理。
