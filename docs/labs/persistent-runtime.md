# 实验：持久 Worker 领取与过期接管

源文件为仓库 examples/persistent_runtime.py 和 examples/test_persistent_runtime.py。使用 Python 标准库 SQLite 文件数据库，不依赖外部服务。运行：

```bash
python -m unittest discover -s examples -p 'test_persistent_runtime.py' -v
```

采用 BEGIN IMMEDIATE 串行化写入事务；Run 状态与对应事件在同一事务中修改，epoch 随领取单调增加。时钟通过函数注入以避免真实 sleep 带来的不确定性。测试使用两个独立 SQLite 连接及线程屏障验证竞争领取；接管测试从新连接读取持久状态；通过 trigger 注入事件写入失败，检查状态与 seq 一起回滚。

六项测试：并发领取、接管及旧 Worker 拒绝、到期未接管也拒绝、续租、重复提交和事件游标、事件事务失败回滚。

局限：SQLite 在这里是单文件、单写事务模型，不等同 PostgreSQL SKIP LOCKED，不测试跨节点或断电持久性。注入时钟不是分布式权威时钟。示例没有租户鉴权、Session 互斥、外部副作用幂等、预算及网络 API；重复 Run ID 只验证同一 ID 不产生重复记录，没有业务参数摘要检查。不能用于生产部署。

关联：[Runtime Pool](../handbook/03-agent-runtime/pool.md) · [事件流](../handbook/03-agent-runtime/event-stream.md)。
