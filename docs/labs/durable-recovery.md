# 持久执行故障注入

仓库 examples/durable_recovery.py 使用 SQLite 保存 intent 和 result，模拟远端服务独立完成副作用，而 Worker 尚未提交结果便崩溃。

执行：`python -m unittest discover -s examples -v`。

四个测试分别覆盖崩溃后使用相同幂等键恢复、已完成操作不重复调用、同键不同参数拒绝、非幂等 pending 操作需要人工核对。模拟服务在测试进程内保留去重状态，SQLite 账本关闭并重新打开。它不是网络服务、并发 Worker 或真实远端持久化测试；生产需要下游持久幂等、授权、lease、原子领取和参数策略不可被调用者篡改。

关联：[Durable Execution](../handbook/03-agent-runtime/durable-execution.md)。

## V3：真实 OS 进程退出

新版 [Agent 持久执行的本质](../handbook/03-agent-runtime/durable-execution.md) 提供两个持久数据库与独立进程真实退出的实验。运行 `python -m unittest discover -s examples -p 'test_v3_publish_demo.py' -v`。这是本机模拟 provider 的实验，不是网络系统的恰好一次证明。
