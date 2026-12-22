# Runtime 与 Sandbox 分离：跨信任域的工具执行

> 深化版 · 2026-12-22。以下是参考架构和安全、故障模型推演（L1），不是任何闭源 Agent 平台内部拓扑。官方案例与固定源码见文末（L2/L3）；本地参考工程仅验证其明确限定的协议与工作负载。

用户在手机给云端 Agent 发出修复仓库的指令：模型读取代码、改文件、启动测试、等待结果。如果模型本身运行在远端 Sandbox 里，一个租户上传的仓库脚本与模型密钥是否可能处于同一个信任域？如果 Agent Runtime 在集群里共享、Sandbox 由第三方提供，如何可靠取消、接管与接收执行结果？这两个问题决定了架构的信任边界与故障模型。

## 1. 两种部署边界

![运行时部署模式](/diagrams/runtime.svg)

图 3-4：内置式与分离式。共享 Runtime Pool 是后者的规模化变体，不能把逻辑 Worker 当作新的安全隔离边界。

| 维度 | Agent 内置于 Sandbox | Runtime 与 Sandbox 分离 |
|---|---|---|
| 适配 | 原有 CLI 与本地工具通常较易复用 | Harness 必须支持远程工具 |
| 可信状态 | 本地 Agent 进程状态可能与执行环境绑定 | 历史、Run、Checkpoint 放在可信 Runtime 侧 |
| 模型密钥 | 采用受控代理与短时授权；同信任域里的长期密钥不安全 | 模型调用默认不需要经过不可信 Sandbox |
| 进程与扩缩容 | 以完整 Agent 环境为资源单位 | Runtime、模型并发、Sandbox 分别扩缩 |
| 恢复 | 需要恢复 CLI 会话或机器状态 | 恢复任务与远端命令账本；远端环境仍可能丢失 |
| 工具兼容 | 原生 PTY、文件系统与扩展 | RPC 必须保留必要语义，避免漏掉流、取消、路径与权限 |

### 1.1 先分离信任，后决定服务进程数

假如你只做个人 Coding Agent，第三方 CLI 内置 Sandbox 是合理起点。但不要因为它能读取环境变量，就把整个模型账号的长期 API key 交给 Sandbox。可以在外部部署模型代理，向环境发放绑定 tenant/run/profile 的短期能力，并限制频率、金额和可访问模型；环境内凭证仍可能被该环境读到，所以应控制其权限与有效期。

若团队自研 Harness，优先评估分离式。逻辑 Worker 读 Session、请求 Model Gateway、验证工具意图和预算，在 Tool Gateway 受权后远程执行；Sandbox 内执行用户代码，不持有跨租户的模型访问能力。控制面也不应直接运行来自 Sandbox 的脚本。分离不是为了多几个微服务，而是让秘密、写入权和不可控代码具有可明确检查的边界。

![分离式架构：模型密钥与 Run 状态位于可信侧，Sandbox 只看受限命令与 Workspace](/diagrams/runtime-sandbox-trust.svg)

图 3-5：分离式参考数据路径。模型看到为任务构造的输入和经授权的工具结果，第三方执行面仍能看到被交给它的命令、文件或执行环境。模型代理、Sandbox 管理者、用户代码属于不同威胁主体；不能由分离推导出第三方永远看不到敏感数据。 [查看原图](/diagrams/runtime-sandbox-trust.svg)

## 2. RPC 不能只是远程 shell

一条可恢复的远端命令至少需要以下契约：

| 字段或方法 | 语义及约束 |
|---|---|
| operation_id | 对同一逻辑命令稳定，不随 Worker 接手改变 |
| resource_id / generation | 绑定明确 Sandbox 实例与代际；字符串 ID 不能单独代表授权 |
| workspace_ref、argv、cwd、digest | 固定输入版本与命令参数；重试须核对一致性 |
| deadline、lease/能力令牌 | 限定本次调用的时间与权限，不用 Agent 自报租户身份来授权 |
| execution_id、cursor | 唯一执行身份与增量日志读取位置，断流不要求重启命令 |
| query / cancel | 查询权威状态，取消是意图而非已经取消的证明 |
| exit_code、artifact_refs、receipt | 确切结果与产物版本，独立于客户端是否收到 |

```text
Run R1 / Attempt 2
  └── Tool intent O1 (workspace W@v7, digest H)
      └── Sandbox X / generation 4
          └── execution E1 (logs cursor 0..N, terminal receipt)
```

不要把上面四层身份混为一个 request_id。HTTP request ID 用于网络追踪，一次请求可能被重复发送；若 operation ID 又跟随 HTTP 重试生成，就无法安全对账。路径映射也必须绑定资源范围：用户请求的 cwd 不应允许跳出本次 Workspace，符号链接、并发改名和实际文件访问仍需要执行端的约束。文件读写和命令执行使用同一租户授权语义。

### 2.1 从执行到结果：真正会丢的是什么

| 步骤 | 持久事实 | 如果在这里断开 |
|---|---|---|
| Runtime 准备调用 O1 | intent + 参数摘要 | 查原意图，不能从模型输出猜测已执行 |
| Provider 接受请求 | execution_id 或可查询的接受记录 | 查询原 O1；若结果未知则停放 |
| Provider 执行完成 | 退出码、日志尾游标、产物摘要 | 读取已完成回执，不再次运行 |
| Runtime 提交结果 | 工具结果事件与 Checkpoint | 从新 Checkpoint 继续 |
| 客户端收到展示 | last_seq | 按游标重连，只重播展示事件 |

在网络超时后，执行器必须支持查询原操作或给出明确定义的未知结果。若供应商没有稳定操作 ID，也无法查询某个超时请求，就不能假设重新 POST 是安全的。对于外部不可撤销写入，未知状态应保留并人工或程序化对账。数据库 lease 可以阻止旧 Worker 写入自己的 Run，但远端必须独立验证授权与世代。详见[Runtime Pool 的接管时序](./pool.md#_4-lease-与-fencing-的区别)。

## 3. 生命周期拆分

Session 可存活数月，Worker lease 可能只有数十秒，Sandbox 则按任务或 Workspace 分配。假设一条远端测试命令需要十分钟，而当前 Agent 进程即将滚动升级：

- Runtime 先持久化等待条件、已发出的 operation ID、资源归属和 Workspace 版本，并释放执行权；Sandbox 保留。
- 新 Worker 在获得新的 Run lease 后查询原命令。如果仍在运行，恢复日志游标和等待状态；若已完成则消费回执。
- 若 Sandbox 已丢失且执行状态未知，不创建新环境直接重跑原操作。先确定是否具备可恢复 Workspace、原副作用证明和安全重试条件。

永久保存 Sandbox 会造成闲置资源堆积；激进销毁又可能导致异步操作、未下载制品或回执丢失。应分别维护 Run ledger、资源预约、资源状态与回收策略，并将孤儿环境纳入独立巡检，而不是让一个 Run 状态字段隐式代表全部资源。

## 4. 参考工程与落地路线

本书的[12.19 远端 Sandbox 服务](../12-hands-on/remote-sandbox-service.md)演示独立网络与 Provider 角色的受控 RPC；[远程执行章节](../05-execution-environment/remote-execution.md)讨论日志流与取消，[12.11 PostgreSQL 多 Worker](../12-hands-on/postgres-reference.md)验证任务接管与行锁。不要将几个独立实验当作已完成的生产系统。

如果现有产品已经使用第三方 CLI，建议按可验证边界逐步改造：

1. 先在独立环境运行 CLI，验证秘密代理、网络策略、清理及用户数据范围。
2. 抽出稳定的任务身份与事件日志，支持客户端重连与明确取消状态。
3. 对能够替换的工具建立统一契约，用断网、超时、重复命令和回执丢失验证原操作恢复。
4. 将可信 Harness 与工具执行分离后，才根据实际负载做 Runtime Pool、模型限额和 Sandbox Pool 的独立调度。

每一步都至少保留一个老路径的回归：例如取消命令后检查真实 Provider 状态，而不是只看 Runtime 的 canceled 标签。真实云供应商的兼容性、安全与延迟需要另作测试，不能由本地 HTTP fixture 推导。

## 来源与下一步

- [Cloudflare Sandbox](https://developers.cloudflare.com/agents/tools/sandbox/) 与 [E2B Runtime](https://github.com/e2b-dev/runtime)：官方项目入口；参见本书固定版本 [E2B 源码研究](../../projects/e2b.md)。不据此声称任何产品内部的共享 Worker 数量及调度算法。
- [Claude Managed Agents](../06-cloud-agent/claude-managed-agents.md)：对照 Agent Loop、会话状态与工具执行的公开部署边界。
- 结合 [3.2 Runtime Pool](./pool.md) 与 [4.1 Sandbox 隔离](../04-agent-sandbox/isolation.md)，进一步理解线程、进程、容器与 guest kernel 的边界。
