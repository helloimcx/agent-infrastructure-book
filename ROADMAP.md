# Roadmap

- [x] 12 篇章节框架与内容规范
- [x] 11 篇技术初稿、6 个研究条目及初始资料索引
- [x] VitePress 导航、浅色主题与 Pages 工作流文件
- [x] Runtime Pool 最小教学实验
- [x] 初始化远程 GitHub 仓库并完成首次 Pages 部署
- [x] 验证实际 VitePress 构建
- [ ] 生成依赖锁文件
- [x] 固定版本源码研究第一批：Pi Agent core、E2B placement 与 sandbox factory（限定范围）
- [x] 固定版本源码研究第二批：OpenSandbox 后端组合、CubeSandbox remote_status、LayerFS commit（限定范围）
- [x] 固定版本源码研究第三批：Pi SessionManager、E2B UFFD 接口和 dirty metadata、Cloudflare Fiber/Tasks 适配（限定范围）
- [ ] 深入 Pi 扩展、E2B fault Serve 与 envd、Cloudflare Tasks claim/wake；Fastlet、Cubelet/CubeShim、LayerFS Store 事务和底层对象
- [x] 固定版本源码研究第四批：Kubernetes Claim/WarmPool、OpenKruise pause、Substrate actor resume（限定范围）
- [ ] 控制面二期：Router、checkpoint driver、Substrate store/lease 与 snapshottracker
- [ ] 沙箱基准测试与跨节点恢复实验
- [ ] 结构化知识图谱与局部关系视图
- [ ] 定时研究工作流、PR 审查和月度书籍发布

- [x] 第二阶段：Agent Server、Durable Execution、Sandbox 生命周期、Always-on Agent 正文与故障注入实验（PR #1 已合并，CI 通过）

## 主书写作里程碑（优先于新增项目研究）

- [x] 序言与第一篇四章第一版正文
- [x] 第二篇 Agent Harness 连续正文：循环、上下文、工具、扩展与可测试性
- [x] 第三篇 Agent Runtime 连续正文：Server、调度、隔离、事件与恢复
- [x] 第四、五篇 Sandbox 与执行环境
- [x] 第六篇 Cloud Agent 参考设计正文（未实现完整产品）
- [x] 第七至十二篇第一版连续正文
- [x] 第二版第一批：Context Engineering、Tool System、Runtime Pool、事件重连、隔离原理与快照；SQLite 持久领取实验
- [x] 第二版第二批：Workspace 版本、远程执行、按需激活、事件投影、长期记忆、能力网关；最小本机 Agent Server 与 HTTP/SSE 测试
- [x] 第二版第三批：多 Agent 调度、能力授权、可观测性与可靠性成本；本机服务审批、取消、失败终态
- [x] 第二版第四批：Chat Completions HTTP 适配、独立 Worker CLI、E2B 固定命令 smoke（仅 HTTP fixture 与 SDK 替身测试）
- [x] 本机独立 Worker 子进程强制退出、接管及过期写入验证（注入时钟，纯计算）
- [x] Run API 接入远端执行账本、独立持久供应商替身及九项故障/HTTP 测试（不执行真实命令）
- [x] 单数据库不可变模型 Profile、请求级 Usage Ledger、累计请求准入与已报告 token 阈值（HTTP fixture 验证）
- [x] 可选 E2B 固定纯探测 Provider、Sandbox-local Journal 与 Run 集成（本机 supervisor 测试；未 live 验证）
- [ ] 通用远端命令、模型与 Sandbox 联合执行、多 Profile 调度、精确预算与人工用量核对、真实服务验证及跨节点故障演练
- [x] PostgreSQL Run/Event Store、独立 API/Worker、Compose 启动配置及真实数据库 CI 测试（纯计算参考服务）
- [x] 统一 PostgreSQL Profile、Usage Ledger、Operation Ledger、Checkpoint 与有限两轮模型/固定探测循环；默认 Compose 使用替身，真实 E2B 与模型可选入口尚待联网验证
- [x] 有界持久多轮 Harness、独立 Operation 账本、批次屏障与跨 Worker 接管；固定探测替身、独立 Compose 与 PostgreSQL CI 测试
- [x] Run 级事务型文本 Workspace、版本化读写/CAS、严格工具注册表、Python 语法检查及停放任务人工终止入口；独立 Compose、故障注入与 PostgreSQL CI 测试
- [x] 独立无网络容器执行固定 Python 算术测试：版本快照物化、真实失败到通过、SQLite 执行账本、取消/未知结果保护和 PostgreSQL CI
- [x] 有界多文件 Workspace manifest、独立真实组合测试、版本化固定产物回收、可选 E2B 固定 RPC/Chat Completions 入口（本机替身验证；未 live）
- [x] 单机 Sandbox 生命周期状态机、一次性资源租约与回收、本地内容寻址清单、显式更新与报告 head CAS、跨进程故障注入（固定套件；未接入 Agent Server、未验证真实云）
- [x] PostgreSQL Run 绑定 Sandbox Control Plane、异步资源意图与 claim fencing、独立 Control 副本、单机 Provider registry、可选 S3 CAS（SDK fixture；真实 PostgreSQL/Compose CI）
- [x] 独立网络 Provider 服务、角色凭据及身份绑定、HTTP/TLS 受控 manifest RPC、有限断线恢复、真实进程重启及 PostgreSQL/Compose 无共享执行卷实验
- [x] 多逻辑节点 Sandbox Scheduler：静态认证注册、PostgreSQL 容量准入、健康探测租约、固定资源路由及离线回收保护（独立网络与卷；不等于跨物理主机验证）
- [x] 独立 Docker Engine 命令 Provider：不可变镜像身份、每操作独立容器、受控 Python 命令、持久创建/启动意图、字节游标、真实容器 CI（未集成 PostgreSQL Run/Profile 或跨物理节点）
- [x] Unified Command Cluster：独立命令 Profile、认证镜像/容量与 Supervisor 健康探测、PostgreSQL Scheduler、Workspace 快照与命令 CAS、真实 Docker 测试及事务型日志/报告回收（scripted Harness，同一宿主机两节点）
- [x] LLM Command Cluster：用户显式导入项目、受限 Chat Completions HTTP 适配、持久用量准入与当前 unittest 回执驱动交付门禁（HTTP fixture，真实 Docker CI；非 live LLM）
- [x] Multi-tenant Cell：静态 tenant/user/project grants、Run 级授权和作用域幂等、不可变独立 Profile/Provider/CAS、事务型 outstanding 与累计模型请求配额（双 Cell PostgreSQL/Docker CI；应用层隔离）
- [x] Secure Artifact Cell：独立 PG 非所有者角色、共享制品 Catalog RLS、真实 MinIO 前缀 ACL、条件发布与摘要回读、短期 scope-bound 票据（专用双 Cell lab；静态凭据、非 STS）
- [x] Production Lifecycle 参考实现：持久发布/退役意图、票据保护窗口、独立 GC 身份、精确 key 回收与 tombstone、授权交付恢复为新 Run（真实 CI 结果以 workflow 为准；非 VM checkpoint）
- [x] Secret & Identity 参考实现：Cell 级 Model Broker、无供应商 key Worker、单次 reservation capability、代际撤销与审计、隔离 PG 角色（本地 HTTP fixture，非真实 workload attestation/STS/KMS；CI 结果以 workflow 为准）
- [x] Observability & Reconciliation 参考实现：Cell 级 metadata exporter、有限 Prometheus 标签、关联时间线、持久案件和证据 revision、人工终止模型不确定 Run 与仅查询原命令回执（CI 结果以 workflow 为准；非 OTLP/真实账单对账）
- [ ] 真实 LLM live 验证与细粒度数据库身份、Secret/STS/KMS 与制品生命周期、真实云供应商及对象存储验证、真实云 Sandbox 生命周期及 LLM live 验证、跨主机故障演练与人工核对后安全恢复；多 Profile 和租户隔离
- [ ] 完整实现 Agent Server 与真实 Sandbox 集成，开展集群故障实验
- [x] Stage 33：只读 Cell 元数据摘要与静默核查；隔离 PostgreSQL 冷逻辑恢复、负向事件序号校验 CI（结果以 workflow 为准；同集群、非 PITR、非生产自动放行）
- [x] Stage 34：独立 PostgreSQL 逻辑恢复、仅 Observer 新凭据及 ACL 核查；独立合成 ledger 物理备份与命名恢复点 PITR（实现与 CI 配置；执行结果以 workflow 为准）
- [x] Stage 35：恢复后的外部对账章节；只读合成证据比较、外部遗留操作与对象版本漂移负例（无网络；非真实外部恢复）
- [ ] 完整 Cell PITR、真实 CAS/S3 与 Provider 快照取证、跨主机凭证重建和放行演练
- [ ] 全书技术编辑与事实核查、版本发布

项目研究与技术雷达为上述写作提供证据，不替代正文。



## 正文深化与图解升级（2026-12-22）

在已有十二篇初稿和工程实验基础上，优先提高**主书的技术解释力**，不以新增篇幅或配图数量代替深度。以当前章节为基础逐篇改稿，保留原有导航、证据级别和可运行实验。

每个核心技术章节的验收：

- 从一个具体问题进入，解释关键对象、模块边界和调用链；区分概念、设计推演、源码事实和实验结果。
- 对复杂交互使用可离线呈现的矢量架构图、时序图、状态图；图中标出请求方向、身份、信任域或状态转移，正文解释图中决定性的细节。图在窄屏可缩放、中文标签清晰、深浅主题均可辨识。
- 至少给出与论点相关的实现入口、固定版本源代码或官方协议，并解释关键机制，不把项目索引、API 清单当作原理。
- 加入故障、竞争、隔离或成本等关键取舍；说明如何观察、压测和验证，区分演示、模型推演与真实环境证据。
- 链接第十二篇的对应实验；已有实验不足时明确未验证项，不以合成结果冒充真实环境。
- 保持章节间案例连续、术语一致；每次构建验证链接、SVG、章节导航及可读性。

优先顺序（各批独立 PR）：

| 批次 | 主线 | 深化重点 | 状态 |
|---|---|---|---|
| A | 3.2 Runtime Pool、Runtime 与 Sandbox 分离 | 组件/资源模型、租约与外部操作接管、调度容量、信任域与源码 | 首批正文和图示 |
| B | 第四、五篇 Sandbox 与执行环境 | syscall/虚拟化路径、启动/快照/恢复、Workspace 和命令流，结合固定项目源码与兼容性证据 | 待深化 |
| C | 第六篇 Cloud Agent 与第三篇其余章节 | 持久身份、异步事件、Run 与 Session、生命周期、端到端交互时序与故障恢复 | 待深化 |
| D | 第二、七篇 Harness 与 State/Memory | 模型协议、上下文投影、工具执行、记忆写入/查询/失效、评测与工程实验 | 待深化 |
| E | 第一、八至十一篇，以及第十二篇阅读衔接 | 系统全景、协议、编排、安全、成本与 SLO；将复杂工程参考串成可验证路径 | 待深化 |

以上是编辑与验证路线，不代表全书已完成技术深化或新增生产实验。第十二篇已有的参考系统继续保留，但新功能与新章节不能代替对已有核心概念的解释。
