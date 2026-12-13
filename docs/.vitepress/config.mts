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
          "text": "Agent Harness",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/02-agent-harness/"
            },
            {
              "text": "Agent Loop 与工具调用",
              "link": "/handbook/02-agent-harness/loop"
            }
          ]
        },
        {
          "text": "Agent Runtime",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/03-agent-runtime/"
            },
            {
              "text": "Runtime 与 Sandbox 分离",
              "link": "/handbook/03-agent-runtime/separation"
            },
            {
              "text": "Runtime Pool 设计",
              "link": "/handbook/03-agent-runtime/pool"
            },
            {
              "text": "Session 持久化与故障恢复",
              "link": "/handbook/03-agent-runtime/session"
            },
            {
              "text": "Agent Server",
              "link": "/handbook/03-agent-runtime/agent-server"
            },
            {
              "text": "Durable Execution",
              "link": "/handbook/03-agent-runtime/durable-execution"
            }
          ]
        },
        {
          "text": "Agent Sandbox",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/04-agent-sandbox/"
            },
            {
              "text": "Sandbox 底层隔离技术",
              "link": "/handbook/04-agent-sandbox/isolation"
            },
            {
              "text": "E2B、OpenSandbox 与 Kubernetes Agent Sandbox",
              "link": "/handbook/04-agent-sandbox/comparison"
            },
            {
              "text": "Sandbox 生命周期与集群调度",
              "link": "/handbook/04-agent-sandbox/lifecycle"
            }
          ]
        },
        {
          "text": "执行环境",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/05-execution-environment/"
            },
            {
              "text": "Workspace 与分层文件系统",
              "link": "/handbook/05-execution-environment/workspace"
            }
          ]
        },
        {
          "text": "Cloud Agent",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/06-cloud-agent/"
            },
            {
              "text": "生产级 Cloud Agent 参考架构",
              "link": "/handbook/06-cloud-agent/reference"
            },
            {
              "text": "Always-on Agent",
              "link": "/handbook/06-cloud-agent/always-on"
            }
          ]
        },
        {
          "text": "State & Memory",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/07-state-and-memory/"
            }
          ]
        },
        {
          "text": "能力与协议",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/08-capabilities-and-protocols/"
            }
          ]
        },
        {
          "text": "Agent Orchestration",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/09-orchestration/"
            }
          ]
        },
        {
          "text": "Agent Security",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/10-security/"
            },
            {
              "text": "API Key 与凭证安全隔离",
              "link": "/handbook/10-security/credentials"
            }
          ]
        },
        {
          "text": "生产工程",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
              "link": "/handbook/11-production-engineering/"
            }
          ]
        },
        {
          "text": "工程实践",
          "collapsed": true,
          "items": [
            {
              "text": "本篇目录",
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
