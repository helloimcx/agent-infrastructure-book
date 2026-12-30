# Agent Infrastructure Book

《Agent 基础设施：原理、架构与工程实践》——面向 Cloud Agent、Harness、Runtime、Sandbox 的持续演进技术电子书。

- [电子书目录](docs/handbook/index.md)
- [项目研究](docs/projects/index.md)
- [架构模式](docs/architecture/index.md)
- [研究资料](docs/research/index.md)
- [实验室](docs/labs/index.md)
- [技术雷达](docs/radar/index.md)
- [术语表](docs/glossary/index.md)

## Quickstart

推荐 **Node.js 22 + npm、Python 3.12**（与文档 CI 一致）。先运行这条本地路线：不需要 Docker、云服务或 API Key。Python 3.9 无法运行全部示例。

```bash
node --version
python3.12 --version
npm install
npm run check
python3.12 -m unittest discover -s examples -v
npm run docs:build
```

应看到 Markdown／链接／SVG 检查通过、示例测试输出 `OK`，以及静态站点构建成功。运行 `npm run docs:dev` 可预览书稿，以终端显示的地址为准。Docker、PostgreSQL 和外部供应商按各实验的前置条件另行准备。

## 从哪里读

- 想理解组件边界：从 [Harness、Runtime 与 Sandbox](docs/handbook/01-fundamentals/boundaries.md) 开始。
- 想在本机动手：走[V3 综合实战六站](docs/handbook/12-hands-on/v3-walkthrough.md)，明确实际身份传递和独立实验，第一站不要求云账号。
- 想做技术选型：从[项目研究](docs/projects/index.md)进入，各页区分官方资料、源码和实验记录。

主书按 [V3 六篇](docs/handbook/index.md)组织：Harness、Runtime、Sandbox、Cloud Agent、Memory & Security、Production；原十二篇的 URL、参考工程编号、案例和实验仍保留。核心章节及本机复验已重构，独立技术审读与集成门禁见 [V3 计划](V3-PLAN.md)。通过本地或 CI 验证的参考工程不等于已完成生产验证，证据边界见各章。维护规则见 [AGENTS.md](AGENTS.md)、[CONTRIBUTING.md](CONTRIBUTING.md) 与 [ROADMAP.md](ROADMAP.md)。

## GitHub Pages

项目通过 GitHub Actions 构建并发布书稿。另行部署时，在仓库 Settings → Pages → Build and deployment 中选择 GitHub Actions；工作流会设置仓库子路径。

### PostgreSQL 参考工程

[第 12.11 章](docs/handbook/12-hands-on/postgres-reference.md)介绍 `reference/compose.yaml`、独立 API 与多个 Worker、真实 PostgreSQL 行锁和事务测试。默认只在宿主 loopback 暴露 API，仅运行纯计算，非生产多租户服务。

[第 12.12 章](docs/handbook/12-hands-on/unified-agent.md)将模型、用量与远端操作账本统一到 PostgreSQL，提供 `reference/compose.unified.yaml` 的独立双 Worker 部署。默认模型与 Provider 均为替身，仅执行固定探测；可选真实供应商尚未联网实测。

### 最新参考工程与恢复边界

[12.24 多租户 Cell](docs/handbook/12-hands-on/multi-tenant-command-agent.md)、[12.25 安全制品](docs/handbook/12-hands-on/secure-artifact-infrastructure.md)、[12.26 生命周期](docs/handbook/12-hands-on/production-lifecycle.md)、[12.27 密钥与身份](docs/handbook/12-hands-on/secret-identity-infrastructure.md)、[12.28 可观测性与对账](docs/handbook/12-hands-on/observability-reconciliation.md)、[12.29 灾备与恢复验收](docs/handbook/12-hands-on/recovery-readiness.md)、[12.30 独立集群恢复与 PITR](docs/handbook/12-hands-on/postgres-disaster-recovery.md) 逐步建立了多租户 PostgreSQL、真实 Docker、MinIO 与隔离恢复的参考实验。具体证据以对应 CI 结果为准。真实云、真实 LLM 计费、跨物理主机及生产安全验收未完成。元数据核查不能替代外部效果对账或自动授权恢复。
