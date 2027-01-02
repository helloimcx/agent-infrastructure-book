# 研究资料库

每条资料应对应可验证的技术问题，记录官方来源、访问日期、版本和证据等级。以下是初始研究阅读路线，不是论文综述。

| 一手资料 | 研究问题 |
|---|---|
| [Temporal Durable Execution](https://docs.temporal.io/durable-execution) | 历史重放、外部副作用与恢复边界 |
| [Firecracker Design](https://github.com/firecracker-microvm/firecracker/blob/main/docs/design.md) | MicroVM 组件与安全边界 |
| [OpenSandbox Architecture](https://github.com/opensandbox-group/OpenSandbox/blob/main/docs/architecture/index.md) | 控制面与数据面 |
| [Cloudflare Agents Runtime](https://developers.cloudflare.com/agents/runtime/) | 有状态 Agent 运行机制 |
| [LayerFS Concepts](https://github.com/Ephemeral-AI-Lab/layerfs/blob/main/docs/general/concepts.md) | 分支工作区与文件状态 |

访问日期：2026-12-13。链接指向持续演进的文档，正式源码分析时需固定版本。

## 业界演讲

- [The prompting playbook](https://www.youtube.com/watch?v=G2B0YWuJUgI)（Claude，2026-05-22；2026-12-20 查阅）：Prompt 迁移回归、工具能力边界及 Generate–Evaluate–Repair。见[案例分析与证据限制](../handbook/02-agent-harness/prompting-playbook.md)。


## 多智能体行为研究

- [A Sonnet for Another Machine](https://openai.com/index/surprising-agent-behavior-in-eim1/)（OpenAI，2026-12-23 发布，2027-01-02 查阅）。见 [9.7 EIM-1 案例与本地重放实验](../handbook/09-orchestration/eim1.md)。
