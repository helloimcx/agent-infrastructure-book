# 8.2 能力网关与模型网关：协议转换不是权限转换

> V3 正文：L1 互操作、身份与流式提交边界推导；L2 MCP 2025-11-25 / 2026-07-28 版本及 OpenAI API 官方文档（2026-12-29 复核）；L3 固定参考 Adapter、registry、broker 源码；L4 本机真实 loopback HTTP/SSE、工具批次和用量回归。未实现完整 MCP 或 Responses ↔ Chat Completions 互转。

R1 的推理服务返回「调用 analyze」，参数分两段到达。第一项调用已经凑齐合法 JSON，第二项参数仍在流中。此时上游连接突然断开。如果网关看到右花括号就让工具执行，第一项动作可能已经发生，但任务记录没有合法的完整 assistant 回复。重试整轮又可能把动作执行一遍。

模块边界不应由 API 路径决定，而应由**谁拥有事实、谁拥有授权、什么事件允许外部效果**决定。本章研究模型协议与能力协议在 Runtime 的两处接缝。

## 1. 两类网关与三个身份

![模型与能力网关](/diagrams/capability-gateways.svg)

图 8-1：Harness 消费归一化模型回复，产生工具意图。Model Gateway 按可信身份调用模型、记录用量；Tool Gateway 按当前资源授权执行意图。两者独立信任边界。[查看原图](/diagrams/capability-gateways.svg)。

假设 R1 在租户 T1 的 repo-A 下，模型提出 `create_pr(repo="repo-A",branch="fix")`。需要区分：

| 身份 | 所有者 | 用途 |
|---|---|---|
| 用户/工作负载 principal | 认证入口、授权服务 | 确定谁发起和当前允许哪些资源 |
| provider request/response/item/call ID | 模型协议 adapter | 关联流式分片、历史工具反馈、用量 |
| capability/operation/execution ID | 可信 Runtime、目标执行服务 | 确定哪个契约、哪次外部效果和执行实例 |

Model Gateway 不应允许模型选择上游账户、任意 URL 或凭证：路由由可信 profile 固定；模型可提出动作，但没有能力替用户签发授权。即使请求来自有效模型供应商，其输出仍只是待验证数据。Tool Gateway 有独立的 run/principal、resource scope、schema/version 及审批信息；能运行该模型不意味着能写目标仓库。

## 2. MCP 版本演进为什么改变接入方式

MCP 用 JSON-RPC 交换工具、资源、提示等能力，但它的“连接”语义经过明显变化。必须记录实际协议版本与传输，不靠 SDK 名称判断语义。

| 对照 | 2025-11-25（Legacy） | 2026-07-28（Modern） |
|---|---|---|
| 初始化 | initialize 握手及 initialized 通知 | 每请求声明协议版本、身份元数据、能力 |
| HTTP session | 服务器可以在初始化时分配 Session ID；已分配时客户端后续携带 | 核心请求自包含，不依赖此前初始化会话 |
| 能力获取 | 握手协商 capabilities，方法如 tools/list | 每请求元数据声明能力，可 server/discover；扩展双方显式支持 |
| 横向路由 | 若实现使用有状态 session，需相应路由/状态设计 | 核心协议不因 session 粘住实例；业务状态依然独立管理 |

依据 [2025-11-25 transports](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)、[2026-07-28 versioning](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning) 和 [2026-07-28 规范](https://modelcontextprotocol.io/specification/2026-07-28)；官方现行规范地址本轮已指向后者，而不是仅有之前的候选稿。部署中的实现仍可能使用旧版：应按相应版本测试，不要从“规范已发布”推断 SDK 已支持全部扩展。

接入流程（L1 平台设计）：

1. 由 operator 登记 server identity、连接方式、支持版本集合、provider namespace、授权方式和允许暴露的资源。
2. 按相应版本握手或每请求声明版本/能力，发现并归一化工具清单。扩展如 Tasks 明确双方都支持才启用；发现失败不能拿缓存当新权限。
3. 形成 capability manifest，绑定到 Run 及实际调用。调用时再核对当前服务端身份、版本/摘要、真实 principal、资源和授权状态。
4. 将结果、结构化产物、远端 task ID 映射回内部 Operation。网络错误、取消、工具错误和业务失败分别处理，未知效果继续对账而非重发业务动作。

对远程 HTTP 的 transport-level 授权，参考 [2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)。资源服务器验证 token 的适用受众、权限和期限等，是控制谁能访问该 MCP Server；同一租户内 repo-A 和 repo-B 可能仍需业务资源级授权。stdio 子进程的凭据与权限来源不同，不能机械复用 HTTP OAuth 假设。来自 resources/prompts/tools 的内容和 annotation 不应变成可信 Runtime 指令。

协议无状态也不代表业务无状态。若远端接受创建 PR 请求后连接断开，另一个实例处理重试时仍需原 operation/reconciliation 契约（参见[持久执行](../03-agent-runtime/durable-execution.md)）。Tasks 扩展的状态句柄也不能证明副作用 exactly-once。

## 3. Manifest 是版本快照，不是授权票据

```text
Capability {
  id=(server_identity, namespace, tool_name),
  protocol_version, input_schema_digest, output_contract,
  declared_effect, target_class, required_scope, timeout,
  idempotency_contract
}
RunBinding {tenant, principal, run_id, profile_version, manifest_digest}
Intent {call_id, capability_id, schema_digest, args_digest,
        resource_id, operation_id}
```

在发现时缓存 schema 能避免每步调用 tools/list；若 server A 和 B 都有 `search`，不能用裸名称路由。内部将 capability_id 与稳定 server identity 绑定，模型可见名由可信层独立映射。schema digest 是用于发现参数解释变化，不是远端实现未变的证明：即使 JSON Schema 一样，服务端实际动作也可能改变，需可信服务端版本/身份及部署流程保障。

从已有的[工具参数绑定](../02-agent-harness/tools.md)往前延伸：即使描述和参数类型没变化，权限撤回后该调用也需拒绝。发现时与执行时是不同时间点：

```text
t1 list: C1(schema v1) visible to T1
t2 user revokes write / tool server rolling upgrade to v2
t3 old model output refers C1(v1)
t4 gateway rechecks current policy + binding
   => deny on revocation, or re-bind/reapprove on relevant contract change
```

对有副作用的操作，批准必须绑定真实目标、参数摘要、版本及期限；一份对 v1 含义的批准不能用于 v2 新含义。授权判定点须与消费授权/创建 intent 有受控竞争语义；外部动作若已被接受，撤销不承诺逆转。实际授权与代理凭据的参考事务详见安全篇。

## 4. Model Gateway：先建内部契约，再映射外部事件

内部至少表达：消息角色与内容分段（文本/多模态）、工具请求及对应结果、stop/reason、provider metadata、可确认的 usage、错误或未完成状态。不要强行把一切压成字符串，丢掉 tool result 所对应的调用 ID，也不要在缺少 provider usage 时编造 0。

OpenAI [Function calling](https://developers.openai.com/api/docs/guides/function-calling) 与 [Chat API reference](https://developers.openai.com/api/reference/resources/chat) 中，两类接口有不同的分片身份。下面是本书自己的抽象映射，不是宣称任意厂商支持这些一一对应：

| 内部语义 | Chat Completions 形状 | Responses 形状 |
|---|---|---|
| 模型响应身份 | chunk.id | response.id（响应 envelope） |
| 分片定位 | choice.index + tool_calls[].index | output_index + item_id |
| 反馈关联 | tool_calls[].id → tool_call_id | function_call.call_id → function_call_output.call_id |
| 参数拼接 | function.arguments 增量 | function_call_arguments.delta，校核 done |
| 响应完成 | finish_reason 及约定传输终止 | 需按 response.completed/失败/未完成等事件和输出项状态处理 |
| 用量 | 非流式 usage 或额外 usage chunk | response 的 usage（实际是否可用按接口） |

index 是在某个 response 内的临时定位符，call_id 是反馈关联，Responses item_id 又有不同用途。因此适配器使用 (request attempt, response_id, choice/item index) 缓冲，形成完整调用后才生成/绑定内部 operation_id。若上游不支持某类 reasoning item 或多模态内容，选择明确拒绝、按声明允许的有损降级、或路由到支持它的 profile。不能伪造隐藏推理内容、把多路 choice 的碎片拼成一个助手回复，或在未知 finish 时声称完整。

## 5. 可提交边界：从真实 SSE 断连反例推导

![流式工具调用的缓冲及提交栅栏](/diagrams/v3-stream-commit.svg)

图 8-2：两个工具的参数交错到达。即使 JSON 都完整并收到 finish，如果约定的终止帧缺失，教学 adapter 仍拒绝回复；用量 receipt 独立处理。[查看原图](/diagrams/v3-stream-commit.svg)。

对一个受限 Chat Completions-shaped adapter，本书定义以下提交规则（协议转接的保守 contract，并非所有 API 都规定必须等同标记）：

```text
receive data frame → check response identity → append by choice/index
→ validate finish_reason → optionally settle confirmed usage
→ receive [DONE] → parse entire batch → return Reply
→ Harness validates ALL tool args → trusted Runtime binds durable intent
→ Tool Gateway executes under current authority
```

解析器不能凭字符串括号平衡确定 JSON 已传完：转义字符串内可能含括号，同时一个工具完整之后可能还有其它工具。对无帧序号、只有 delta 的协议，不应尝试把断线后新的 response 流直接黏到旧缓冲区；透传流的重放若没有稳定事件 ID 将无法区分重复与新的分片。

`examples/v3_model_stream.py` 在现有固定 [model_adapter.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/examples/model_adapter.py) 的基础上实现 StreamAdapter，复用请求消息、工具描述、endpoint/重定向约束；read_reply 只支持 single-choice、单行 data+空行帧、最多8个固定 analyze 工具、首片完整 name/ID、后续一致的身份，不支持音频、自定义工具、一般 SSE 语法或完整 Responses。用真实 HTTP response.readline 在明确边界读取 bytes，避免把一次 TCP/文件 read 当成完整 UTF-8 文字；总响应上限 1MiB。收集片段后统一 join 和严格 JSON 解析（拒绝重复键），在 [DONE] 之前不返回 Reply。

Harness 仍然负责整个 batch 的 schema 校验；本实验实际只执行人工定义的纯计算函数，**不具备生产持久意图库和实际授权网关**。Run/operation 的真实持久提交点见前篇。测试：

```bash
python3 -m unittest discover -s examples -p test_v3_model_stream.py -v
python3 -m unittest discover -s examples -p test_adapters.py -v
python3 -m unittest discover -s examples -p test_metered_agent.py -v
```

Darwin arm64 / Python 3.12.15，实际本机 loopback HTTP handler 每次写 7 字节并 flush（不宣称 OS TCP 分包仍保持 7 字节）。两个工具 c0、c1 字符串交错：

```text
c0: {"text":"你  →  好"}    =>  {"text":"你 好"}
c1: {"text":"a  →   b"}     =>  {"text":"a b"}
finish=tool_calls → usage → [DONE]
下一次请求: tool_call_id=c0, tool_call_id=c1
合成模型回复: done
```

正确路径实际执行两次纯计算（两份参数分别为「你 好」「a b」），第二次 HTTP 模型请求含对应 tool result。丢掉 [DONE]、保留完整 JSON/finish/usage 后实际服务器关闭连接，Harness 拒绝且函数调用数为0；在这个失败窗口已收到的 usage 回调仍为 r1 / 3+2=5 tokens（由 fixture 声明，不是实际模型计费）。完整流的第二个参数是整数而非字符串时，第一项也不执行。重复 JSON 键、不同 response ID/同 index 更换 call_id、重复 ID、错误 finish、超限/半帧和未知工具均拒绝。

这里没有真供应商 SSE、Responses 互转、真实 tokenizer/usage 账单、MCP SDK 或生产 transport 压测；`urllib` 的 timeout 不是全过程 deadline，因此实际平台还需独立的总时限和取消。UI 可以显示未提交的文本增量，但不能把这种可撤回显示当成已提交的助手消息或已执行操作。

## 6. 用量、流量与背压属于不同平面

收到有效 usage 和收到可用助手回复不是同一个事实。实际 OpenAI 的 stream_options.include_usage 可在终止前附送汇总 usage，如果连接提前中断，可能收不到该字段（官方 [Chat API reference](https://developers.openai.com/api/reference/resources/chat)）。平台应当在 request reservation 记录真实身份、profile、上限、状态，收到可信 usage 后结算；无 usage 或上游未确定结果保留未知与保守额度。已完成受理的推理可能被计费，不能只因没有任何用户可见 reply 就释放所有额度。

采用 Little 定律作一个**假设容量推导**：稳定到达 20 次 model stream/s，平均驻留 8s，则平均约160条并发流。若每条最多1MiB响应，最大缓冲净字节预算按 160 并发粗估约160MiB（尚不计 Python 对象、字符串副本、客户端队列；平均并发也不等于峰值上限）。需要并发准入、总/单分片体积限制、连接期限和每租户流量权重。对慢客户端的增量队列必须有界；可以断开观察连接并按内部 event cursor 重连，不要让 UI 卡顿占死模型连接或 Runtime lease。若背压导致网关因容量停止读取，尚未确认的推理成本和实际外部效果仍按账本处理。

固定参考 [llm_command_model.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/llm_command_model.py) 的非流式 transport 有请求上下文/响应大小上限，先调用 settle 后返回 finish_reason 与消息。参考 [model_proxy_client.py](https://github.com/helloimcx/agent-infrastructure-book/blob/3a8cb5a3122838edf04aa14056c16f4e01f70da6/reference/model_proxy_client.py) 将模型调用限于受理的 reservation：worker 仅向 broker 发送受控 claim 与 capability，不能任意提交 prompt/URL/key。本机实际重跑 adapter 6 项、MeteredStore 8 项：两轮非流式真实 HTTP 回报共 10 个 fixture tokens；缺 usage 时 unknown=1、只发起一次请求；上游 finish=length 仍保留已知5个 fixture tokens。另以 `PYTHONPATH=examples:reference python3 -m unittest discover -s reference -p test_model_proxy_contract.py -v` 实跑 2 项，捕获两次实际 HTTP 请求分别为 /identity/grant（固定 reservation claim）与 /model/complete（仅 capability），未发送合成 private-history 或供应商 key；该 server 为替身，不是 PostgreSQL broker 的授权撤销或真实上游调用。安全篇再检验执行授权边界。

## 7. 读者练习与兼容性门槛

1. 人为改写 parser，遇到可解析的第一项 JSON 就调用函数。注入无 [DONE] 的真实 HTTP 流，比较修复前的效果数与正常0。为何“仅第一项是读操作”也不保证先执行安全？
2. 给两个供应商同名工具定义不同 schema version，写出 namespace、profile 绑定、审批摘要与拒绝条件；若服务端升级时操作已在外部接受，如何对账而非重新调用？
3. 为 Responses 事件设计独立 assembler，明确 item_id 与 call_id、输出项 done 与响应 done 的区别，用符合固定协议版本的 fixture 检查 incomplete、failed、乱序、重复和反馈映射，而不是直接更名字段。
4. 设计 stream 无 usage 的 reservation 结算状态机，说明何时允许再次推理、何时暂停并等待对账。再用实际目标 SDK 的版本协商、认证失效、任务句柄查询与取消回归测试服务端扩展。

从协议输入得到可验证的意图是第一层边界，下一篇讨论[多 Agent 调度](../09-orchestration/scheduling.md)如何安排这些意图，安全篇讨论具体的执行授权。
