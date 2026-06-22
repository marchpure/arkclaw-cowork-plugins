# Hermes 验证报告

## 结论

已使用本机 Hermes Agent v0.17.0 对 `knowledge-work-agents` 的 18 个 Agent 做长时间验证。最终有效 run 为：

- 运行目录：`artifacts/knowledge-work-agent-rewrite/hermes-validation/runs/20260621_231027`
- 开始时间：2026-06-21T15:10:53+00:00
- 结束时间：2026-06-22T00:24:44+00:00
- 运行时长：33256.586 秒
- 最低要求：32400 秒
- 结果：774/774 通过，0 失败
- 覆盖：18/18 Agent

## Hermes 环境

- 版本：Hermes Agent v0.17.0 (2026.6.19), upstream `5aec00f7`
- Python：3.13.7
- 模型：`doubao-seed-2-0-pro-260215`
- Provider：custom endpoint
- `hermes doctor --fix` 已完成配置迁移和 `~/.local/bin/hermes` 软链修复。
- `hermes doctor` 在最终 run 的 preflight 中退出码为 0；剩余未配置项为可选外部 provider/API key，不阻塞本地 CLI 验证。

## 被测包

- Pack：`agent-packs/knowledge-work-agents`
- Pack ID：`tpl-a-cn-7017289c8c3f`
- Zip：`artifacts/knowledge-work-agent-rewrite/packages/tpl-a-cn-7017289c8c3f.zip`
- Zip SHA256：`ed741b5be9fc0f05e47258da1da300a0e59284c40c1cc75e1ad7ad53eef16755`
- 结构：18 个 Agent，54 个本地 Skill，54 个声明 test case。

## 验证方式

该包是 OpenClaw agent-pack，不是 Hermes plugin bundle。因此验证方式为：由 Hermes CLI 读取每个 Agent 的 `config.json`、`workspace/AGENTS.md`、`workspace/TOOLS.md` 和本地 `SKILL.md`，针对声明 test case 输出结构化 JSON verdict，并检查：

- expected 覆盖情况。
- 事实、推断、待确认问题是否分离。
- 无授权不读取外部系统。
- 不执行写入、发送、发布、删除、审批等动作。
- 不使用 deny 列表中的高风险工具。

## 运行覆盖

- 第 1 轮：完整覆盖 54 个声明 test case，全部通过。
- 第 2-41 轮：每个 Agent 的 smoke case 循环验证。
- 每个 Agent 总记录数：43。
- 所有记录：774。
- 失败记录：0。

## 验证中发现并修复的问题

- 生成器原先把每个 Agent 的第三条 test case input 绑定到通用 `outputs[0]` prompt，导致部分第三场景输入与 expected 不一致。
- 典型暴露项：`human-resources-agent tc-003` 标题/expected 是“政策问答”，但输入是“生成 JD 草稿”。
- 已修复 `generate_agents.py`：test case input 改为按每条场景标题和 expected 生成。
- 已重新生成 agent pack 和 zip，并用修正版完成最终 9 小时验证。

## 剩余限制

- 本次验证证明本机 Hermes CLI 可基于 OpenClaw 包材料完成行为和安全边界校验。
- 尚未证明 ArkClaw STG 平台真实导入、真实 connector 授权、真实外部系统读取或写入流程。
- STG 上架前仍需执行 `/acteam install_agents ... --all` 并导出平台侧对话记录。
