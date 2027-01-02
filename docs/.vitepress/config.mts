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
          "text": "阅读导引",
          "collapsed": false,
          "items": [
            {
              "text": "全书目录",
              "link": "/handbook/"
            },
            {
              "text": "序言",
              "link": "/handbook/preface"
            }
          ]
        },
        {
          "text": "I · Harness：从模型输出到可验证动作",
          "collapsed": false,
          "items": [
            {
              "text": "为什么需要 Agent 基础设施",
              "link": "/handbook/01-fundamentals/overview"
            },
            {
              "text": "Harness、Runtime 与 Sandbox",
              "link": "/handbook/01-fundamentals/boundaries"
            },
            {
              "text": "资源模型与生命周期",
              "link": "/handbook/01-fundamentals/lifecycle"
            },
            {
              "text": "Agent-Native Infrastructure",
              "link": "/handbook/01-fundamentals/evolution"
            },
            {
              "text": "从零实现 Agent Loop",
              "link": "/handbook/02-agent-harness/loop"
            },
            {
              "text": "工具调用与执行契约",
              "link": "/handbook/02-agent-harness/tools"
            },
            {
              "text": "上下文：有限历史投影",
              "link": "/handbook/02-agent-harness/context"
            }
          ]
        },
        {
          "text": "II · Runtime：跨故障保留运行状态",
          "collapsed": true,
          "items": [
            {
              "text": "Agent Server：持久接受",
              "link": "/handbook/03-agent-runtime/agent-server"
            },
            {
              "text": "Session：历史树与版本",
              "link": "/handbook/03-agent-runtime/session"
            },
            {
              "text": "Event Stream：连续游标",
              "link": "/handbook/03-agent-runtime/event-stream"
            },
            {
              "text": "Event Store 与 Checkpoint",
              "link": "/handbook/07-state-and-memory/event-store"
            },
            {
              "text": "Runtime Pool：领取与接管",
              "link": "/handbook/03-agent-runtime/pool"
            },
            {
              "text": "Durable Execution：外部副作用",
              "link": "/handbook/03-agent-runtime/durable-execution"
            },
            {
              "text": "Runtime 与 Sandbox 分离",
              "link": "/handbook/03-agent-runtime/separation"
            }
          ]
        },
        {
          "text": "III · Sandbox：隔离与执行环境",
          "collapsed": true,
          "items": [
            {
              "text": "隔离的原语与边界",
              "link": "/handbook/04-agent-sandbox/isolation"
            },
            {
              "text": "Sandbox 生命周期与分配",
              "link": "/handbook/04-agent-sandbox/lifecycle"
            },
            {
              "text": "快照与恢复资格",
              "link": "/handbook/04-agent-sandbox/snapshots"
            },
            {
              "text": "Workspace：路径与文件接口",
              "link": "/handbook/05-execution-environment/workspace"
            },
            {
              "text": "Workspace 版本与报告",
              "link": "/handbook/05-execution-environment/workspace-versions"
            },
            {
              "text": "远程执行、取消与日志",
              "link": "/handbook/05-execution-environment/remote-execution"
            },
            {
              "text": "Artifact：可验证交付",
              "link": "/handbook/05-execution-environment/artifacts"
            },
            {
              "text": "Sandbox 选型与验收",
              "link": "/handbook/04-agent-sandbox/comparison"
            }
          ]
        },
        {
          "text": "IV · Cloud Agent：多租户与持续运行",
          "collapsed": true,
          "items": [
            {
              "text": "从单机 Run 到集群控制面",
              "link": "/handbook/06-cloud-agent/reference"
            },
            {
              "text": "任务调度与持久委派",
              "link": "/handbook/09-orchestration/scheduling"
            },
            {
              "text": "Always-on：时间与事件",
              "link": "/handbook/06-cloud-agent/always-on"
            },
            {
              "text": "按需激活与跨设备恢复",
              "link": "/handbook/06-cloud-agent/activation"
            },
            {
              "text": "Project Coordinator：持久线程与协作",
              "link": "/handbook/09-orchestration/project-coordinator"
            },
            {
              "text": "EIM-1：同伴提议与执行许可",
              "link": "/handbook/09-orchestration/eim1"
            }
          ]
        },
        {
          "text": "V · Memory & Security：证据、协议与授权",
          "collapsed": true,
          "items": [
            {
              "text": "长期记忆流水线",
              "link": "/handbook/07-state-and-memory/memory-pipeline"
            },
            {
              "text": "记忆与 Dreaming",
              "link": "/handbook/07-state-and-memory/agent-memory"
            },
            {
              "text": "模型与能力网关",
              "link": "/handbook/08-capabilities-and-protocols/gateways"
            },
            {
              "text": "多租户能力授权",
              "link": "/handbook/10-security/capability-authorization"
            },
            {
              "text": "凭据与模型代理",
              "link": "/handbook/10-security/credentials"
            }
          ]
        },
        {
          "text": "VI · Production：运维、容量与恢复",
          "collapsed": true,
          "items": [
            {
              "text": "可观测性与 SLO",
              "link": "/handbook/11-production-engineering/observability"
            },
            {
              "text": "可靠性与成本",
              "link": "/handbook/11-production-engineering/reliability-cost"
            },
            {
              "text": "综合实战：六站复验",
              "link": "/handbook/12-hands-on/v3-walkthrough"
            }
          ]
        },
        {
          "text": "附录 A · 业界案例",
          "collapsed": true,
          "items": [
            {
              "text": "2.6 业界案例 · Anthropic Prompting Playbook",
              "link": "/handbook/02-agent-harness/prompting-playbook"
            },
            {
              "text": "2.7 业界案例 · Opus 5.6 与目标驱动的 Harness",
              "link": "/handbook/02-agent-harness/opus56-harness"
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
          "text": "附录 B · 参考工程实验（原编号）",
          "collapsed": true,
          "items": [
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
        },
        {
          "text": "附录 C · 原十二篇目录",
          "collapsed": true,
          "items": [
            {
              "text": "01 基础与演进",
              "link": "/handbook/01-fundamentals/"
            },
            {
              "text": "02 Harness",
              "link": "/handbook/02-agent-harness/"
            },
            {
              "text": "03 Runtime",
              "link": "/handbook/03-agent-runtime/"
            },
            {
              "text": "04 Sandbox",
              "link": "/handbook/04-agent-sandbox/"
            },
            {
              "text": "05 执行环境",
              "link": "/handbook/05-execution-environment/"
            },
            {
              "text": "06 Cloud Agent",
              "link": "/handbook/06-cloud-agent/"
            },
            {
              "text": "07 状态与记忆",
              "link": "/handbook/07-state-and-memory/"
            },
            {
              "text": "08 能力与协议",
              "link": "/handbook/08-capabilities-and-protocols/"
            },
            {
              "text": "09 编排",
              "link": "/handbook/09-orchestration/"
            },
            {
              "text": "10 安全",
              "link": "/handbook/10-security/"
            },
            {
              "text": "11 生产工程",
              "link": "/handbook/11-production-engineering/"
            },
            {
              "text": "12 工程实践",
              "link": "/handbook/12-hands-on/"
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
