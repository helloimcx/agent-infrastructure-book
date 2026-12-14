# 实验：可运行的最小 Agent Server

本实验将前面的最小 Harness 和持久 Runtime Store 组合成实际 HTTP 服务。它是单用户、本机教学实现：使用 Python 标准库、SQLite 文件数据库和脚本化模型，不需要 API Key，不执行真实 shell，不提供外网部署能力。

![最小 Agent Server](/diagrams/agent-server-lab.svg)

## 1. 启动

在仓库根目录执行：

```bash
export AGENT_DEMO_TOKEN='local-demo-token'
python examples/agent_server.py --db agent-demo.db --port 8765
```

服务仅监听 127.0.0.1。示例 token 只是本机演示凭据，不应在真实部署中复用。请使用独立 demo 数据库，不与其他实验共用同一个文件。

另一个终端提交任务：

```bash
curl -s http://127.0.0.1:8765/runs \
  -H "Authorization: Bearer $AGENT_DEMO_TOKEN" \
  -H "Idempotency-Key: demo-1" \
  -H "Content-Type: application/json" \
  -d '{"goal":"repair the test"}'
```

从返回 JSON 复制 run_id，设置 RUN_ID 后查询：

```bash
curl -s "http://127.0.0.1:8765/runs/$RUN_ID" \
  -H "Authorization: Bearer $AGENT_DEMO_TOKEN"
curl -N "http://127.0.0.1:8765/runs/$RUN_ID/events" \
  -H "Authorization: Bearer $AGENT_DEMO_TOKEN" \
  -H "Last-Event-ID: 0"
```

任务的实际工具为确定性的文本单词计数，预期结果 words=3。它不是一个真实修代码的 Agent；目标是验证软件生命周期。相同 key 与 goal 返回原 Run；相同 key 不同 goal 返回 409。SSE 从持久序号追赶，终态或两秒窗口结束时关闭，客户端可以携带上次实际处理的 ID 再连接。原生浏览器 EventSource 无法直接设置任意 Authorization header，本实验使用 curl 或支持自定义请求头的客户端。

## 2. 代码与事务边界

AgentStore 复用 persistent_runtime.py 的 lease、epoch 与事件事务。在 submit_task 中请求键、输入、Run 与 queued 事件同事务提交；Worker 从独立连接领取，在 Harness 中调用纯计算工具，最后将结果、成功状态与 succeeded 事件同事务提交。纯计算可以在租约失效后安全重跑；旧 Worker 不得提交过期结果。

GET /runs/:id 查询真实持久状态，GET /runs/:id/events 轮询权威事件表并逐条 flush SSE，不依赖消息总线。事件内容仅记录类型、序号与世代，不记录模型原始输出或所有工具细节。

## 3. 验证

```bash
python -m unittest discover -s examples -p 'test_agent_server.py' -v
```

七项测试使用实际 loopback HTTP 服务与独立 SQLite 连接，验证任务提交及结果、请求去重和参数冲突、认证与输入边界、SSE 游标重连、到期接管和旧 Worker 拒绝、结果与终态事务回滚。

## 4. 尚未具备的能力

新增[生命周期实验](./agent-lifecycle.md)，支持提交前审批、取消及失败终态。默认脚本化模式不调用真实 LLM；可选 [Chat Adapter 与独立 Worker](./adapters.md) 已增加。Run 尚不支持远程 Sandbox、任意代码执行、完整 Session、外部动作级审批、跨租户授权、外部副作用账本、定时唤醒、自动续租或高可用。Worker 只执行有界纯计算，固定 TTL 不适用于任意长任务。异常或进程退出依赖租约过期后接管；普通执行异常现在进入 failed，但不包含通用重试预算或数据库故障恢复。HTTP 服务为本机教学使用，没有生产级 TLS、限流、连接池和完整错误映射。不可直接暴露到互联网。

已新增独立 Worker 与模型 HTTP 适配；下一步接入远端 Executor、独立 operation ledger，并迁移至 PostgreSQL。参见[Runtime Pool](../handbook/03-agent-runtime/pool.md)、[事件流](../handbook/03-agent-runtime/event-stream.md)与[能力网关](../handbook/08-capabilities-and-protocols/gateways.md)。
