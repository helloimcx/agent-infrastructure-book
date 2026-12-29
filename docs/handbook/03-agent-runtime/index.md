# 第三篇：Agent Runtime

> 本页为旧编号导航。V3 正式阅读顺序见[全书目录](../index.md)，本页内容归入第 II 篇；原章节编号、图号、链接和实验入口保留。

Harness 解决如何决策，Runtime 解决谁来运行决策、何时停止及怎样恢复。如果 R1 的客户端连接消失、Worker 被杀死、用户回退会话，或远端工具结果丢失，我们仍需要知道其权威状态和下一步。下面按机制依赖而非旧目录序号阅读，原有章节 URL 和历史编号保留。

## V3 阅读顺序

| 顺序 | 正文 | 这一步要解决的失败 |
|---|---|---|
| 1 | [Agent Server](./agent-server.md) | HTTP 响应丢失，不重复接受 Run |
| 2 | [Session 持久化](./session.md) | 回退历史后旧模型结果不能覆盖新分支 |
| 3 | [Event Stream](./event-stream.md) | 断线、乱序、历史缺口后继续观察 |
| 4 | [Runtime Pool](./pool.md) | 并发领取与租约过期后拒绝旧所有者 |
| 5 | [Durable Execution](./durable-execution.md) | 外部效果成功而本地回执不明时正确停放、对账 |
| 6 | [Runtime 与 Sandbox 分离](./separation.md) | 跨信任域执行、接管、取消与身份绑定 |

本篇将 R1 的控制面和运行机制分成六项可验证的契约。以下简要索引保留旧小节链接，具体机制推导、源码、图及实验请进入对应正文。

## 3.1 Agent Server 与持久接受

请求身份与接受事实由持久事务建立；HTTP 202 不表示已领取。真实断线、同 key 返回同一 Run、旧参数冲突与事务回滚见 [Agent Server](./agent-server.md)。

## 3.2 Worker Pool 的含义与实现

Worker 是逻辑执行资源，不必是一进程一用户；lease、epoch 与准入控制需要分别处理。实际进程接管、旧写者拒绝和容量推导见 [Runtime Pool](./pool.md)。

## 3.3 运行时与执行面如何分离

分离后的安全性依赖真实授权和资源边界。实际 Runtime 进程退出后，通过独立 Provider fixture 查询同一 execution 的实验见 [Runtime 与 Sandbox 分离](./separation.md)。

## 3.4 Session、事件流和客户端重连

Session 的历史分支及 revision 与 Run 事件 seq 不是同一聚合。见 [历史树与条件提交](./session.md) 及 [连续游标](./event-stream.md)。

## 3.5 Durable Execution 与外部副作用

外部效果和本地回执属于不同权威存储。在回执未知时不能自动认定已成功或尚未执行。完整故障实验见 [持久执行](./durable-execution.md)。

## 篇末检查：Runtime 的验收 {#_3-6-runtime-的验收}

依次运行以下本地入口，观察每项机制的反例和实际结果：

```bash
python examples/v3_acceptance_demo.py
python examples/v3_session_history.py
python examples/v3_replay_client.py
python -m unittest discover -s examples -p 'test_worker_process_recovery.py' -v
python -m unittest discover -s examples -p 'test_v3_publish_demo.py' -v
python examples/v3_remote_takeover_demo.py
```

读者应能画出 Run 及 Attempt 的区别，证明过期执行者被拒绝、连续游标不能跳过缺口，以及为什么控制面无法通过本地账本单独证明远端效果。

这些切片复用现有 SQLite、Harness 和 Provider 契约，但它们还不是一套部署后的完整 Agent 平台；本地 fixture 不执行真实云端工具，Session Workspace 仍只是标签，实际测试修复在 Harness 实验完成。后续篇章会将 Sandbox、版本化 Workspace、远程执行和多租户服务的实际参考工程逐步连接，并标明每个真实验证边界。

[上一篇：Agent Harness](../02-agent-harness/) · [下一篇：Agent Sandbox](../04-agent-sandbox/)
