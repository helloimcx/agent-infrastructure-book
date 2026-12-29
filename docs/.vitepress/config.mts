import { defineConfig } from "vitepress"
export default defineConfig({
  base: process.env.PAGES_BASE || "/",
  "title": "Agent Infrastructure",
  "description": "Agent 基础设施：原理、架构与工程实践",
  "lang": "zh-CN",
  "appearance": false,
  "lastUpdated": true,
  "themeConfig": {
    "nav": [
      {
        "text": "电子书",
        "link": "/handbook/"
      },
      {
        "text": "项目",
        "link": "/projects/"
      },
      {
        "text": "架构",
        "link": "/architecture/"
      },
      {
        "text": "研究",
        "link": "/research/"
      },
      {
        "text": "实验室",
        "link": "/labs/"
      },
      {
        "text": "雷达",
        "link": "/radar/"
      }
    ],
    "sidebar": {
      "/handbook/": [
        {
          "text": "第一篇 · 基础与演进",
          "collapsed": false,
          "items": [
            {
              "text": "序言",
              "link": "/handbook/preface"
            },
            {
              "text": "本篇目录",
              "link": "/handbook/01-fundamentals/"
            },
            {
              "text": "1.1 为什么需要 Agent 基础设施",
              "link": "/handbook/01-fundamentals/overview"
            },
            {
              "text": "1.2 Harness、Runtime 与 Sandbox",
              "link": "/handbook/01-fundamentals/boundaries"
            },
            {
              "text": "1.3 资源模型与生命周期",
              "link": "/handbook/01-fundamentals/lifecycle"
            },
            {
              "text": "1.4 Agent-Native Infrastructure",
              "link": "/handbook/01-fundamentals/evolution"
            }
          ]
        },
        {
          "text": "第二篇 · Agent Harness",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/02-agent-harness/"
            },
            {
              "text": "专题 · Agent Loop 与工具调用",
              "link": "/handbook/02-agent-harness/loop"
            },
            {
              "text": "工具系统 · 执行契约",
              "link": "/handbook/02-agent-harness/tools"
            },
            {
              "text": "上下文工程 · 有限历史投影",
              "link": "/handbook/02-agent-harness/context"
            },
            {
              "text": "2.6 业界案例 · Anthropic Prompting Playbook",
              "link": "/handbook/02-agent-harness/prompting-playbook"
            },
            {
              "text": "2.7 业界案例 · Opus 5.6 与目标驱动的 Harness",
              "link": "/handbook/02-agent-harness/opus56-harness"
            }
          ]
        },
        {
          "text": "第三篇 · Agent Runtime",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/03-agent-runtime/"
            },
            {
              "text": "Agent Server · 持久接受",
              "link": "/handbook/03-agent-runtime/agent-server"
            },
            {
              "text": "Session · 历史树与单写者",
              "link": "/handbook/03-agent-runtime/session"
            },
            {
              "text": "Event Stream · 重连与连续游标",
              "link": "/handbook/03-agent-runtime/event-stream"
            },
            {
              "text": "Runtime Pool · 调度与接管",
              "link": "/handbook/03-agent-runtime/pool"
            },
            {
              "text": "Durable Execution · 外部副作用",
              "link": "/handbook/03-agent-runtime/durable-execution"
            },
            {
              "text": "Runtime 与 Sandbox 分离",
              "link": "/handbook/03-agent-runtime/separation"
            }
          ]
        },
        {
          "text": "第四篇 · Agent Sandbox",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/04-agent-sandbox/"
            },
            {
              "text": "4.1 Sandbox 隔离",
              "link": "/handbook/04-agent-sandbox/isolation"
            },
            {
              "text": "4.2 Sandbox 生命周期与集群调度",
              "link": "/handbook/04-agent-sandbox/lifecycle"
            },
            {
              "text": "4.3 快照与恢复",
              "link": "/handbook/04-agent-sandbox/snapshots"
            },
            {
              "text": "4.4 Sandbox 选型与验收",
              "link": "/handbook/04-agent-sandbox/comparison"
            }
          ]
        },
        {
          "text": "第五篇 · 执行环境",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/05-execution-environment/"
            },
            {
              "text": "5.1 Workspace：名字、文件接口与共享文件树",
              "link": "/handbook/05-execution-environment/workspace"
            },
            {
              "text": "5.2 Workspace 版本与交付",
              "link": "/handbook/05-execution-environment/workspace-versions"
            },
            {
              "text": "5.3 远程执行、取消与日志游标",
              "link": "/handbook/05-execution-environment/remote-execution"
            },
            {
              "text": "5.4 Artifact：可验证交付",
              "link": "/handbook/05-execution-environment/artifacts"
            }
          ]
        },
        {
          "text": "第六篇 · Cloud Agent",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/06-cloud-agent/"
            },
            {
              "text": "6.1 从单机 Run 到集群控制面",
              "link": "/handbook/06-cloud-agent/reference"
            },
            {
              "text": "6.2 Always-on Agent",
              "link": "/handbook/06-cloud-agent/always-on"
            },
            {
              "text": "6.3 持久身份与按需激活",
              "link": "/handbook/06-cloud-agent/activation"
            },
            {
              "text": "6.7 业界案例 · Claude Managed Agents",
              "link": "/handbook/06-cloud-agent/claude-managed-agents"
            },
            {
              "text": "6.8 业界案例 · Pi Roam 与 Agentic OS",
              "link": "/handbook/06-cloud-agent/pi-roam"
            }
          ]
        },
        {
          "text": "第七篇 · State & Memory",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/07-state-and-memory/"
            },
            {
              "text": "7.2 Event Store 与 Checkpoint",
              "link": "/handbook/07-state-and-memory/event-store"
            },
            {
              "text": "7.3 长期记忆流水线",
              "link": "/handbook/07-state-and-memory/memory-pipeline"
            },
            {
              "text": "7.7 Agent 记忆与 Dreaming",
              "link": "/handbook/07-state-and-memory/agent-memory"
            }
          ]
        },
        {
          "text": "第八篇 · 能力与协议",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/08-capabilities-and-protocols/"
            },
            {
              "text": "8.2 能力网关与模型网关",
              "link": "/handbook/08-capabilities-and-protocols/gateways"
            }
          ]
        },
        {
          "text": "第九篇 · Agent Orchestration",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/09-orchestration/"
            },
            {
              "text": "9.3 多 Agent 调度",
              "link": "/handbook/09-orchestration/scheduling"
            }
          ]
        },
        {
          "text": "第十篇 · Agent Security",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/10-security/"
            },
            {
              "text": "专题 · API Key 与凭证安全隔离",
              "link": "/handbook/10-security/credentials"
            },
            {
              "text": "10.2 多租户能力授权",
              "link": "/handbook/10-security/capability-authorization"
            }
          ]
        },
        {
          "text": "第十一篇 · 生产工程",
          "collapsed": true,
          "items": [
            {
              "text": "正文与章节导航",
              "link": "/handbook/11-production-engineering/"
            },
            {
              "text": "11.1 可观测性与 SLO",
              "link": "/handbook/11-production-engineering/observability"
            },
            {
              "text": "11.4 可靠性与成本",
              "link": "/handbook/11-production-engineering/reliability-cost"
            }
          ]
        },
        {
          "text": "第十二篇 · 工程实践",
          "collapsed": true,
          "items": [
            {
              "text": "工程实践与参考路线",
              "link": "/handbook/12-hands-on/"
            },
            {
              "text": "V3 综合实战（六站）",
              "link": "/handbook/12-hands-on/v3-walkthrough"
            },
            {
              "text": "12.7 模型适配与独立 Worker",
              "link": "/handbook/12-hands-on/adapters"
            },
            {
              "text": "12.8 远端执行账本",
              "link": "/handbook/12-hands-on/remote-operations"
            },
            {
              "text": "12.9 模型配置与 Usage Ledger",
              "link": "/handbook/12-hands-on/model-usage"
            },
            {
              "text": "12.10 E2B Provider 与操作日志",
              "link": "/handbook/12-hands-on/e2b-provider"
            },
            {
              "text": "12.11 PostgreSQL 与多 Worker 部署",
              "link": "/handbook/12-hands-on/postgres-reference"
            },
            {
              "text": "12.12 统一 Cloud Agent 执行链路",
              "link": "/handbook/12-hands-on/unified-agent"
            },
            {
              "text": "12.13 Durable Agent Harness",
              "link": "/handbook/12-hands-on/durable-harness"
            },
            {
              "text": "12.14 Durable Workspace 与工具注册表",
              "link": "/handbook/12-hands-on/durable-workspace"
            },
            {
              "text": "12.15 Real Sandbox Execution",
              "link": "/handbook/12-hands-on/real-execution"
            },
            {
              "text": "12.16 Workspace Manifest 与 Provider",
              "link": "/handbook/12-hands-on/project-manifest"
            },
            {
              "text": "12.17 Sandbox 生命周期与 CAS",
              "link": "/handbook/12-hands-on/sandbox-lifecycle"
            },
            {
              "text": "12.18 PostgreSQL Sandbox Control Plane",
              "link": "/handbook/12-hands-on/managed-control-plane"
            },
            {
              "text": "12.19 Remote Sandbox Service",
              "link": "/handbook/12-hands-on/remote-sandbox-service"
            },
            {
              "text": "12.20 Multi-node Sandbox Scheduler",
              "link": "/handbook/12-hands-on/multi-node-scheduler"
            },
            {
              "text": "12.21 Production-oriented Sandbox Provider",
              "link": "/handbook/12-hands-on/production-command-provider"
            },
            {
              "text": "12.22 Unified Cloud Coding Agent",
              "link": "/handbook/12-hands-on/unified-command-cluster"
            },
            {
              "text": "12.23 LLM-driven project delivery",
              "link": "/handbook/12-hands-on/llm-command-agent"
            },
            {
              "text": "12.24 Multi-tenant Cloud Agent",
              "link": "/handbook/12-hands-on/multi-tenant-command-agent"
            },
            {
              "text": "12.25 Security & Artifact Infrastructure",
              "link": "/handbook/12-hands-on/secure-artifact-infrastructure"
            },
            {
              "text": "12.26 Production Lifecycle",
              "link": "/handbook/12-hands-on/production-lifecycle"
            },
            {
              "text": "12.27 Secret & Identity Infrastructure",
              "link": "/handbook/12-hands-on/secret-identity-infrastructure"
            },
            {
              "text": "12.28 Observability & Reconciliation Infrastructure",
              "link": "/handbook/12-hands-on/observability-reconciliation"
            },
            {
              "text": "12.29 Disaster Recovery & Readiness",
              "link": "/handbook/12-hands-on/recovery-readiness"
            },
            {
              "text": "12.30 Independent Restore & PITR",
              "link": "/handbook/12-hands-on/postgres-disaster-recovery"
            },
            {
              "text": "12.31 恢复后的外部对账",
              "link": "/handbook/12-hands-on/external-recovery-evidence"
            }
          ]
        }
      ]
    },
    "search": {
      "provider": "local"
    },
    "outline": {
      "level": [
        2,
        3
      ],
      "label": "本页目录"
    },
    "docFooter": {
      "prev": "上一篇",
      "next": "下一篇"
    },
    "footer": {
      "message": "Living Book · 研究与验证优先",
      "copyright": "Agent Infrastructure Book"
    }
  }
})


