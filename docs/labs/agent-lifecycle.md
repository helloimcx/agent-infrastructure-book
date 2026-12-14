# 实验：任务审批、取消与终态竞争

本实验扩展[最小 Agent Server](./agent-server.md)，仍只运行本机确定性文本计数。提交时可设置 require_approval=true；审批绑定 Run、approval_id 与不可修改的目标摘要。单用户演示 token 同时具有提交与审批权限，不是生产审批角色隔离，也没有审批有效期或外部动作级授权。

## HTTP 接口

启动方法与原实验一致。提交 JSON 为：

```json
{"goal":"repair the test","require_approval":true}
```

返回 waiting_approval 与 approval_id。在同一鉴权会话中调用 POST /runs/:id/approve，JSON 为：

```json
{"approval_id":"从提交响应复制","approve":true}
```

批准后进入 queued；拒绝进入 canceled。重复相同决定不再次写事件；取消后迟到的首次批准被拒绝。提交键还绑定是否要求审批。

POST /runs/:id/cancel 不需要 JSON 参数。queued 与 waiting_approval 可直接取消；running 进入 cancel_requested，阻止旧执行者写入完成结果，执行者观察到后确认 canceled。若执行者失联且租约到期，清理逻辑推进 canceled。这个策略仅适用于本实验无外部副作用的纯计算，不能据此声称远端命令已经停止。若完成事务先提交，取消不覆盖 succeeded。

SSE 在 succeeded、failed、canceled 时结束；客户端仍可按序号追赶历史。示例中的执行异常记录 failed，不暴露异常详情，也不盲目重试。

## 验证

```bash
python -m unittest discover -s examples -p 'test_agent_lifecycle.py' -v
```

八项测试覆盖审批门禁、拒绝、晚到批准、排队取消、运行取消、过期取消清理、失败终态和完成优先。测试直接使用实际 SQLite 存储与 Worker，不是分布式执行器验证。后续需加入真实审批权限与期限、执行取消确认、外部副作用核对和独立 Worker 部署。
