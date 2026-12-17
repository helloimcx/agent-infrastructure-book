# 12.21 Production-oriented Sandbox Provider：受控命令与容器回收

上一章验证了多节点资源调度与固定路由，但每个 Provider 仍以一组固定测试解释器和共享 spool 为执行边界。真实项目需要执行 Python 测试等可能包含任意用户代码的命令。不能把 AST 检查当成安全沙箱，也不能让模型给出 Docker CLI 参数。本章新增独立的 Docker Engine 命令 Provider 实验（project-command-v1），不修改既有固定套件的 contract。

## 把特权管理与不可信代码分开

```mermaid
flowchart LR
    W[Runtime / client] -->|认证 RPC| P[Host Provider API]
    C[Control client] -->|资源生命周期| P
    P --> J[(命令账本 SQLite)]
    S[独立 Host Supervisor] --> J
    S -->|本地 Unix socket| D[Docker Engine]
    D --> A[操作容器 A]
    D --> B[操作容器 B]
    A --- IA[只读 snapshot A]
    B --- IB[只读 snapshot B]
```

本实验的 Provider 和 Supervisor 由受信任的宿主机操作者启动，对本地 Docker Unix socket 具有管理权限。这是高权限控制面；不要将 Docker socket 暴露给 Agent、Runtime 或不可信容器，也不要把该服务直接公开在互联网。普通容器并不等于强多租户安全边界；共享 Linux 内核的风险仍在，生产可根据威胁模型选择额外的沙箱运行时、独立主机或 VM。

控制角色只执行 create/destroy，worker 角色执行 submit/lookup/cancel。每个资源绑定唯一 Run 和持久 identity，lifecycle epoch 与 run epoch 独立防止旧持有者。API 和 Supervisor 不向执行容器传递数据库、模型、Provider 或对象存储凭据。真实命令使用可信本地镜像的不可变 image ID；Registry 固定该 ID 与容量。构建示例使用 Python 3.12 slim 标签，未固定基础镜像 digest，生产应固定并审核镜像来源。

## 允许的命令与文件边界

| 命令 | 实际行为 | 受控范围 |
|---|---|---|
| python-check | 对快照中的 Python 文件进行 AST 解析 | 不执行文件内容 |
| python-unittest | 在独立容器运行 unittest discovery | 执行项目测试与其导入的代码 |

请求绑定 command、timeout（1 至 30 秒）、manifest_id、有版本与摘要的有序文件列表，以及整个请求的 digest。复用前章的文本文件数量、字节数、路径、碰撞和内容摘要校验。没有 shell 字符串、用户自定义 image、环境变量、宿主路径、Docker 参数或网络选项。每次操作构建只读输入目录，创建一个独立容器；同一 Run 下一次命令使用新容器，不复用可变的文件系统。结果不会自动导入 Workspace，上一章 PostgreSQL 账本仍是 Workspace 的权威来源。

容器以 UID/GID 10001 运行，显式无网络、只读 rootfs、丢弃 capabilities、no-new-privileges、限制进程数、CPU、内存和 swap、有限 tmpfs、禁用自动重启，且只绑定该操作的只读输入。这是 Docker 真实配置而非安全证明。此处不覆盖内核逃逸、侧信道、容器镜像供应链及宿主机权限失陷。

## 先写意图，后调用 Docker

Docker 启动调用成功但客户端断开时，简单重试 docker run 会创建第二个容器；对已退出容器再次 docker start 也可能重新执行。命令 Provider 将创建和启动拆成两个不同的持久状态，容器名称由 Provider registry identity 与 execution_id 派生，实际容器 ID、image ID 和不可变标签共同核对。

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> creating: 提交 create 意图
    creating --> created: 确认原容器 ID
    created --> starting: 提交 start 意图
    starting --> running: inspect running
    starting --> completed: inspect exited
    running --> completed: 真实退出
    running --> canceled: 请求取消并确认退出
    running --> timed_out: 到期停止并确认退出
    pending --> canceled: 未派发即可取消
    created --> canceled: 未启动即可取消
    creating --> unknown: 无法确认原容器
    starting --> unknown: 无法确认是否启动
    running --> unknown: 容器丢失或身份不符
```

- **创建前**：账本先持久化 operation_id、digest、execution_id 与快照；同一 operation_id 和不同输入发生冲突。
- **创建后响应丢失**：按原名称查询，核对资源及执行标签、镜像 ID，记录原容器 ID。若确认不了存在性，进入 unknown，不重新 create。
- **启动后响应丢失**：按原容器 ID 查询 running/exited。若仍显示 created，无法证明此前启动请求不会迟到，保守地置为 unknown，不再次 start。
- **Supervisor 被杀**：容器不依赖 Supervisor 的进程句柄；新 Supervisor 持有本地文件锁，再按持久记录 query，继续观察日志与退出状态。
- **取消与超时**：持久记录 stop_reason，向已绑定容器发送 kill，直到 inspect 显示退出才确认 canceled 或 timed_out。设置了 stop intent 后观察到退出，不证明 kill 是退出的唯一原因；exit_code 与 OOM 标志仍保留。没有 OS 级自主期限，本实验依赖 Supervisor 在线或恢复后执行停止；失联期间容器可能继续运行。

容器缺失、身份替换、创建或启动结果不明时，unknown 保留资源容量并禁止下一条命令及自动销毁。这里不提供随意清除 unknown 的运维入口，更不保证任意外部副作用 exactly-once。每个资源最多 8 条命令，且最多一条未决操作；容量直到销毁确认后释放。已完成/已取消/已超时的容器保留至 destroy，按原 ID 校验并移除，不能仅凭关闭客户端或 Run 终态回收。

## 实时输出不是进程句柄

lookup 返回 execution_id、state、container_id、exit_code、OOM 与有界日志前缀。客户端 CommandRemoteDriver.read_output 以字节游标读取新增内容，再携带 execution_id 与 next_offset 续读。不需要在 Runtime 保持执行进程句柄，断线后也不会重启命令。

日志从 Docker logs 轮询，最多保留 8192 bytes（以 Base64 传输）；若观察到截断或前缀改变，冻结已确认前缀并显式标记 log_truncated。不声称获得完整日志或每个 stdout/stderr 字节的绝对顺序：Docker 日志轮转、进程崩溃和首次观测延迟可能丢失早期输出。生产需要具备明确字节序列、持久日志分片和保留策略的日志系统。此处 HTTP cursor 不是 SSE 推送，也不是低延迟保证。

## 可运行实验（Linux、本地 Docker Engine）

在可信的隔离实验主机执行，不需要外部模型 API Key。Docker daemon 必须可访问，执行测试会实际创建容器：

```bash
docker build -t agent-command-lab -f reference/Dockerfile.command .
export AGENT_COMMAND_IMAGE_ID=$(docker image inspect --format '{{.Id}}' agent-command-lab)
python -m unittest discover -s reference -p 'test_command_registry.py' -v
python -m unittest discover -s reference -p 'test_docker_commands.py' -v
```

手动启动时，在三个终端分别执行 init、supervisor、server（实验 HTTP 仅允许 loopback；独立主机必须使用 TLS 与角色凭据）。同一 root、image ID、capacity 在所有进程中要一致。

```bash
python reference/command_service.py --role init --root /tmp/agent-command-lab --image "$AGENT_COMMAND_IMAGE_ID"
python reference/command_service.py --role supervisor --root /tmp/agent-command-lab --image "$AGENT_COMMAND_IMAGE_ID"
# 在 server 进程的环境中设置互不相同的控制、worker 令牌
python reference/command_service.py --role server --root /tmp/agent-command-lab --image "$AGENT_COMMAND_IMAGE_ID" --allow-insecure-http
```

测试包含协议/路径拒绝、并发准入、创建和启动丢响应注入、未知状态保留、旧 epoch 拦截、取消与日志游标。Docker CI 使用真实容器验证 UID、只读输入、无网络、资源限制、两 Run 的不同容器与输入、语法检查不执行源码、取消和超时、强制杀死 Supervisor 后恢复同一容器与日志游标。容器移除按原 ID 确认，测试仅清理自己的 registry 标签。

## 工程边界与下一步

这是可信主机上的单机 Docker Provider 参考实现，非生产级多租户平台。新命令契约目前独立于前章 scripted Project Harness 和 PostgreSQL Scheduler；后续需加入不可变 command Profile、Workspace snapshot/操作账本适配、按资源节点路由、允许的产物导入与授权、日志分片，以及真实外部 Provider 的生命周期与执行查询验证。未验证跨机器、E2B/OpenSandbox、真实 LLM 或云对象存储。集群容量、凭证代理、长时故障和 tenant 隔离必须另行实验。

[12.20 Multi-node Sandbox Scheduler](./multi-node-scheduler.md) · [第十二篇目录](./)
