# 5.3 远程执行：一次命令，多次连接

> V3 正文 · L3 固定 HTTP Provider、ExecutionJournal、ProjectRunner 源码；L4 真实 loopback HTTP、独立进程重启、固定测试子进程、取消与回执实验；字节游标为合成帧的可运行消费者。未实现通用远程 shell/PTY 日志服务，不代表真实第三方 Sandbox 的协议。

假设 R1 在 Workspace V1 上启动测试。执行服务已经把测试录入队列，但 Runtime 的 HTTP 请求还未收到返回，连接突然中断。于是 Runtime 再发一次 start。在没有稳定身份的协议中，这是一次新的命令，可能与前一次同时修改工作树或再次发布外部结果。连接重建了，却破坏了业务语义。

为解决问题，我们需要把进程、网络连接、输出和逻辑工具意图分别建模，再用实际观测约束取消和恢复。

## 1. 什么东西应该稳定？

| 身份 | 示例 | 何时变化 |
|---|---|---|
| operation_id | R1:1:0 | 用户决定新的逻辑操作时 |
| 输入绑定 | digest(workspace_ref, suite, argv, 非秘密配置) | 任一执行条件改变时 |
| Sandbox 资源及真实身份 | S1 + generation/driver identity | 资源替换时 |
| execution_id | E1 | 首次有效受理一个操作时 |
| terminal_id（若交互） | T1 | 新建终端时 |
| connection_id / cursor | C1、stdout:42 | 重连或消费时 |

以 `submit(operation_id, digest, payload)` 为例，应该发生下列状态转换：

```text
不存在                 -> 插入 (operation_id, digest, execution_id, pending)
同一 operation + 参数  -> 返回原执行的当前观察
同一 operation + 不同参数 -> 拒绝
```

这个不变量要求去重记录与首次受理一起持久化。若另一个 Worker 接管任务，不能修改原意图绑定；同一操作的合法恢复只定位既有执行。重复传输一次查询没有问题，重复创建不可逆外部效果才是问题。跨 Runtime 的所有权校验见 [Runtime Pool](../03-agent-runtime/pool.md) 与 [分离式拓扑](../03-agent-runtime/separation.md)。

![远程命令生命周期](/diagrams/remote-execution.svg)

图 5-4：连接与执行是两个生命周期；完成命令需要权威终态，完整输出还需消费到明确的结束偏移。该图是建议协议，现有固定执行器返回有界累计日志，并非已实现此通用流式服务。

## 2. 跟踪真实 HTTP Provider 的边界

[固定版本的 remote_sandbox.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/remote_sandbox.py) 与 [sandbox_http_service.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/sandbox_http_service.py) 展示了 Runtime 和文件测试 Provider 如何不共享数据库。通信使用受限的 POST /v1/rpc：

```json
{"version":1,"request_id":"...","provider_id":"...",
 "method":"submit","args":{"resource_id":"...","run_id":"...","identity":"...",
 "epoch":1,"operation_id":"...:1:0","digest":"...","payload":{}}}
```

这只是字段示意，省略了必须通过各字段验证的完整值。request_id 用来关联本次 HTTP 请求/响应，不能替代 operation_id。服务端区分 control/worker 两种 role token。control 创建和删除资源，worker 调用 submit、lookup、cancel。资源身份、run_id、epoch 与操作绑定在实际受理端验证；错误角色返回 403，绑定冲突返回 409。对 HTTP framing、Content-Length、重复 JSON 键和消息大小都做了限制。客户端核对响应的 request_id、请求摘要、provider_id 与 method；拒绝重定向，从而避免把服务令牌跟随不期望的地址。

关键是服务端测试钩子位于持久化效果之后、发送任何响应字节之前：

```python
if after_effect(method, result):
    self.close_connection = True
    try:
        self.connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    return
```

一次 submit 即使断线，也已经在独立 Provider 的 Journal 中有记录。此时 Runtime 仅能报告「传输结果未知」，而不是「未创建」。在 `test_response_loss_create_submit_destroy` 中，测试关闭真实 socket、另一次请求以新 epoch 查询同一 operation，得到 pending execution_id；pump 固定子进程后仍得到同一个 execution_id。相同模式验证创建/销毁回执丢失，不能只依赖 HTTP 200 记账。

下列命令本轮在 Linux x86_64、Python 3.12.16 实跑：

```bash
python3 -m unittest discover -s reference -p 'test_remote_sandbox.py' -v
```

9 项全部通过。重点不是测试数，而是下面的实际观测：

| 失败注入 | 观测到的恢复 |
|---|---|
| submit 已持久化、响应被主动截断 | lookup 得到 pending，执行后 ID 不变 |
| 独立 HTTP Provider 进程 kill、同 root 重启 | lookup 恢复先前受理的 ID，报告通过 |
| 同地址、不同目录的新 Provider | pinned provider identity 不匹配，拒绝 |
| 旧 epoch 查询、错误角色 | 拒绝，未获得资源操作能力 |
| 自签名合成证书未被信任 | TLS 连接失败；仅指定实验 CA 后可连接 |

这些是实际 HTTP、SQLite、固定测试子进程、TLS 及进程重启实验；Provider 是固定教学服务、role token 是合成测试凭据。没有跨机器网络、实际 Kubernetes 调度、多租户生产 service identity 或第三方执行器。TLS 可保护链路，不意味着每条业务请求已经被授权；role token 也不是租户级权限证据。信任边界后续在安全篇进一步处理。

## 3. 进程终止与命令结果：谁能确认证据？

在 [execution_journal.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/execution_journal.py) 中，operation_id 主键、execution_id 唯一约束、digest 和完整 payload 一起保存在 SQLite。单一 runner 在 BEGIN IMMEDIATE 中 claim pending，将 state 变为 running；`recover_running` 将重启时无法证明终态的 running 标记 unknown，**不会重新排队**。守护进程的本地文件锁只在约定的本地 volume/单 runner 范围内有效，不能据此推断多主安全性。

取消至少要区分三个时间点：

- 先 cancel、后 submit：为该身份记录 canceled tombstone，后到的 submit 返回相同取消结果。
- 已受理但未 claim：pending 变 canceled，runner 不会获得该任务。
- 已 running：只持久化 cancel_requested，状态暂仍 running。实际 runner 观察该标记并负责等待或杀死子进程，再记录结果。已完成的结果不会因用户之后取消而被抹除。

[execution_runner.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/execution_runner.py) 从绑定输入复制固定脚本到临时目录，用 argv 调用 Python、隔离继承环境、关闭 stdin，合并 stdout/stderr 到本地输出文件；poll 检测退出，必要时 kill 并 wait。固定 AST 契约只接受简单算术程序；这是为什么它不需要在本实验中允许任意子进程树。对于允许任意命令的执行器，单独 kill 父进程不能证明所有子进程都停止，应设计受控进程组或容器/cgroup 生命周期、资源上限和终态核对。即使所有进程停止，已发生的文件、数据库或网络写入也不会自动撤销。

本轮运行：

```bash
python3 -m unittest discover -s reference -p 'test_execution_runner.py' -v
```

6 项通过。其中实际固定测试坏版本退出 1（FAIL add(2, 3)），修复版本 2 退出 0 并得到 4/4 passed；重复受理返回相同执行 ID、版本变更被拒绝。运行中的取消回归测试是在 Journal claim 之后、子进程启动前注入标记；time_limit 测试用零预算走 timeout 分支，不表示验证了生产环境下任意进程树的停止时延。真实报告需要同时核验 version、sha256 和 suite，见[上一章](./workspace-versions.md)。

## 4. 为什么日志游标应该是字节偏移？

参考 runner 保存合并且有界的累计文本（`Journal.log` 更新 log 列），不具备真正的 append-only 日志流。它把字节读入后解码并截断；单独分段解码可能损坏跨段多字节字符，且截断展示不能替代存储层的硬性字节配额。其输出文件仍可能增长，不能用 max_log 推断真实磁盘占用上限。

如果实现面向生产的可恢复流，应为每条不可变 stream 分别定义：

```text
cursor = 下一段尚未消费的字节位置
chunk  = (execution_id, stream_id, offset, bytes)
exit   = (execution_id, result, final_offset_by_stream, truncated?)
```

设一个流的前 8 字节是 UTF-8 的 `A修复\n`。收到 [0,2) 后，消费到 2；此时收到 [4,8)，中间缺 [2,4)，不能将 cursor 推到 8。若随后收到 exit(final_offset=8)，则进程终态已知但日志仍未完整。重新获取 [0,4) 时，前两字节是重复，应校验重叠内容，并仅扩充 [2,4)；再消费 [4,8) 才完整。

![字节游标与提前终态](/diagrams/v3-log-cursor.svg)

图 5-5：下一待消费位置只在连续字节补齐后推进，收到 exit 不能跨过缺口。[查看原图](/diagrams/v3-log-cursor.svg)。

下面的本地实验不启动远端进程，而是故意向有界消费者提供乱序、重叠、提前终态的合成帧：

```bash
python3 reference/v3_log_cursor.py
python3 -m unittest discover -s reference -p 'test_v3_log_cursor.py' -v
```

```text
advanced 2
need_replay 2
exit received; complete: False
advanced 4
advanced 8
complete: True text: A修复
```

2 项回归通过（重叠内容冲突、错误 terminal offset 以及越界帧均拒绝）。核心实现 [v3_log_cursor.py](https://github.com/helloimcx/agent-infrastructure-book/blob/500735eac477c029c3c28b2e0ee988e8fc306c5b/reference/v3_log_cursor.py) 只保留一个有界前缀：

```python
if offset > self.offset:
    return "need_replay"
overlap = min(len(data), self.offset - offset)
if self.data[offset:offset + overlap] != data[:overlap]:
    raise ValueError("conflicting replay")
self.data.extend(data[overlap:])
```

这个节选省略了消息类型、终态、上限、完全重复等检查。对于多 GB 输出，不能把整个日志前缀存入每个客户端内存；常见选择是服务端顺序存储不可变分段，提供 offset 范围查询/摘要或转存 Artifact，客户端持久化已消费游标并用增量 UTF-8 解码器显示文本。若保留期已经回收需要的区间，明确返回 gap（earliest_available、请求 cursor、丢弃范围），而不是从新位置静默开始。进程退出应在 drain 输出且建立 final offset 后发布完整日志承诺，或者明确声明中途截断。HTTP/SSE Run 事件的序号及 cursor（见[事件流](../03-agent-runtime/event-stream.md)）与 stdout 的 byte offset 是不同命名空间。

背压的另一面是不能让一个断网观察者阻塞整个执行。假设命令产生 4 MiB/s，传输队列只消费 1 MiB/s，32 MiB 缓冲将在约 10.7 秒装满（不考虑抖动）。等它无限增长会耗尽内存；直接阻塞 pipe 则可能把慢客户端传导给业务进程。服务端应将 socket 与抓取/落盘分离，限制并发、磁盘字节和保留策略。可选择中止生成超量日志的命令、明确丢弃并记录缺口、转存受授权的大文件。对于审计必须完整的任务，丢弃不可接受；应停止或拒绝在容量不足时启动。

## 5. 批执行与 PTY 不能共享重试语义

批执行适合受信程序与结构化 argv、cwd、环境白名单、timeout、资源预算，不通过拼接 shell 字符串再次解释参数。交互终端本质是伪终端的 master/slave 接口（[Linux pty(7)](https://www.man7.org/linux/man-pages/man7/pty.7.html)），终端驱动可能进行行缓冲、回显、控制字符处理；远端收到 Ctrl-C 是终端语义，不保证恢复或取消此前所有效果。ANSI 控制码和输出通常是合并终端字节流，不可当 HTML 插入浏览器。

PTY 输出重连可以用 offset，输入却不同：重发一次 Enter 可能执行两遍部署命令。如果执行与 ack 之间存在崩溃窗口，而远端 shell 无法按 input_id 去重，则不能承诺输入 exactly once。输入可分配序号并确认已接收，但「接收了键击」不等于「命令业务效果已完成」；确认丢失时优先查询当前终端、进程或应用真实状态，禁止盲目重放操作。

当前 reference 没有 PTY。将其移植到实际 SDK 前，需要对固定版本测试是否支持独立 terminal/execution identity、多个连接观察同一终端、输入授权、断网恢复以及生命周期语义。E2B 与 OpenSandbox 的控制面与执行面可作为[研究案例](../../projects/e2b.md)，不把上述建议契约冒充其 SDK 已支持的能力。

## 6. 练习：从恢复语义选协议

1. 修改合成日志测试，让 final_offset=8 后收到 [2,4) 的冲突重叠，解释为何不应只看最大 offset。
2. 在实际 HTTP Provider 的回归中改变 operation 的输入 digest 或复用其他资源的身份；解释哪些字段用于区分请求，哪些保证效果身份。
3. 对任意 shell 命令，若 provider 已 kill、SQLite 仍有 running 但进程树不可查询，应报告什么？如果用户允许重新执行，也必须创建什么新操作、验证哪些副作用？

下一章 [Artifact](./artifacts.md) 将把固定版本与执行报告变为可独立获取的交付；之后进入 [Cloud Agent](../06-cloud-agent/)，讨论多个租户、Worker、跨机资源与 admission。

资料（2026-12-29 查阅）：[Linux PTY 文档](https://www.man7.org/linux/man-pages/man7/pty.7.html)，固定源码基线 3a8cb5a。新增字节游标实验随 V3 分支发布。
