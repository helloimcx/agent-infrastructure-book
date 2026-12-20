# Agent Infrastructure Book

《Agent 基础设施：原理、架构与工程实践》——面向 Cloud Agent、Harness、Runtime、Sandbox 的持续演进技术电子书。

- [电子书目录](docs/handbook/index.md)
- [项目研究](docs/projects/index.md)
- [架构模式](docs/architecture/index.md)
- [研究资料](docs/research/index.md)
- [实验室](docs/labs/index.md)
- [技术雷达](docs/radar/index.md)
- [术语表](docs/glossary/index.md)

## 本地运行

需要 Node.js 20+、npm、Python 3。

```bash
npm install
npm run docs:dev
npm run check
python -m unittest discover -s examples -v
npm run docs:build
```

## GitHub Pages

创建 GitHub 仓库后，将本目录推送到 main。Settings → Pages → Build and deployment → Source 选择 GitHub Actions，再运行 Documentation CI and Pages。工作流自动设置仓库子路径。依赖锁文件应在首次联网安装后提交，后续将 CI 改为 npm ci。

## 初版状态

12 篇目录、11 篇正文初稿、6 个文档级项目研究条目、3 张 SVG 架构图、1 个可运行的教学实验。未完成章节仅在研究提纲中标示。源码审计、基准测试、知识图谱 UI 和定期资讯采集暂未实现。

维护规则见 [AGENTS.md](AGENTS.md)、[CONTRIBUTING.md](CONTRIBUTING.md) 与 [ROADMAP.md](ROADMAP.md)。

## 主书进度

十二篇第一版正文均已写成，见[电子书目录](docs/handbook/index.md)。目前仍属于第一版教学稿，真实集群实验和生产参考实现尚待补齐。项目研究作为正文的证据与延伸阅读。

### PostgreSQL 参考工程

[第 12.11 章](docs/handbook/12-hands-on/postgres-reference.md)介绍 `reference/compose.yaml`、独立 API 与多个 Worker、真实 PostgreSQL 行锁和事务测试。默认只在宿主 loopback 暴露 API，仅运行纯计算，非生产多租户服务。

[第 12.12 章](docs/handbook/12-hands-on/unified-agent.md)将模型、用量与远端操作账本统一到 PostgreSQL，提供 `reference/compose.unified.yaml` 的独立双 Worker 部署。默认模型与 Provider 均为替身，仅执行固定探测；可选真实供应商尚未联网实测。

### 最新参考工程与恢复边界

[12.24 多租户 Cell](docs/handbook/12-hands-on/multi-tenant-command-agent.md)、[12.25 安全制品](docs/handbook/12-hands-on/secure-artifact-infrastructure.md)、[12.26 生命周期](docs/handbook/12-hands-on/production-lifecycle.md)、[12.27 密钥与身份](docs/handbook/12-hands-on/secret-identity-infrastructure.md)、[12.28 可观测性与对账](docs/handbook/12-hands-on/observability-reconciliation.md)、[12.29 灾备与恢复验收](docs/handbook/12-hands-on/recovery-readiness.md) 逐步建立了多租户 PostgreSQL、真实 Docker、MinIO 与隔离恢复的参考实验。具体证据以对应 CI 结果为准。真实云、真实 LLM 计费、跨物理主机及生产安全验收未完成。元数据核查不能替代外部效果对账或自动授权恢复。
