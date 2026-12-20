# 工程实践配图

`src/` 下的 Mermaid 文件是可编辑源图，`docs/public/diagrams/` 中同名 SVG 是读者看到的版本。VitePress 不在页内解析 Mermaid，线上也无需 CDN。修改流程后同时提交源图和渲染结果。

本批静态图使用 Mermaid CLI 12.2.0、Chromium、neutral 主题和白底。可在独立环境安装 CLI，再运行：

```bash
npx --yes --package @mermaid-js/mermaid-cli@12.2.0 mmdc \
  -i diagrams/src/llm-command-agent-1.mmd \
  -o docs/public/diagrams/llm-command-agent-1.svg \
  -b '#ffffff' \
  -c diagrams/mermaid.json
```

导出机器需装支持相关文字的字体。建议实际打开 SVG 检查文字、箭头和裁切，再用 `npm run docs:build` 验证构建产物及 Pages 路径。
