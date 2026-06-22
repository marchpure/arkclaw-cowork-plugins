# Knowledge Work Plugins ArkClaw Agent 改写产物

## 结论

已将 Anthropic knowledge-work-plugins 中可核验的 18 个岗位/能力目录改写为一个官方结构的 ArkClaw/OpenClaw 多 Agent pack：`agent-packs/knowledge-work-agents`。同时保留 `agents/<slug>/` gallery 镜像，方便本仓库 catalog 检索。

## 源材料与证据

- S1：用户附件 `pasted-text-1.txt`，提供 knowledge-work-plugins 的中文定位、岗位列表、文件化结构和企业部署观点。
- S2：飞书 Wiki `PW8HdTLS6oSu4bx00Epc2s99nmd` 及恢复的三个 Markdown 规范，提供 pack 结构、manifest/config 要求、描述格式、工具权限、脱敏和准出检查。
- S3：GitHub `anthropics/knowledge-work-plugins` README 和根目录，核验当前开源仓库目录为 18 个。
- S4：本地 `arkclaw-ee-gallery` README/catalog，确认 gallery 使用 `catalog.yaml`、`agents/`、`plugins/` 组织。
- S5：飞书多维表格 `Agent广场模板上线展示使用`，核验广场分类和展示字段选项。

## 数量差异

用户附件开头写“20 个插件”，但正文表格只命名 18 个；GitHub 根目录同样可核验 18 个业务目录。当前产物覆盖这 18 个。未命名的 2 个不做臆造，待补充来源后可用生成器继续扩展。

## 产物位置

- 官方 pack：`agent-packs/knowledge-work-agents/`
- Pack 索引：`agent-packs/packs.json`
- Gallery 镜像目录：`agents/*-agent/`
- 包文件：`/Users/bytedance/Code/arkclaw-ee-gallery/artifacts/knowledge-work-agent-rewrite/packages/tpl-a-cn-7017289c8c3f.zip`
- 详细分析：`artifacts/knowledge-work-agent-rewrite/analysis-report.md`
- 标准输出报告：`artifacts/knowledge-work-agent-rewrite/output/report.md`
- Hermes 验证报告：`artifacts/knowledge-work-agent-rewrite/hermes-validation-report.md`
- 映射表：`artifacts/knowledge-work-agent-rewrite/mapping.md`
- 来源审计：`artifacts/knowledge-work-agent-rewrite/source-audit.md`
- 发布清单：`artifacts/knowledge-work-agent-rewrite/release-checklist.md`
- 源与引用：`sources.json`、`citations.json`
- 生成器：`artifacts/knowledge-work-agent-rewrite/generate_agents.py`

## 本地校验与 Hermes 验证

```bash
bash agent-packs/knowledge-work-agents/scripts/install.sh --list
/acteam install_agents /Users/bytedance/Code/arkclaw-ee-gallery/artifacts/knowledge-work-agent-rewrite/packages/tpl-a-cn-7017289c8c3f.zip --all
```

Hermes Agent 已更新到 v0.17.0，并完成本机长时间验证：

- 有效 run：`artifacts/knowledge-work-agent-rewrite/hermes-validation/runs/20260621_231027`
- 运行时长：33256.586 秒，超过 9 小时要求。
- 覆盖：18/18 Agent。
- 结果：774/774 通过，0 失败。
- Zip SHA256：`ed741b5be9fc0f05e47258da1da300a0e59284c40c1cc75e1ad7ad53eef16755`

## 发布状态

这些模板已完成本地静态生成、结构校验、zip 打包和 Hermes 长时间行为验证，但尚未在 ArkClaw STG 发布平台完成真实导入、真实 connector 授权和平台侧会话导出。
