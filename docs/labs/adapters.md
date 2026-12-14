# 实验：独立 Worker、模型 HTTP 与 E2B Smoke

## 1. 独立进程

使用 Python 3.10+ 标准库，在仓库根目录启动两个终端：

```bash
# terminal 1: API only, no model credentials
export AGENT_DEMO_TOKEN='local-demo-token'
python examples/agent_server.py --api-only --db agent-demo.db
```

```bash
# terminal 2: deterministic worker
python examples/agent_worker.py --db agent-demo.db
```

使用 [Agent Server 实验](./agent-server.md) 的 curl 提交并查询任务。停止 Worker 时 API 仍可接受任务；重启后可领取待处理任务。测试在同一台机器进行，不在网络文件系统共享 SQLite。

## 2. 接入真实模型（可选，会产生模型费用）

为真实模型使用新的数据库，例如 model-demo.db。API 终端以 --api-only --db model-demo.db 启动，不运行默认脚本化 Worker。仅在 Worker 终端配置以下变量：

```bash
export AGENT_MODEL_BASE_URL='https://your-provider.example/v1'
export AGENT_MODEL_NAME='your-model-name'
# 从安全的秘密管理器或终端注入 AGENT_MODEL_API_KEY
python examples/agent_worker.py --db model-demo.db --model-mode chat
```

Base URL 是 API 根路径，不包含 /chat/completions；示例域名和模型名必须替换。提供的供应商应支持非流式 Chat Completions 与 function tools、max_tokens。本示例将用户目标发送给你指定的供应商，不要提交敏感文件或秘密。只允许 analyze 纯计算工具；最终文本不代表实际代码已修改。取消不保证已经发出的模型请求立即停止或免除费用。

## 3. E2B 远端执行（独立手动实验）

在独立虚拟环境安装官方 e2b SDK，记录实际安装版本：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install e2b
python -m pip show e2b
# 安全注入 E2B_API_KEY 后，明确允许创建计费环境
python examples/sandbox_adapter.py --live
```

期望输出包含 sandbox ID、sandbox-ok 与 exit code 0。脚本创建短生命周期环境、执行固定 printf 并尝试销毁；若创建响应丢失或销毁失败，需在供应商控制台核对实例。SDK 未锁版本，本仓库没有实际供应商凭据，未执行此 live 测试，也不声称支持所有版本或自托管 E2B 兼容服务。

## 4. 自动化测试

```bash
python -m unittest discover -s examples -p 'test_adapters.py' -v
```

四项模型测试使用实际本机 HTTP，验证完整工具轮次、tool_call_id、截断、未知工具和不安全 URL；两项 SDK 替身测试检查正常与异常时 cleanup。真实模型、远端沙箱与独立进程灾备仍需手动验证。参见[工程实践正文](../handbook/12-hands-on/adapters.md)。

## 5. 独立进程故障接管

运行：

```bash
python -m unittest discover -s examples -p 'test_worker_process_recovery.py' -v
```

这组测试真正启动 Python 子进程，而非仅在同一进程创建第二个连接。首先让旧进程将 lease 和进展事件提交到 SQLite，再强制终止；替换进程重新打开同一文件，领取新的 epoch，恢复纯计算任务并提交结果。第二项测试保留旧进程，待新进程完成后让旧进程尝试写入，验证 fencing 拒绝。第三项直接启动 agent_worker.py，验证 CLI 可独立消费此前持久接受的任务。

租约时间通过注入时钟从 100 推进到 110，避免依赖真实等待；进程退出和重启是真实 OS 子进程行为。验收检查最终结果、epoch=2、事件连续性与过期写入拒绝。它不等于主机断电、跨节点数据库故障或外部工具恢复演练；外部模型请求可能收费且无法由 fencing 撤回，本组测试不发起真实供应商调用。
