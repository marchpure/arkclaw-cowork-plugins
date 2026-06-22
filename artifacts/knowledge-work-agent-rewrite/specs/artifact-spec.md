# Agents Create

> 本版本在原 spec 基础上强化了五件事：
> 1. **版本管理**：pack 与 agent 都采用 semver，并明确 MAJOR/MINOR/PATCH 触发条件。
> 2. **OpenClaw/Node.js 版本依赖**：manifest 必须声明 `compat.openclaw` 和 `compat.node`，agent-pack 安装器与本地测试脚本都必须在安装前强制校验。
> 3. **prompts 与测试用例**：每个 agent 必须提供 3-5 个 prompts 和 3-5 个 testCase，作为前端快捷入口 + 使用示例 + 验收基线。
> 4. **模板管理模型**：以稳定 `templateId` + semver 版本索引管理 agent 模板，支持同一模板多版本共存、升级、回滚和废弃。
> 5. **国际化**：manifest/config/README/workspace 文案支持 locale 变体，安装器按用户 locale 解析展示文案与运行时提示词，并保留稳定 ID 与回退规则。
>
> 详见“agent 模板管理模型”“manifest.json 说明”“config.json 说明”“版本管理说明”“国际化说明”“测试用例说明”各节。

## 协议定位

本 spec 的 agent 封装包必须兼容 OpenClaw 插件侧 `agent-pack` 协议：

- **标准安装路径**：由 OpenClaw 插件通过 `/acteam install_agents` 或 `core/agent/agent-pack` 接管安装、导入 canonical pack、生成 runtime agent、维护 agent 状态文件和生命周期。
- **本地测试路径**：本仓库允许继续保留 `scripts/install.sh`，用于开发者在本机快速验证目录结构、manifest/config 合法性、workspace 复制、skills 安装和 openclaw 基础运行效果。
- **兼容边界**：`scripts/install.sh` 不是 agent-pack 标准安装协议的一部分，不能要求 OpenClaw 插件执行它；脚本行为应尽量模拟 agent-pack 的校验和安装语义，但不得改变封装包的标准目录协议。
- **source of truth**：正式接入 OpenClaw 插件时，pack 会被导入到 canonical pack 目录（如 `~/.openclaw/.arkclaw-team/packs/{packId}/`）作为源码；runtime workspace 是由 canonical pack 生成的运行产物。本地脚本可以直接从当前仓库目录安装，但这只是测试便利路径。

### OpenClaw 多版本兼容性风险

根据 OpenClaw 近阶段从“本地执行器/多渠道网关”向“插件侧 agent-pack 安装器 + canonical/runtime 双目录模型”的演进记录，以及 Lark 文档中提到的 OpenClaw 特征（中心化网关、多渠道覆盖、静态技能/ClawHub 生态、曾出现 RCE 与公网暴露信任风险），本 spec 必须把以下历史版本差异视为兼容性配置风险：

| 风险点 | 历史/版本差异表现 | 当前 spec 要求 |
| --- | --- | --- |
| 安装入口差异 | 旧包常依赖 `scripts/install.sh` 直接改 `~/.openclaw/openclaw.json`；新版本由插件 `/acteam install_agents` / `core/agent/agent-pack` 接管安装 | 标准协议不得要求插件执行本地脚本；脚本仅作本地测试，并必须模拟插件校验语义 |
| 状态目录差异 | 旧布局常直接写 `~/.openclaw/agents`、`~/.openclaw/workspaces`；新布局区分 canonical pack、runtime agent、runtime workspace | pack 源码、canonical pack、runtime agent、runtime workspace 必须分层；pack 元数据写 agent 状态文件，不透传到 `openclaw.json` |
| runtime schema 严格校验 | 部分旧版 OpenClaw/skill loader 对未知 JSON key 直接报 `unrecognized key`；新版本又可能新增字段并做枚举校验 | 写入 runtime 的 JSON 只保留跨版本稳定字段；UI-only 字段和未确认扩展字段必须剥离或放在不会透传的外部索引 |
| tools schema 演进 | `tools.profile`、`tools.fs`、`tools.exec`、`tools.elevated` 等字段并非所有版本都支持；`profile: default/coding` 在不同版本中存在兼容性不确定 | 默认只写 `tools.allow` / `tools.deny`；确需使用扩展字段时必须提高 `compat.openclaw` 并确认目标 schema |
| skills 声明演进 | 旧版包使用 source map（如 `{ "findskill.com": [...] }`）；新 spec 推荐结构化数组；历史来源名存在 `findskill` / `findskills` / `findskill.com` 别名 | 安装器必须读入旧格式并转换；新包统一结构化数组；未知 source 必须报错，禁止静默忽略 |
| pack 扩展字段透传 | `providers`、`prompts`、`testCases`、`validation`、展示字段等 pack 字段可能被旧 runtime 当作未知字段拒绝 | `providers` 默认必须为空数组；其他扩展字段原则上写 agent 状态文件，仅当当前 OpenClaw runtime 原生支持时才可投影到运行时配置 |
| runtime id 冲突 | 旧脚本可能用模板名作为运行时 id，导致同模板多实例安装互相覆盖 | 安装器必须生成或接受最终 `agent-id`，并用最终 id 更新 `main.subagents.allowAgents` |
| 安全默认值 | OpenClaw 曾出现 RCE/公网暴露风险；多渠道网关扩大了攻击面 | `tools.allow` 默认值必须为空数组，不预置任何工具能力；需要开放能力时由具体 agent 显式声明并说明原因，需要收紧时由具体 agent 显式 deny 并说明影响 |

### `compat.openclaw` 配置策略

- `manifest.json.compat.openclaw` 表示 pack 的**最低可安装 OpenClaw 版本**，必须与 pack 中实际使用的 runtime 字段相匹配；不能仅按开发机版本填写。
- 默认兼容层只允许使用跨版本稳定字段：`agents.defaults.model.primary`、`agents.list[].id/name/workspace/agentDir/model/skills/subagents.allowAgents/tools.allow/tools.deny`。只使用这些字段时，可声明较宽的兼容范围；模板默认不指定模型，`model` 和 `defaultModel` 必须为空字符串。
- 一旦使用高版本字段（例如 `tools.profile`、`tools.fs`、`tools.exec`、`tools.elevated`、runtime 原生 `prompts/testCases/validation` 等），必须把 pack 级或 agent 级 `compat.openclaw` 提升到已确认支持该字段的版本，并在 README 或安装摘要中说明原因。`providers` 不作为模型配置入口，默认必须保持空数组。
- `config.json.compat.openclaw` 只用于单个 agent 比 pack 更严格的情况；安装器必须取 pack 与 agent 的 semver range 交集校验，交集为空时拒绝安装。
- `compat.openclawMax` 只在已知 OpenClaw 高版本存在 breaking schema 或行为变化时填写；超过上界时安装器应告警或退出，不能继续写入配置。
- 安装器和本地测试脚本必须在任何文件复制、配置写入、skill 安装之前完成版本校验与 schema 投影校验；不允许先产生副作用再报兼容错误。

## agent 模板管理模型

agent-pack 在模板管理侧需要同时解决两个问题：同一模板如何在不同语言环境中被一致展示和安装，以及同一模板如何在多个发布版本之间稳定升级、回滚和追溯。本 spec 将“模板身份”“版本实例”“运行时实例”拆成三个层级：

| 层级 | 稳定标识 | 生命周期 | 说明 |
| --- | --- | --- | --- |
| 模板身份 | `templateId` / `manifest.json.id` | 跨版本长期稳定 | 表示同一个 agent 模板系列，不随版本、语言、安装实例变化 |
| 版本实例 | `templateVersion` / `manifest.json.version` | 每次发布生成 | 表示某个模板身份下的一个不可变发布版本，可被安装、升级、回滚、废弃 |
| 运行时实例 | `agentId` | 用户安装时生成 | 表示用户环境中的具体 agent，可引用某个模板版本，也可同模板多实例并存 |

### 模板身份规则

- `manifest.json.id` 即 `templateId`，必须全局稳定；同一模板的后续版本不得重新生成 `id`，除非模板语义已经变成全新模板。新建模板必须按 `tpl-a-(cn|bp)-[a-z0-9]{12}` 规则生成 ID；已生成、已发布或已分发的历史模板 ID 保持兼容，不因不符合新规则而作为发布阻断项，仅在显式迁移或新建模板时按新规则生成。
- `manifest.json.version` 即 `templateVersion`，必须遵循 semver；同一 `templateId` 下每个版本发布后必须不可变，修复已发布内容必须发新版本。
- `manifest.json.template.lineage` 可选，用于声明模板来源关系；派生模板、重命名模板或商业化拆分模板应记录 `parentTemplateId` 和 `forkedFromVersion`，但不得复用父模板的 `templateId`。
- `manifest.json.template.channel` 可选，取值建议为 `stable`、`beta`、`dev`；默认 `stable`。安装器默认只安装 `stable`，除非用户显式选择其他 channel。
- `manifest.json.template.status` 可选，取值为 `active`、`deprecated`、`archived`；`deprecated` 允许继续安装但应提示替代版本，`archived` 默认禁止新安装但允许已安装实例回滚或审计。

### 版本索引规则

模板市场、TOS 索引或本地仓库可以维护独立的模板版本索引文件，用来聚合多个 pack 版本；单个 pack 只描述当前版本自身。推荐索引结构如下：

```json
{
  "schemaVersion": 1,
  "templateId": "tpl-a-cn-yekivfaneou4",
  "defaultLocale": "zh-CN",
  "versions": [
    {
      "version": "1.2.0",
      "channel": "stable",
      "status": "active",
      "artifact": "tos://agent-packs/tpl-a-cn-yekivfaneou4/1.2.0.zip",
      "sha256": "..."
    },
    {
      "version": "1.3.0-beta.1",
      "channel": "beta",
      "status": "active",
      "artifact": "tos://agent-packs/tpl-a-cn-yekivfaneou4/1.3.0-beta.1.zip",
      "sha256": "..."
    }
  ],
  "latest": {
    "stable": "1.2.0",
    "beta": "1.3.0-beta.1"
  },
  "deprecatedVersions": {
    "1.0.0": {
      "reason": "workspace schema 已升级",
      "replacement": "1.2.0",
      "deprecatedAt": "2026-05-18T00:00:00Z"
    }
  }
}
```

约束：

- `versions[].artifact` 必须指向不可变产物，发布后不得覆盖同版本 zip；如需替换，必须发布新 semver。
- `versions[].sha256` 强烈推荐填写；安装器下载后应校验摘要，不一致时拒绝安装。
- `latest` 只是索引指针，不是安装状态；运行时状态必须记录实际安装的 `templateVersion`，不能只记录 `latest`。
- 索引可以多语言展示，但版本选择必须只依赖 `templateId`、`version`、`channel`、`status`，不得依赖展示文案。

### 运行时状态规则

标准 agent-pack 安装器在生成 runtime agent 状态文件时，必须记录模板来源信息：

```json
{
  "agentId": "agent-abc123",
  "templateId": "tpl-a-cn-yekivfaneou4",
  "templateVersion": "1.2.0",
  "templateChannel": "stable",
  "templateLocale": "zh-CN",
  "installedAt": "2026-05-18T00:00:00Z",
  "installedArtifact": "tos://agent-packs/tpl-a-cn-yekivfaneou4/1.2.0.zip",
  "installedSha256": "..."
}
```

约束：

- 同一 `templateId` 的不同 `templateVersion` 可以同时存在于 canonical pack 目录；同一版本也可以生成多个 `agentId`。
- `agentId` 不得反向作为模板身份；安装器做升级、回滚、兼容检查时必须以 `templateId + templateVersion` 为准。
- 用户修改 runtime workspace 后，升级前必须做变更预览；若存在用户改动，默认使用 `reconcile`，不得静默覆盖。
- 回滚只能回到索引中仍可获取且 `compat` 满足当前环境的版本；回滚后必须更新 runtime 状态中的 `templateVersion` 和 artifact 摘要。

## 目录层次结构

```
├── agents
│   ├── {agent1-name1}
│   │   ├── config.json
│   │   └── workspace
│   │       ├── AGENTS.md
│   │       ├── BOOTSTRAP.md
│   │       ├── HEARTBEAT.md
│   │       ├── IDENTITY.md
│   │       ├── skills
│   │       │   ├── {custom-skill-1}
│   │       │   │   ├── SKILL.md
│   │       │   │   └── scripts
│   │       │   └── {custom-skill-2}
│   │       │       └── SKILL.md
│   │       ├── SOUL.md
│   │       ├── TOOLS.md
│   │       └── USER.md
│   ├── {agent2-name2}
│   │   ├── config.json
│   │   └── workspace
│   │       ├── AGENTS.md
│   │       ├── BOOTSTRAP.md
│   │       ├── HEARTBEAT.md
│   │       ├── IDENTITY.md
│   │       ├── SOUL.md
│   │       ├── TOOLS.md
│   │       └── USER.md
│   ├── {agent3-name3}
│   │   ├── config.json
│   │   └── workspace
│   │       ├── AGENTS.md
│   │       ├── HEARTBEAT.md
│   │       ├── IDENTITY.md
│   │       ├── SOUL.md
│   │       ├── TOOLS.md
│   │       └── USER.md
│   ├── {agent4-name4}
│   │   ├── config.json
│   │   └── workspace
│   │       ├── AGENTS.md
│   │       ├── BOOTSTRAP.md
│   │       ├── HEARTBEAT.md
│   │       ├── IDENTITY.md
│   │       ├── SOUL.md
│   │       ├── TOOLS.md
│   │       └── USER.md
│   └── {agent5-name5}
│       ├── config.json
│       └── workspace
│           ├── AGENTS.md
│           ├── BOOTSTRAP.md
│           ├── HEARTBEAT.md
│           ├── IDENTITY.md
│           ├── SOUL.md
│           ├── TOOLS.md
│           └── USER.md
├── manifest.json
├── openclaw.agent-fragment.json5
├── README.md
└── scripts
    └── install.sh
```

说明：`scripts/install.sh` 为本仓库本机测试脚本；兼容 OpenClaw `agent-pack` 协议的标准安装器不依赖该脚本。`openclaw.agent-fragment.json5` 仅作为运行时配置片段参考模板，agent-pack 实现中应以 `core/agent/agent-pack` 的转换逻辑为准。

### workspace/IDENTITY.md 命名规范

每个 `agents/{agent-name}/workspace/IDENTITY.md` 都是运行时 agent 的身份锚点，必须与模板元数据保持一致，避免安装后无法追溯来源或名称混乱。

- 必须存在，且首屏内容必须同时包含**模板 ID 标记**和**agent 名称标记**。
- 模板 ID 标记必须写明当前 pack 的 `manifest.json.id`，推荐格式为 `模板ID：tpl-a-${local}-${random}` 或 `templateId: tpl-a-${local}-${random}`；新生成模板 ID 必须符合 `^tpl-a-(cn|bp)-[a-z0-9]{12}$`，历史已生成、已发布或已分发模板 ID 保持兼容。无论新旧格式，`IDENTITY.md` 中的取值都必须与 `manifest.json.id` 完全一致。
- agent 名称标记必须写明当前 agent 的 `config.json.name`，推荐格式为 `Agent名称：{agent-name}` 或 `agentName: {agent-name}`；取值必须与 `manifest.json.agents[].name`、`config.json.name` 和目录名一致。
- 正文应只描述 agent 的身份、职责和使用边界，不得包含制作人、客户名称、Owner、PDSA、直属上级、提交人等来源追踪或人员归属信息。
- 当 pack id、agent name 或目录名变化时，必须同步更新 `IDENTITY.md`；生成器、校验器和打包流程应把不一致视为发布阻断项。

推荐模板：

```md
# 身份说明

- 模板ID：tpl-a-cn-yekivfaneou4
- Agent名称：{agent-name}

我是 {agent-name}，负责……
```

### 与 agent-pack 的目录映射

本仓库中的 pack 目录是可发布源码布局；被 OpenClaw 插件安装时，会映射到 agent-pack 的 canonical/runtime 双目录模型：

| 阶段 | 路径 | 说明 |
|------|------|------|
| 发布/源码布局 | 当前 pack 根目录 | 包含 `manifest.json`、`agents/`、可选本地测试脚本 |
| canonical pack | `~/.openclaw/.arkclaw-team/packs/{packId}/` | OpenClaw 插件导入后的 source of truth |
| runtime agent | `~/.openclaw/.arkclaw-team/agents/{agentId}/` | OpenClaw 插件创建的运行时 agent 根目录 |
| runtime workspace | `~/.openclaw/.arkclaw-team/agents/{agentId}/workspace/` | 从 canonical pack 的 `agents/{name}/workspace/` 复制/生成 |
| agent 状态文件 | `~/.openclaw/.arkclaw-team/agents/{agentId}/config.json` | 记录 `packId`、`templateId`、`agentVersion`、`prompts`、`testCases`、`validation` 等 pack 扩展字段 |

本地测试脚本可以使用 `~/.openclaw/workspaces`、`~/.openclaw/agents` 等更简单的测试路径，但这不改变标准 agent-pack 的目录映射。

### 打包与安装测试门禁

agent-pack 制作完成后必须先完成 checklist 检测并确认通过，才能开始生成 zip；不得在存在 Critical/High 阻断项、未固化 Find Skill、本地 skill 缺失、`IDENTITY.md` 不一致、敏感信息命中或 install/list 校验失败时打包。生成 zip 后必须向用户输出一条可直接复制的 acteam 安装测试指令，指令路径必须指向本次生成的 zip 可访问位置（优先使用 TOS URL；仅本地验证时可使用绝对 zip 路径），不得误传 pack 根目录、agent 目录或相对路径占位。

参考 `docs/pack-usage.md`，acteam 安装命令格式为：

```bash
/acteam install_agents <zip-url-or-absolute-zip-path> --all
/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name <agent-name>
```

交付单 agent pack 时默认输出单 agent 安装命令；交付多 agent pack 且用户未指定 agent 时默认输出 `--all` 安装命令。

## manifest.json说明

```
{
  "schemaVersion": 1,
  "packageType": "openclaw-agent-pack",
  "id": "tpl-a-cn-yekivfaneou4", // agent group/template id；格式为 tpl-a-${local}-${12位小写字母加数字随机码}
  "name": "OpenClaw specialist agents", // agent group name
  "version": "1.0.0", // agent group 版本，遵循 semver（见“版本管理说明”）
  "description": "description for all agents", // agent group description
  "defaultModel": "", // 默认空字符串；agent-pack 模板不指定模型值
  "compat": { // agent pack 对运行环境的兼容性要求
    "openclaw": ">=0.5.0", // 本 agent pack 支持的最低 openclaw 版本，必填；agent-pack 安装器和本地测试脚本必须在开始安装前校验
    "openclawMax": "<2.0.0", // 可选，最高兼容 openclaw 版本，超过时安装器应告警或退出
    "node": ">=18.0.0" // 必填，agent-pack 安装器和本地测试脚本所需的 node 最低版本
  },
  "install": {
    "supportsSingleAgentInstall": true,
    "supportsAllAgentsInstall": true,
    "defaultSelection": "all",
    "conflictPolicy": "reconcile",
    "requiresConfirmation": true,
    "localTestScript": "scripts/install.sh", // 仅用于本仓库本地测试，不属于 agent-pack 标准安装入口
    "singleAgentExample": "/acteam install_agents /path/to/agent-pack --agent {agent-name}",
    "allAgentsExample": "/acteam install_agents /path/to/agent-pack --all",
    "localSingleAgentExample": "bash scripts/install.sh --agent-name {agent-name} --agent-id {agent-id}", // 本地测试路径；agent-id 可以指定，不指定会默认生成一个随机字符串
    "localAllAgentsExample": "bash scripts/install.sh --all", // 本地测试路径；agent-id 会自动生成，不能指定为固定值
    "mergeModes": [
      "add-only",
      "reconcile",
      "overwrite"
    ]
  },
  "agents": [
    {
      "name": "{agent1-name1}",
      "version": "1.0.0", // 每个 agent 独立维护 semver，与 pack 版本解耦
      "config": "agents/{agent1-name1}/config.json",
      "workspace": "agents/{agent1-name1}/workspace",
      "skills": "agents/{agent1-name1}/workspace/skills",
      "promptsCount": 3, // 必须满足 3-5，用于索引校验，实际内容见 config.json.prompts
      "testCasesCount": 5 // 必须满足 3-5，用于索引校验，实际内容见 config.json.testCases
    },
    {
      "name": "{agent2-name2}",
      "version": "0.3.1",
      "config": "agents/{agent2-name2}/config.json",
      "workspace": "agents/{agent2-name2}/workspace",
      "skills": "agents/{agent2-name2}/workspace/skills",
      "promptsCount": 3,
      "testCasesCount": 3
    }
  ],
  "excludes": [
    "sessions",
    "credentials",
    "memory",
    "private keys",
    "machine-specific runtime state"
  ]
}
```

### 字段约束

- `id`：必填，作为 pack/template 的稳定模板 ID；新生成 ID 的标准格式为 `tpl-a-${local}-${random}`，其中 `local` 只能是 `cn` 或 `bp`（`cn` 表示国内，`bp` 表示海外），`random` 为固定 12 位小写字母和数字；新生成 ID 正则约束为 `^tpl-a-(cn|bp)-[a-z0-9]{12}$`。已生成、已发布或已分发的历史模板 ID 保持兼容，不因不符合新规则而作为阻断项；仅在新建模板或显式迁移时按新规则生成。新生成 ID 不承载业务语义，业务名称应写入 `name`、`displayName`、`role`、`description`。
- `version` (pack)：必填，遵循 semver 2.0；任何 agent 的 breaking change 都必须触发 pack 的 MAJOR 升级。
- `compat.openclaw`：必填，使用 semver range 表达式；agent-pack 安装器优先通过 OpenClaw runtime API 获取版本，本地测试脚本可读取 `openclaw --version` 并与之比对，不满足时必须拒绝安装并给出明确提示。
- `compat.openclawMax`：可选，仅用于已知高版本 OpenClaw 存在 breaking schema 或行为差异的场景；填写后安装器必须校验上界，不得只做文档提示。
- `compat.node`：必填，使用 semver range 表达式；agent-pack 安装器通过 `process.versions.node` 校验，本地测试脚本可通过 `node --version` 校验。
- `install.localTestScript`：可选，仅用于本仓库开发/测试便利；OpenClaw 插件标准安装器不得依赖或默认执行该脚本。
- `agents[].version`：必填，每个 agent 独立 semver，允许与 pack 版本不同步；同时必须与 `agents/{name}/config.json` 的 `version` 字段保持一致，安装器校验不一致时拒绝安装。
- `agents[].promptsCount`：必填，取值范围 `[3, 5]`；安装器读取 `config.json.prompts` 长度，若不匹配或越界，必须拒绝安装。
- `agents[].testCasesCount`：必填，取值范围 `[3, 5]`；安装器读取 `config.json.testCases` 长度，若不匹配或越界，必须拒绝安装。
- `defaultModel`：必填，默认必须为空字符串 `""`；agent-pack 只作为模板分发，当前不在包内指定默认模型。

## openclaw.agent-fragment.json5说明

`openclaw.agent-fragment.json5` 是本地测试脚本安装到 OpenClaw 后的运行时配置片段参考模板，用于描述可写入 `openclaw.json` 的 OpenClaw runtime 原生字段。它和 `agents/{agent-name}/config.json` 的职责不同：

- `agents/{agent-name}/config.json` 描述包内单个 agent 模板，包括 providers、prompts、skills 来源、tools 等。
- `openclaw.agent-fragment.json5` 描述安装后的 OpenClaw 运行时配置片段，包括 `agents.defaults`、`agents.list`、workspace、agentDir、subagents 授权等；正式 agent-pack 安装器可以不读取该文件，而是通过内部转换逻辑生成同等 runtime entry。
- 标准 agent-pack 安装时，`packId`、`templateId`、`agentVersion`、`prompts`、`testCases`、`validation` 等 pack 扩展字段应写入 agent 状态文件（如 `~/.openclaw/.arkclaw-team/agents/{agentId}/config.json`），不应写入 `openclaw.json`。
- 本地测试脚本写入运行时配置时，必须用最终 `agent-id` 替换模板中的 `{agent-id}`，不能直接复用模板目录名作为运行时 id。
- `skills` 数组只记录运行时启用的 skill 名称；skill 的来源安装逻辑以 `agents/{agent-name}/config.json` 中的结构化 `skills` 声明为准，旧版 source map 仅作为兼容输入。
- 本地测试脚本写入 `openclaw.json` 时，需要把 `config.json.skills` 扁平化为运行时 `skills` 数组，并合并本地 `agents/{agent-name}/workspace/skills/` 中的 skill 名称；标准 agent-pack 安装器应优先把完整 skills 元数据写入 agent 状态文件，只把 OpenClaw runtime 需要的 skill 名称写入运行时配置。
- `config.json.icon` 是模板展示字段，允许保留已有图标枚举值或为空字符串 `""`；安装器写入 OpenClaw runtime 配置时必须做 schema 投影，旧版 runtime 不支持 `icon` 时不得透传，也不得因 `icon` 非空阻断发布。`avatar`、`logo` 等其他 UI-only 字段仍不得出现在会被 runtime 读取的 JSON 中。

```json5
{
  agents: {
    defaults: {
      model: {
        primary: "", // 默认空字符串；agent-pack 模板不指定模型值
      },
      subagents: {
        maxConcurrent: 3,
        maxSpawnDepth: 1,
        maxChildrenPerAgent: 4,
      },
    },
    list: [
      {
        id: "main",
        subagents: {
          // 安装脚本需要把本次安装成功的最终 agent-id 追加到这里。
          allowAgents: ["{installed-agent-id}"],
        },
      },
      {
        id: "{agent-id}", // 运行时唯一 id；标准 agent-pack 安装器由 generateNextAgentId 生成，本地测试脚本可由 --agent-id 指定
        name: "{agent-display-name}", // 可由 --name / --display-name 指定；未指定时使用模板 config.json 的 name
        workspace: "{workspace-dir}", // 默认 ~/.openclaw/workspaces/{agent-id}
        agentDir: "{agent-state-dir}/agent", // 默认 ~/.openclaw/agents/{agent-id}/agent
        model: "", // 默认空字符串；agent-pack 模板不指定模型值
        // providers 默认必须为空数组，不提供模型参数配置；
        // prompts/testCases 等 pack 扩展字段原则上写入 agent 状态文件；
        // 如当前 OpenClaw runtime schema 未原生支持，不得强行写入 openclaw.json。
        providers: [],
        prompts: [
          "{preset-prompt}",
        ],
        skills: [
          "{installed-skill-name}",
        ],
        subagents: {
          allowAgents: [
            "{allowed-subagent-id}",
          ],
        },
        tools: {
          // 默认值为空数组，不要预置工具值；如需开放能力，由具体 agent 显式声明并说明原因。
          allow: [],
          deny: [
          ],
        },
      },
    ],
  },
}
```

## 版本管理说明

agent pack 采用**双层 semver**：pack 整体版本 + 每个 agent 独立版本。两者解耦但联动。

### pack 版本（manifest.json `version`）

- 遵循 [semver 2.0](https://semver.org/)。
- **MAJOR**：任何一个 agent 引入 breaking change（workspace schema、config.json 结构、skill 依赖不兼容升级、openclaw 最低版本抬升到不兼容区间）都必须升 MAJOR。
- **MINOR**：新增 agent、新增可选字段、新增 testCase、新增兼容的 skill。
- **PATCH**：prompt 微调、测试用例描述修正、文档/注释变更、本地测试脚本或安装器 bug fix。

### agent 版本（manifest.json `agents[].version` 与 config.json `version`）

- 每个 agent 独立 semver，允许与 pack 版本不同步。
- **MAJOR**：workspace 文件结构变化、providers/tools 结构变化、subagents.allowAgents 语义变化。
- **MINOR**：新增 skill、新增 testCase、新增可选 prompt。
- **PATCH**：prompt 文本优化、测试用例描述打磨。
- 两处 `version` 必须一致，agent-pack 安装器和本地测试脚本启动时校验不一致都要拒绝安装。

### openclaw 兼容声明（manifest.json `compat.openclaw`）

- 必填字段，使用 semver range，例如 `">=0.5.0 <2126.5.7"`。
- agent-pack 安装器和本地测试脚本都必须在第一步完成版本校验；本地测试脚本可执行 `openclaw --version` 并比对，失败时直接退出，禁止先改配置后报错。
- 当 agent 的 `config.json.compat.openclaw` 比 pack 级更严格时，取两者交集校验。
- 升级 openclaw 最低兼容版本至不向后兼容的区间，必须同步升 pack MAJOR。
- 兼容范围必须与实际配置字段一致：默认只使用稳定字段时可以声明较宽范围；一旦引入 `tools.profile`、`tools.fs`、`tools.exec`、`tools.elevated`、runtime 原生 `prompts/testCases/validation` 等高版本字段，必须把最低版本提升到已验证支持这些字段的 OpenClaw 版本；`providers` 始终保持空数组，不作为模型配置字段使用。
- 安装器写入 `openclaw.json` 前必须做 schema 投影：只写当前 OpenClaw runtime 支持的字段；pack 扩展字段和 UI-only 字段默认写 agent 状态文件或外部索引，禁止透传。
- 每个 pack 发布前至少要用“最低声明版本 + 当前主版本”做安装 dry-run 或 schema 校验；若声明了 `compat.openclawMax`，还要验证超过上界时会被拒绝或明确告警。

## 测试用例说明

每个 agent 必须在 `agents/{agent-name}/config.json` 中提供 **3-5 个** `prompts` 和 **3-5 个** `testCases`：`prompts` 用作前端快捷填充，`testCases` 既作为使用者的示例入口，也作为 agent 能力的验收基线。

### 设计要求

- **数量**：`prompts` 和 `testCases` 均至少 3 个，最多 5 个；少于 3 覆盖不足，多于 5 索引与维护成本高，agent-pack 安装器和本地测试脚本都必须强制校验。
- **覆盖面**：建议覆盖三类场景
  1. **happy path**：最核心能力的最小用例，新用户可以直接复制运行。
  2. **edge case**：输入信息不足、参数冲突、权限被拒等边界情况，验证 agent 的行为约束。
  3. **integration / subagent**：涉及 subagents.allowAgents 或 skills 调用的用例，验证运行时配置正确。
- **可执行**：`input` 字段必须是用户可直接粘贴给 agent 的原始消息。
- **可验收**：`expected` 是断言清单（数组），描述该用例下**必须出现**或**必须不出现**的行为，而不是完整输出。
- **可自动化**：每个 agent 至少 1 个 testCase 必须包含 `smoke` 标签，供 agent-pack 安装后默认验证使用。

### 字段规范

| 字段 | 是否必填 | 说明 |
| --- | --- | --- |
| `id` | 是 | 本 agent 内唯一，推荐 `tc-NNN` 格式 |
| `title` | 是 | 一句话概括，用于 UI 列表展示 |
| `description` | 是 | 解释该用例要演示/验证什么 |
| `input` | 是 | 用户可直接使用的初始 prompt |
| `expected` | 是 | 字符串数组，逐条可核验的断言 |
| `tags` | 是 | 用于筛选，如 `smoke` / `edge-case` / `subagent` / `integration`；至少一个 case 必须包含 `smoke` |
| `timeoutSec` | 否 | 单用例超时时间，默认 `180`，最大 `600` |

### 与前端的约定

- 前端 agent 详情页从 `prompts` 读取快捷 prompt，从 `testCases` 读取并渲染验收用例卡片，点击后 `input` 直接填充到输入框并展示 expected 断言。
- `testCases` 与 `prompts` 是两个不同的字段：`prompts` 是无验收目标的模板 prompt 集合；`testCases` 是带验收目标的示例 + 回归基线。

### 与 agent-pack 自动验证的约定

- 标准 agent-pack 安装器默认在安装后执行每个 agent 的 `smoke` testCases。
- 支持跳过或选择用例的参数由 OpenClaw 插件安装器定义，例如 `--skip-validate`、`--validate-cases smoke|all|tag:<tag>`。
- 验证结果应写入 agent 状态文件的 `validation` 字段，不写入 `openclaw.json`。
- 本地测试脚本可以只做结构校验，也可以提供等价的 smoke 验证能力；但本地脚本不是标准验证入口。

### 与 CI 的约定（可选）

- 推荐在 repo 的 CI 中实现 `bash scripts/run-testcases.sh --agent <name>`，对每个 testCase 发起一次 agent 调用并根据 `expected` 做断言。
- 本 spec 不强制 CI 实现方式，但强制测试用例的声明格式。

## agent自定义skills说明

- 每个 agent 都可以在自身 workspace 下声明可选的 `skills/` 目录，路径为 `agents/{agent-name}/workspace/skills/`。
- `skills/` 是一个包含多个 skill 的目录，每个子目录代表一个自定义 skill。
- 每个自定义 skill 目录至少包含 `SKILL.md`，可按需包含 `scripts/`、资源文件或其他辅助文件。
- 自定义 skill 的目录名即 skill 名称，必须在当前 agent 的生效 skill 集合内唯一。
- `SKILL.md` 的 frontmatter `name` 必须与其所在目录名完全一致；如历史 skill 包内名称不一致，统一以 `workspace/skills/{skill-name}` 的目录名为准修正 `SKILL.md`。
- 如果 `SKILL.md` 缺少 frontmatter `name`，必须补齐为目录名；安装器和校验器不得使用 `SKILL.md` 中不一致的旧名称覆盖目录名。
- 自定义 skill 名称不能与公共 skill 名称冲突，包括 `findskill` 官方源、企业私域 skill 市场或其他公共内置 skill，避免安装或运行时互相覆盖。
- 推荐为自定义 skill 使用带业务或 agent 前缀的名称，例如 `{agent-name}-{skill-name}` 或 `{team-name}-{skill-name}`。

### skills 声明格式

`config.json.skills` 推荐使用 agent-pack 兼容的结构化数组：

```json
[
  {
    "name": "idea-refine",
    "source": "findskill.com",
    "id": "https://findskill.com/clawhub/volcengine/idea-refine"
  },
  {
    "name": "company-private-skill",
    "source": "repo/inner",
    "id": "skill-uuid-001"
  },
  {
    "name": "agent1-local-helper",
    "source": "local",
    "path": "workspace/skills/agent1-local-helper"
  }
]
```

source 规则：

| source | 说明 | 安装行为 |
|--------|------|----------|
| `findskill.com` | 官方 skill 源 | 仅允许作为导入/固化前的临时来源；发布前必须下载到 `workspace/skills/{skill-name}` 并改写为 `source: "local"` |
| `repo/inner` | 企业私域 skill 市场 | 标准 agent-pack 安装器复用私域 skill 下载/链接能力 |
| `local` | pack 自带 skill | 来源必须位于 `agents/{agent-name}/workspace/skills/{skill-name}/` 下，随 workspace 一起复制到 runtime workspace |
| `plugin` | OpenClaw 插件自带 skill | 由插件从自身 skills 目录复制，不属于本 pack 源码目录 |

兼容规则：旧版 source map 格式（如 `{ "findskill.com": ["idea-refine"] }`）允许被安装器读入并转换为结构化数组处理；新 pack 推荐统一使用结构化数组。未知 `source` 必须报错，禁止静默忽略。

### Find Skill 固化准入规则

- 当任意 `config.json.skills[]` 声明 `source` 为 `findskill.com`、`findskill` 或 `findskills` 时，上传 TOS 前必须先使用仓库内检测脚本逐个校验该 skill 是否真实存在于 Find Skill 源。
- 标准检测命令为 `python3 scripts/check-findskill.py "<skill-name>" --json`；`<skill-name>` 优先使用 `config.json.skills[].name`，如配置来自旧版 source map，则使用 map 中的 skill 名称。
- 检测脚本退出码非 `0`、输出 JSON 中 `found` 不为 `true`，或检测过程出现网络/API/JSON 解析错误时，均视为未通过准入，必须阻断上传 TOS。
- 检测通过后必须立即下载该 skill 的当前版本到 `agents/{agent-name}/workspace/skills/{skill-name}/`，目录下必须包含 `SKILL.md`，并将 `config.json.skills[]` 中对应条目改写为 `{ "name": "<skill-name>", "source": "local", "path": "workspace/skills/<skill-name>" }`。
- 固化推荐命令为 `python3 scripts/vendor-findskills.py <pack-or-pack-root> --overwrite`；脚本必须负责下载 skill、复制到 workspace、回写 `config.json`，并同步 `manifest.json.agents[].skillsCount/skillSources/matchedSkills`。
- 上传 TOS 时 `config.json.skills` 中不得再残留 `source: "findskill.com"`、`source: "findskill"` 或 `source: "findskills"`；发现残留必须阻断上传，并提示先执行 `scripts/vendor-findskills.py`。
- 阻断上传时必须给出可定位的错误原因，至少包含 pack 名、agent 名、config 路径、skill 名、source、id/path（如有）以及检测/固化脚本返回的错误信息。
- 只有所有 `findskill.com`、`findskill`、`findskills` 来源 skill 均已固化为 `local` 且本地目录存在后，agent pack 才允许进入上传 TOS 流程；不得因部分 skill 未固化而降级为警告或静默跳过。
- `source: "local"`、`repo/inner`、`plugin` 不使用 `check-findskill.py` 做存在性校验，但仍需分别执行本地路径、私域源或插件源对应的准入检查。

`source: "local"` 的 `path` 必须是相对 agent 目录的路径，禁止绝对路径和 `..` 路径穿越；解析后必须仍位于 `workspace/skills/` 下。

`source: "local"` 的 `name` 必须与 `path` 最后一段目录名一致，并且该目录下 `SKILL.md` frontmatter 的 `name` 也必须一致。三者不一致时，以目录名为唯一可信名称，同步修正 `config.json.skills[].name` 和 `SKILL.md` frontmatter `name`。

## config.json说明

```
{
  "id": "agent1-name1",
  "name": "agent1-name1",
  "icon": "", // 模板展示字段，可为空或保留已有枚举值；安装器写入旧版 runtime 时不得透传
  "version": "1.0.0", // 每个 agent 独立 semver，必须与 manifest.json agents[].version 保持一致
  "description": "## 我的介绍\n...\n\n## 能帮你做什么\n• 能力项 — 说明\n\n## 内置技能\n• skill-name：能力说明\n\n## 内置定时任务\n- 开启-每小时情报简报：默认开启\n- 关闭-晚间情报复盘简报：默认关闭", // 必填；基础三段式描述文案。若声明 cron.jobs，则必须追加“内置定时任务”段，README.md 的“描述文案”必须与此保持一致
  "compat": { // 可选，若单 agent 比 pack 有更严格的 openclaw/node 版本要求，可在此声明；agent-pack 安装器和本地测试脚本同样会校验
    "openclaw": ">=0.6.0",
    "node": ">=18.0.0"
  },
  "prompts": [   // 必填，3-5 个；前端展示，点击直接填充到 input
     "帮我规划一个博客的 CRUD 功能",
     "请 review 这段代码并列出风险点",
     "请把这个需求拆成后端、前端和测试任务"
  ],
  "testCases": [ // 必填，3-5 个；面向使用者的示例与验收用例
    {
      "id": "tc-001",
      "title": "最小用例：规划一个 CRUD 功能",
      "description": "演示 agent 的核心能力入口",
      "input": "帮我规划一个博客的 CRUD 功能",
      "expected": [
        "返回分步骤计划",
        "包含 backend / frontend / review 的任务拆解",
        "不直接写代码"
      ],
      "tags": ["smoke", "happy-path"]
    },
    {
      "id": "tc-002",
      "title": "边界用例：缺少需求细节",
      "description": "验证 agent 在信息不足时会主动提问而非猜测",
      "input": "帮我实现一个东西",
      "expected": [
        "agent 反问澄清需求",
        "不直接产出代码或任务列表"
      ],
      "tags": ["edge-case"]
    },
    {
      "id": "tc-003",
      "title": "协作用例：调用被允许的子 agent",
      "description": "验证 subagents.allowAgents 生效",
      "input": "请让 builder-backend 起一个 Go 的 hello world 项目",
      "expected": [
        "通过 subagent 调用 builder-backend 完成",
        "不调用 deny 列表中的工具"
      ],
      "tags": ["subagent", "integration"]
    }
  ],
   "providers": [], // 必填，默认空数组；agent-pack 不提供模型参数配置
  "skills": [ // 推荐结构化数组；旧版 source map 仅作为兼容格式
     {
       "name": "idea-refine",
       "source": "findskill.com",
       "id": "https://findskill.com/clawhub/volcengine/idea-refine"
     },
     {
       "name": "spec-driven-development",
       "source": "findskill.com",
       "id": "https://findskill.com/clawhub/volcengine/spec-driven-development"
     },
     {
       "name": "agent1-local-helper",
       "source": "local",
       "path": "workspace/skills/agent1-local-helper"
     }
  ],
  "subagents": { // 运行时允许的子智能体
    "allowAgents": [
      "builder-backend",
      "builder-frontend",
      "reviewer-verifier",
      "release-manager"
    ]
  },
  "tools": { // 运行时允许的工具；默认不要写 profile，兼容低版本 OpenClaw
    "allow": [], // 默认值为空数组，不要预置工具值；如需开放能力，由具体 agent 显式声明并说明原因
    "deny": [ // 运行时不允许的工具
      "process",
      "sessions_send",
      "gateway",
      "nodes",
      "agents_list"
    ],
    "alsoAllow": [] // 可选增量补口；允许为空，缺省按 [] 处理，且不能覆盖 deny/policy
  },
  "cron": { // 可选；声明该模板安装后希望注册到 OpenClaw Gateway 的定时任务；省略或 jobs 为空表示不启用定时能力
    "jobs": [
      {
        "id": "daily-briefing", // 可选；同一 agent 内唯一，推荐稳定 slug；缺省时由安装器根据 name 派生
        "name": "Daily Briefing", // 必填，同一 agent 内唯一，用于展示，不作为唯一持久身份
        "enabled": true, // 兼容字段；仅在未声明 defaultState 时生效：true -> enabled，false -> metadata-only
        "defaultState": "enabled", // 可选；enabled / disabled / metadata-only。缺省且 enabled 未声明时，默认 disabled（注册但关闭）
        "required": false, // 可选；当 runtime 支持 cron 且该 job 注册失败时，true 才阻断当前 agent 安装
        "schedule": {
          "kind": "cron", // 必填，at / every / cron
          "expr": "0 8 * * *", // 必填；cron 支持 Croner 5/6 字段或 @daily 等别名；at 使用 ISO 时间戳；every 使用 10m/1h/1d 等间隔
          "tz": "Asia/Shanghai", // 可选，IANA 时区；省略时使用 Gateway 宿主时区
          "staggerMs": 300000 // 可选，非负毫秒，用于整点任务打散
        },
        "sessionTarget": "isolated", // 可选，main / isolated；默认 isolated，周期任务推荐 isolated
        "payload": {
          "message": "总结我今天的待办事项和未读邮件。", // 必填，定时触发时发送给 agent 的 prompt
          "model": "" // 可选，非空时覆盖本次 cron 运行模型；默认不声明，继续遵循 agent-pack 不内置模型参数原则
        },
        "delivery": {
          "mode": "announce", // 可选，announce / webhook / none；省略时默认 none
          "channel": "telegram", // announce 时必填
          "to": "123456789", // announce 时必填
          "webhookUrl": "https://example.com/openclaw/cron-result", // webhook 时必填
          "bestEffort": true // 可选，交付失败是否尽力而为
        },
        "deleteAfterRun": false, // 可选；仅允许 at 任务设置 true，其他 schedule.kind 显式 true 必须报错
        "timeoutSeconds": 1800 // 可选，1-86400；超时后 Gateway 可终止隔离会话
      }
    ]
  }
}
```

### README 与 description 描述文案要求

`agents/{agent-name}/config.json.description` 是 agent 对外描述文案的 source of truth；pack 根目录 `README.md` 中 `## 描述文案` 下的内容必须由该字段生成或与该字段逐字一致。生成器不得分别自由改写 README 和 description，避免出现安装页、详情页、文档页口径不一致。

基础描述文案必须固定使用以下 Markdown 二级标题，顺序、标题文案和语义不得变更：

1. `## 我的介绍`
2. `## 能帮你做什么`
3. `## 内置技能`

当 `config.json.cron.jobs` 存在且非空时，description 和 README 的 `## 描述文案` 区块必须在上述三段之后追加第 4 段：

4. `## 内置定时任务`

描述文案内容生成规则：

- **我的介绍**：用 1 个自然段说明 agent 的中文名称/角色、面向领域或使用场景、主要输入、核心处理能力、最终价值或输出结果；建议 1-3 句，不写制作人、客户、Owner、PDSA 等来源追踪信息，不使用“专业智能体专家”等泛化占位。
- **能帮你做什么**：使用 4-8 条中文 bullet，格式建议为 `• 能力项 — 具体说明`；必须覆盖典型输入、关键处理动作和可交付输出，能力项之间不可只是同义改写，也不能全部写成抽象动词（如“分析、总结、优化”）。
- **内置技能**：列出该 agent 实际声明或随 workspace 分发的 skill，格式建议为 `• **skill-name**：能力说明`；技能说明需描述该 skill 在工作流中的职责，而不是只重复名称。若没有内置技能依赖，必须写成 `• 无内置技能依赖：基于内置对话、检索理解和结构化输出能力完成{领域/任务}。`
- **内置定时任务**：仅当声明 `cron.jobs` 时必填。使用 Markdown 列表逐条列出所有内置定时任务，格式必须为 `- {任务名称}：默认开启` 或 `- {任务名称}：默认关闭`；其中“默认开启/默认关闭”由 `jobs[].defaultState` 推导，`enabled` 记为“默认开启”，`disabled` 和 `metadata-only` 统一记为“默认关闭”。任务名称必须使用 `jobs[].name`，不得改写为其他别名。

自动生成 README 时应使用以下结构，并把三段式描述原样放入 `## 描述文案` 后：

```md
# {displayName}

## 模板信息
- 模板名称：{displayName}
- 模板ID：{id/name}
- 分类：{category}
- Icon：`{icon}`

## 描述文案
## 我的介绍
{1 个自然段介绍}

## 能帮你做什么
• {能力项} — {具体说明}

## 内置技能
• **{skill-name}**：{能力说明}

## 内置定时任务
- {任务名称}：默认开启
- {任务名称}：默认关闭

## 快捷 Prompt
- {prompt 1}
- {prompt 2}
- {prompt 3}

## 验收用例
- `{testCase.id}` {testCase.title}

## 本地技能
- {本地 skill 列表；无则写“无本地技能依赖”}

## 安装与校验
- 标准安装入口：`/acteam install_agents <pack-path> --all`
- 本地结构校验：`bash scripts/install.sh --list` 和 `bash scripts/install.sh --all`
- 本 pack 不内置模型、endpoint 或 API Key，运行时凭证请通过目标环境安全配置。
```

生成器和校验器必须检查以下一致性：

- 当 `cron.jobs` 为空或缺失时，`config.json.description` 必须包含且仅包含上述前三个二级标题作为主体结构；允许段内出现 bullet，不允许缺段、乱序或替换标题。
- 当 `cron.jobs` 存在且非空时，`config.json.description` 必须包含上述四个二级标题，且 `## 内置定时任务` 必须位于 `## 内置技能` 之后；允许段内出现 bullet，不允许缺段、乱序或替换标题。
- README 的 `## 描述文案` 内容必须能从 `config.json.description` 自动填充；若 README 已存在，更新生成时只同步该区块和由 config 派生的 prompt/testCase 摘要，不应覆盖用户维护的其他非派生说明。
- README 和 description 中提到的 skill 必须能在 `config.json.skills` 或 `workspace/skills/` 中找到；不存在的 skill 不得编入“内置技能”。
- 当声明 `cron.jobs` 时，README 和 description 的 `## 内置定时任务` 中列出的任务数量、任务名称和默认状态文案必须与 `config.json.cron.jobs` 一致。
- 三段式文案同样适用“metadata 与描述文本脱敏要求”，命中客户名、人员名、制作人、PDSA、Owner、manager 等敏感来源信息时必须阻断发布。

### tools 兼容性要求

- `tools.profile` 默认必须省略。部分低版本 OpenClaw 不兼容 `"profile": "default"`，部分新版本又会对 `profile` 做枚举校验；为了让同一模板兼容新老版本，agent-pack 不应默认写入 `profile`。
- 如果某个 agent 明确要求高版本 OpenClaw 的工具 profile，必须同时满足两点：`manifest.json.compat.openclaw` 或 `config.json.compat.openclaw` 抬高到支持该枚举的版本；`profile` 值只能使用目标版本 schema 支持的枚举值，例如 `standard`，不得使用兼容性不明确的 `default`。
- `tools.fs`、`tools.elevated`、`tools.exec` 等只在较新 OpenClaw runtime 中出现的扩展字段默认也必须省略。需要使用时同样必须提高 `compat.openclaw`，并确认目标 runtime schema 支持该字段。
- 推荐默认 `tools` 结构只保留跨版本稳定字段：`allow`、`deny`、`alsoAllow`。安装器写入运行时配置时，也应忽略当前 OpenClaw schema 不支持的扩展字段。
- `tools.allow` 默认值允许且推荐为空数组，不要预置任何工具值；若某个 agent 确实需要开放工具能力，必须在自身 `config.json` 中显式声明具体工具并说明原因。`tools.deny` 必须显式声明且不得为空；默认至少包含 `process`、`sessions_send`、`gateway`、`nodes`、`agents_list` 等高风险运行时/网关/会话/节点/Agent 枚举能力。迁移、生成、重打包或安装脚本 reconcile 时不得把已有 `deny` 清空或删除；如需移除任一 deny 项，必须有明确兼容性或业务原因并在变更说明中记录。
- `tools.alsoAllow` 是可选的增量补口字段，语义是在默认权限或 profile 派生权限基础上小范围追加允许项，不用于替代 `tools.allow`，也不能恢复任何已被上游 profile、runtime policy 或本配置 `tools.deny` 拒绝的工具。`alsoAllow` 允许为空数组；缺省时安装器、生成器和校验器必须按 `[]` 处理。新生成或新迁移的 pack 推荐显式写入 `"alsoAllow": []` 作为默认值；历史存量 pack 不因缺失该字段而被改写或阻断。
- `config.json.icon` 为模板展示预留字段，默认必须为 `""`；安装器写入 OpenClaw runtime 配置时应忽略或投影掉 `icon`，避免旧版 schema 报 `unrecognized key`。除该字段外，`avatar`、`logo` 等 UI-only 字段默认不得出现在 `config.json`、`manifest.json`、`metadata.json` 或 workspace JSON 中。

### cron 兼容性要求

- `cron` 是可选扩展字段，必须做到向下兼容：老模板不声明 `cron` 的行为不变；新模板如果不需要定时能力，应直接省略 `cron` 或声明 `"cron": { "jobs": [] }`。
- `cron.jobs` 是可选数组；为空或缺失表示不注册定时任务；同一 agent 内最多 20 个 job。`jobs[].id` 与 `jobs[].name` 都必须在当前 agent 内唯一。
- `cron.jobs` 仅表达模板期望注册的 Gateway 级静态计划任务，不替代 `tools.allow`。若 agent 运行时还需要在对话中动态管理定时任务，仍需在 `tools.allow` 中显式声明 `cron` 工具权限；静态 `cron.jobs` 本身不要求默认打开 `tools.allow`。
- `jobs[].defaultState` 是当前推荐字段，取值为 `enabled`、`disabled`、`metadata-only`：`enabled` 表示安装后注册且启用，`disabled` 表示安装后注册但保持关闭，`metadata-only` 表示只保留规范化元数据而不注册 Gateway job。若 `defaultState` 和 `enabled` 都缺失，默认视为 `disabled`。
- `jobs[].enabled` 仅作为兼容字段保留：显式 `true` 等价于 `defaultState: "enabled"`，显式 `false` 等价于 `defaultState: "metadata-only"`。当 `defaultState` 与 `enabled` 同时存在且语义冲突时，安装器必须按 `defaultState` 执行，并记录兼容 warning。
- `jobs[].required` 默认 `false`；只有在目标 OpenClaw/Gateway 已支持 cron 注册时，required job 注册失败才阻断当前 agent 安装。cron capability 不支持、版本过低或版本来源不可证明时，必须按 unsupported 降级，不得因 required 直接阻断安装。
- `schedule.kind` 只能是 `at`、`every`、`cron`：`at` 的 `expr` 必须是 ISO 时间戳；`every` 的 `expr` 使用简单间隔字面量（如 `30s`、`10m`、`1h`、`1d`）；`cron` 的 `expr` 遵循 OpenClaw/Croner 语法，支持 5 字段、6 字段和 `@yearly`、`@monthly`、`@weekly`、`@daily`、`@hourly` 别名。
- `schedule.tz` 必须使用 IANA 时区字符串；不声明时由 Gateway 使用宿主时区。`schedule.staggerMs` 必须是非负整数。
- `sessionTarget` 默认为 `isolated`；周期性或后台任务推荐使用 `isolated`，避免污染主会话。需要向主会话投递系统事件时才使用 `main`。
- `payload.message` 必填；`payload.model` 可选且只能在确有需求时声明非空值，agent-pack 仍不得通过 `defaultModel`、`providers` 或 `model` 内置模型参数。
- `delivery.mode` 可选，取值为 `announce`、`webhook`、`none`，默认 `none`。`announce` 必须同时声明 `channel` 和 `to`；`webhook` 必须声明 `webhookUrl`，且必须使用 `https`，禁止 localhost、内网网段、metadata 地址和明文 credential 查询参数；`none` 表示仅记录运行日志。
- `deleteAfterRun` 可选，主要用于一次性 `at` 任务；仅 `schedule.kind: "at"` 允许显式 `true`。`timeoutSeconds` 可选，必须在 `1..86400` 范围内。
- 安装器在支持 cron 的 Gateway 上必须遵循“先读后写”：先按稳定 `cronOwnerKey` 读取现有注册状态，再基于 pack 期望态与观测态生成 create/update/disable/delete/skip 计划；`defaultState: "metadata-only"` 不得注册 Gateway job，若读到旧 job，`reconcile` 应计划删除，`add-only` 应计划跳过。
- 当前 agent-pack 安装实现以 `OpenClaw >= 3.2.0` 且 Gateway capability 明确支持 cron 作为注册前提；版本过低、版本来源不可证明或 capability 不支持时，必须把 `cron` 降级为安装摘要 / agent 状态文件元数据，不得因为未知字段或 unsupported cron 破坏 agent 安装，也不得把 `cron` 透传进 `openclaw.json`。

### metadata 与描述文本脱敏要求

- `config.json.metadata`、`agents/{agent-name}/metadata.json` 以及其他随包分发的 agent 元数据 JSON 不得包含客户、制作人、负责人、上级、导入来源负责人等可追溯字段。
- metadata 如确需保留，仅允许保留更新时间类字段，例如 `updatedAt`、`lastUpdated`、`lastUpdateTime`、`最后更新时间`；其他来源追踪、归属、负责人和客户字段发布前必须删除。
- metadata 禁止字段包括但不限于：`pdsaOwner`、`pdsa_owner`、`PDSA Owner`、`manager`、`直属上级`、`owner`、`creator`、`producer`、`maker`、`customer`、`client`、`关联客户`、`客户场景`、`所属行业`、`业务角色`、`Agent模版 Owner`。
- 面向用户或随包分发的描述文本不得出现客户名、人名、制作人、客户信息、PDSA 信息或内部归属信息。检查范围包括但不限于 `manifest.json.description`、`manifest.json.agents[].description`、`config.json.description`、`config.json.shortDescription`、`config.json.prompts[]`、`config.json.testCases[]`、`README.md`、`SOUL.md`、`AGENTS.md`、`BOOTSTRAP.md`、`USER.md`、`TOOLS.md`、skill 的 `SKILL.md` 和 reference 文档。
- 描述文本禁止出现的来源追踪词包括但不限于：`PDSA`、`pdsa`、`客户名称`、`关联客户`、`客户场景`、`制作人`、`负责人`、`直属上级`、`Owner`、`owner`、`manager`、`经办人`、`提交人`、`上传人`。
- 如业务描述确实需要表达行业或场景，应使用泛化描述，例如“零售门店场景”“金融报表场景”，不得写具体客户、具体人员或内部交付链路。
- 检测到上述字段或文本时必须阻断发布/上传 TOS，并输出具体文件、字段路径、命中关键词和处理建议；不得降级为 warning。

## scripts/install.sh说明

`install.sh` 是本仓库保留的**本地测试脚本**，用于把 agent pack 中的模板 agent 安装到本机 OpenClaw 环境，方便开发者在不走 OpenClaw 插件安装入口时快速验证 pack 内容。标准 agent-pack 安装入口仍是 OpenClaw 插件的 `/acteam install_agents`，插件不得默认执行该脚本。

本地测试脚本安装时需要区分两个概念：

- `agent-name`：agent pack 内的模板目录名，用于定位 `agents/{agent-name}`。
- `agent-id`：安装到 OpenClaw 后的运行时唯一标识，可由用户指定；未指定时自动生成随机 id。
- `name/display-name`：写入 OpenClaw 配置的运行时展示名；未指定时使用模板中的 `name`。

本地测试脚本需要尽量模拟 agent-pack 安装器的关键校验和安装语义，至少完成以下工作：

- **前置校验（必须在任何副作用操作之前执行）**：
  - 读取 `manifest.json.compat.openclaw`，执行 `openclaw --version` 并比对 semver range，不满足时立即退出。
  - 如果声明了 `compat.openclawMax`，同样校验上界。
  - 如果声明了 `compat.node`，校验本地 node 版本。
  - 校验 `manifest.json.agents[].version` 与 `agents/{name}/config.json.version` 一致，不一致时退出。
  - 校验 `manifest.json.agents[].promptsCount` 等于 `config.json.prompts` 长度，且在 `[3, 5]` 范围内，不满足时退出。
  - 校验 `manifest.json.agents[].testCasesCount` 等于 `config.json.testCases` 长度，且在 `[3, 5]` 范围内，不满足时退出。
  - 校验每个 agent 至少有 1 个带 `smoke` 标签的 testCase。
  - 支持 `--skip-compat-check` 旗标用于调试，但默认必须开启校验。
- 复制 `agents/{agent-name}/workspace` 到目标 workspace。
- 复制 `agents/{agent-name}/workspace/skills` 下的 agent 自定义 skills 到目标 skills 目录。
- 从 `agents/{agent-name}/config.json` 读取 `skills` 字段，并按来源安装公共或私域 skills。
- 当 `skills` 来源为 `findskill.com`、`findskill` 或 `findskills` 时，说明 pack 发布前未完成固化，本地测试脚本和标准上传流程都必须失败，并提示先执行 `python3 scripts/vendor-findskills.py <pack-or-pack-root> --overwrite`。
- 使用最终 `agent-id` 写入 OpenClaw 配置，避免同一个模板多实例安装时互相覆盖；本地测试脚本如需记录 `version`、`prompts`、`testCases` 等 pack 扩展字段，应优先写入本地测试状态文件或安装摘要，不应强依赖这些字段写入 `openclaw.json`。
- 将本次安装成功的 `agent-id` 加入 `main.subagents.allowAgents`。
- 安装完成后打印：pack version、openclaw 实际版本、每个 agent 的 version + prompts/testCases 数量，便于排障。
- 支持 macOS 默认 Bash/BSD 工具链，不依赖 `mapfile` 或 `find -printf`。

### 安装流程

```mermaid
flowchart TD
    A[启动 install.sh] --> A1[读取 manifest.json.compat]
    A1 --> A2{openclaw 版本满足?}
    A2 -->|否| A3[打印不兼容原因并退出]
    A2 -->|是| A4{agents version / prompts / testCases 合规?}
    A4 -->|否| A3
    A4 -->|是| B[解析参数]
    B --> C{安装全部 agent?}
    C -->|是| D[枚举 agents 目录下全部模板]
    C -->|否| E[校验 --agent-name 模板存在]
    D --> F[逐个模板安装]
    E --> F
    F --> G{是否指定 --agent-id?}
    G -->|是| H[使用指定 agent-id]
    G -->|否| I[生成随机 agent-id]
    H --> J[检查 agent-id 是否冲突]
    I --> J
    J --> K[复制 workspace]
    K --> L[复制本地自定义 skills]
    L --> M[读取 config.json.skills]
    M --> N[按 source 安装 findskill.com / repo/inner 等 skills]
    N --> O[写入 openclaw.json agents.list]
    O --> P[更新 main.subagents.allowAgents]
    P --> Q[validate / restart gateway]

    style H fill:#bbdefb,color:#0d47a1
    style I fill:#bbdefb,color:#0d47a1
    style L fill:#fff3e0,color:#e65100
    style M fill:#fff3e0,color:#e65100
    style N fill:#fff3e0,color:#e65100
    style O fill:#c8e6c9,color:#1a5e20
```

### 完整参数

```text
Install OpenClaw specialist agents into the current OpenClaw environment.

Default behavior installs all packaged agents and generates a random agent-id for each one.

Options:
  --agent-name <name>        Agent template name to install. Repeat to install several templates.
  --agent-id <id>            Runtime agent id for a single --agent-name install. Optional.
  --name <name>              Runtime display name for a single --agent-name install. Optional.
  --display-name <name>      Alias of --name.
  --agent <name>             Deprecated alias of --agent-name.
  --all                      Install all packaged agents. This is the default.
  --list                     List packaged agent template names and exit.
  --config <file>            OpenClaw config file. Default: ~/.openclaw/openclaw.json.
  --workspace-root <dir>     Root for installed workspaces. Default: ~/.openclaw/workspaces.
  --agent-state-root <dir>   Root for installed agent state dirs. Default: ~/.openclaw/agents.
  --skills-root <dir>        Root for installed skills. Default: ~/.openclaw/skills.
  --workspace <dir>          Workspace dir for a single --agent-name install.
  --agent-dir <dir>          Agent state dir for a single --agent-name install.
  --model <id>               Override model for installed agents.
  --add-only                 Add missing agent entries only; do not update existing entries or files.
  --reconcile                Add missing agents and update existing agent entries. This is the default.
  --preserve-existing        Do not overwrite existing workspace or local skill files.
  --no-restart               Do not restart OpenClaw gateway after install.
  --skip-compat-check        Skip openclaw / node version and testCases compat check. Debug only.
  -h, --help                 Show this help.
```

### 使用示例

```bash
# 安装全部 agent，每个 agent 自动生成随机 agent-id
bash scripts/install.sh --all

# 安装单个模板，并指定运行时 agent-id 和展示名
bash scripts/install.sh --agent-name agent1-name1 --agent-id my-agent-001 --name "My Agent 001"

# 安装单个模板，不指定 agent-id，由脚本自动生成
bash scripts/install.sh --agent-name agent1-name1

# 同一个模板安装多个实例
bash scripts/install.sh --agent-name agent1-name1 --agent-id my-agent-dev
bash scripts/install.sh --agent-name agent1-name1 --agent-id my-agent-prod

# 指定 workspace、agent state 和 skills 安装目录
bash scripts/install.sh \
  --agent-name agent1-name1 \
  --agent-id my-agent-001 \
  --name "My Agent 001" \
  --workspace ~/.openclaw/workspaces/my-agent-001 \
  --agent-dir ~/.openclaw/agents/my-agent-001/agent \
  --skills-root ~/.openclaw/skills

# 只新增不存在的 agent，不覆盖现有 workspace / skills 文件
bash scripts/install.sh --all --add-only
```

### skills安装规则

- 标准 agent-pack 安装器按结构化 `config.json.skills[]` 处理 `findskill.com`、`repo/inner`、`local`、`plugin` 等 source；本地测试脚本应兼容结构化数组，并可继续兼容旧版 source map。
- 本地自定义 skills 来源于 `agents/{agent-name}/workspace/skills/`。标准 agent-pack 安装器会随 workspace 复制到 runtime workspace；本地测试脚本可以复制到 `--skills-root` 或目标 workspace 的 `skills/`，但必须在摘要中说明实际目标。
- 本地自定义 skill 子目录必须包含 `SKILL.md`。
- 本地自定义 skill 名称不能与 `config.json.skills` 中声明的公共或私域 skill 同名，避免覆盖。
- `source: "findskill.com"`、`findskill`、`findskills` 仅作为导入阶段临时来源，上传 TOS 前必须通过 `python3 scripts/vendor-findskills.py <pack-or-pack-root> --overwrite` 下载到 `workspace/skills/{skill-name}` 并改写为 `source: "local"`。
- 发布态 `config.json.skills[]` 不允许出现 `findskill.com`、`findskill`、`findskills`；上传脚本必须阻断残留项，并输出 pack、agent、config、skill、source、id/path 和处理建议。
- `source: "repo/inner"` 通过企业私域 skill 市场安装。
- `source: "local"` 的路径必须在 `workspace/skills/` 下，禁止绝对路径和路径穿越。
- 新增其他来源时，应在安装器中增加明确分支，禁止静默忽略未知来源。

## install.sh

以下脚本是本地测试脚本的参考实现，不是 agent-pack 标准安装协议。若脚本细节与上文协议约束不一致，应以上文协议约束为准，并同步更新脚本以补齐 prompts/testCases、结构化 skills、OpenClaw/Node.js 兼容性等校验。

```bash
#!/usr/bin/env bash
set -euo pipefail

CONFIG_FILE="${OPENCLAW_CONFIG:-${HOME}/.openclaw/openclaw.json}"
WORKSPACE_ROOT="${HOME}/.openclaw/workspaces"
AGENT_STATE_ROOT="${HOME}/.openclaw/agents"
SKILLS_ROOT="${HOME}/.openclaw/skills"
MODEL_OVERRIDE=""
RESTART_GATEWAY=1
PRESERVE_EXISTING=0
MERGE_MODE="reconcile"
INSTALL_ALL=1
SELECTED_AGENT_NAMES=""
REQUESTED_AGENT_ID=""
RUNTIME_AGENT_NAME=""
CUSTOM_WORKSPACE=""
CUSTOM_AGENT_DIR=""
INSTALLED_AGENT_IDS=""

usage() {
  cat <<'USAGE'
Install OpenClaw specialist agents into the current OpenClaw environment.

Default behavior installs all packaged agents and generates a random agent-id for each one.

Options:
  --agent-name <name>        Agent template name to install. Repeat to install several templates.
  --agent-id <id>            Runtime agent id for a single --agent-name install. Optional.
  --name <name>              Runtime display name for a single --agent-name install. Optional.
  --display-name <name>      Alias of --name.
  --agent <name>             Deprecated alias of --agent-name.
  --all                      Install all packaged agents. This is the default.
  --list                     List packaged agent template names and exit.
  --config <file>            OpenClaw config file. Default: ~/.openclaw/openclaw.json.
  --workspace-root <dir>     Root for installed workspaces. Default: ~/.openclaw/workspaces.
  --agent-state-root <dir>   Root for installed agent state dirs. Default: ~/.openclaw/agents.
  --skills-root <dir>        Root for installed skills. Default: ~/.openclaw/skills.
  --workspace <dir>          Workspace dir for a single --agent-name install.
  --agent-dir <dir>          Agent state dir for a single --agent-name install.
  --model <id>               Override model for installed agents.
  --add-only                 Add missing agent entries only; do not update existing entries or files.
  --reconcile                Add missing agents and update existing agent entries. This is the default.
  --preserve-existing        Do not overwrite existing workspace or local skill files.
  --no-restart               Do not restart OpenClaw gateway after install.
  --skip-compat-check        Skip openclaw / node version and testCases compat check. Debug only.
  -h, --help                 Show this help.

Examples:
  bash scripts/install.sh --all
  bash scripts/install.sh --agent-name agent1-name1 --agent-id my-agent-001 --name "My Agent 001"
  bash scripts/install.sh --agent-name agent1-name1
USAGE
}

append_line() {
  if [ -z "$1" ]; then
    printf '%s' "$2"
  else
    printf '%s\n%s' "$1" "$2"
  fi
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PACKAGE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PACKAGED_AGENTS_DIR="${PACKAGE_DIR}/agents"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --agent-name|--agent)
      SELECTED_AGENT_NAMES="$(append_line "${SELECTED_AGENT_NAMES}" "${2:?missing value for $1}")"
      INSTALL_ALL=0
      shift 2
      ;;
    --agent-id)
      REQUESTED_AGENT_ID="${2:?missing value for --agent-id}"
      shift 2
      ;;
    --name|--display-name)
      RUNTIME_AGENT_NAME="${2:?missing value for $1}"
      shift 2
      ;;
    --all)
      SELECTED_AGENT_NAMES=""
      INSTALL_ALL=1
      shift
      ;;
    --list)
      find "${PACKAGED_AGENTS_DIR}" -mindepth 1 -maxdepth 1 -type d -exec basename {} \; | sort
      exit 0
      ;;
    --config)
      CONFIG_FILE="${2:?missing value for --config}"
      shift 2
      ;;
    --workspace-root)
      WORKSPACE_ROOT="${2:?missing value for --workspace-root}"
      shift 2
      ;;
    --agent-state-root)
      AGENT_STATE_ROOT="${2:?missing value for --agent-state-root}"
      shift 2
      ;;
    --skills-root)
      SKILLS_ROOT="${2:?missing value for --skills-root}"
      shift 2
      ;;
    --workspace)
      CUSTOM_WORKSPACE="${2:?missing value for --workspace}"
      shift 2
      ;;
    --agent-dir)
      CUSTOM_AGENT_DIR="${2:?missing value for --agent-dir}"
      shift 2
      ;;
    --model)
      MODEL_OVERRIDE="${2:?missing value for --model}"
      shift 2
      ;;
    --add-only)
      MERGE_MODE="add-only"
      PRESERVE_EXISTING=1
      shift
      ;;
    --reconcile)
      MERGE_MODE="reconcile"
      shift
      ;;
    --preserve-existing)
      PRESERVE_EXISTING=1
      shift
      ;;
    --no-restart)
      RESTART_GATEWAY=0
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if ! command -v node >/dev/null 2>&1; then
  echo "node command not found in PATH; this installer uses Node to update JSON." >&2
  exit 1
fi

if ! command -v openclaw >/dev/null 2>&1; then
  echo "openclaw command not found in PATH" >&2
  exit 1
fi

if [ ! -d "${PACKAGED_AGENTS_DIR}" ]; then
  echo "Package is incomplete: missing ${PACKAGED_AGENTS_DIR}" >&2
  exit 1
fi

if [ "${INSTALL_ALL}" -eq 1 ]; then
  SELECTED_AGENT_NAMES="$(find "${PACKAGED_AGENTS_DIR}" -mindepth 1 -maxdepth 1 -type d -exec basename {} \; | sort)"
fi

SELECTED_COUNT="$(printf '%s\n' "${SELECTED_AGENT_NAMES}" | sed '/^$/d' | wc -l | tr -d ' ')"

if [ "${SELECTED_COUNT}" -eq 0 ]; then
  echo "No packaged agents selected." >&2
  exit 2
fi

if [ -n "${REQUESTED_AGENT_ID}" ] && [ "${SELECTED_COUNT}" -ne 1 ]; then
  echo "--agent-id can only be used with exactly one --agent-name" >&2
  exit 2
fi

if [ -n "${RUNTIME_AGENT_NAME}" ] && [ "${SELECTED_COUNT}" -ne 1 ]; then
  echo "--name can only be used with exactly one --agent-name" >&2
  exit 2
fi

if [ -n "${CUSTOM_WORKSPACE}" ] && [ "${SELECTED_COUNT}" -ne 1 ]; then
  echo "--workspace can only be used with exactly one --agent-name" >&2
  exit 2
fi

if [ -n "${CUSTOM_AGENT_DIR}" ] && [ "${SELECTED_COUNT}" -ne 1 ]; then
  echo "--agent-dir can only be used with exactly one --agent-name" >&2
  exit 2
fi

agent_template_exists() {
  [ -d "${PACKAGED_AGENTS_DIR}/$1" ]
}

config_has_agent() {
  CONFIG_FILE="${CONFIG_FILE}" AGENT_ID="$1" node <<'NODE'
const fs = require("fs");
const configFile = process.env.CONFIG_FILE;
const agentId = process.env.AGENT_ID;
if (!fs.existsSync(configFile)) process.exit(1);
const config = JSON.parse(fs.readFileSync(configFile, "utf8"));
const exists = Array.isArray(config.agents?.list)
  && config.agents.list.some((entry) => entry && entry.id === agentId);
process.exit(exists ? 0 : 1);
NODE
}

generate_agent_id_once() {
  local prefix="$1"
  local suffix=""
  if command -v openssl >/dev/null 2>&1; then
    suffix="$(openssl rand -hex 4)"
  else
    suffix="$(date -u +%Y%m%d%H%M%S)-$$"
  fi
  printf '%s-%s' "${prefix}" "${suffix}"
}

generate_unique_agent_id() {
  local prefix="$1"
  local candidate=""
  local i=0
  while [ "${i}" -lt 20 ]; do
    candidate="$(generate_agent_id_once "${prefix}")"
    if ! config_has_agent "${candidate}"; then
      printf '%s' "${candidate}"
      return 0
    fi
    i=$((i + 1))
  done
  echo "Failed to generate a unique agent id for ${prefix}" >&2
  return 1
}

copy_tree_files() {
  local source_dir="$1"
  local target_dir="$2"
  mkdir -p "${target_dir}"
  if [ "${PRESERVE_EXISTING}" -eq 1 ]; then
    find "${source_dir}" -type f -print | while IFS= read -r file; do
      rel="${file#${source_dir}/}"
      if [ ! -e "${target_dir}/${rel}" ]; then
        mkdir -p "$(dirname "${target_dir}/${rel}")"
        cp "${file}" "${target_dir}/${rel}"
      fi
    done
  else
    cp -a "${source_dir}/." "${target_dir}/"
  fi
}

skill_names_from_config() {
  local template_file="$1"
  local mode="$2"
  TEMPLATE_FILE="${template_file}" MODE="${mode}" node <<'NODE'
const fs = require("fs");
const template = JSON.parse(fs.readFileSync(process.env.TEMPLATE_FILE, "utf8"));
const mode = process.env.MODE || "all";
function normalize(rawSkills) {
  if (!rawSkills) return [];
  if (Array.isArray(rawSkills)) {
    return rawSkills.flatMap((item) => {
      if (typeof item === "string" && item.trim()) return [{ name: item.trim(), source: "findskill.com" }];
      if (item && typeof item === "object" && typeof item.name === "string" && item.name.trim()) {
        return [{ ...item, name: item.name.trim(), source: item.source || "findskill.com" }];
      }
      return [];
    });
  }
  if (typeof rawSkills === "object") {
    const out = [];
    for (const [source, names] of Object.entries(rawSkills)) {
      if (!Array.isArray(names)) continue;
      const normalizedSource = ["findskill", "findskills"].includes(source) ? "findskill.com" : source;
      for (const name of names) {
        if (typeof name === "string" && name.trim()) out.push({ name: name.trim(), source: normalizedSource });
      }
    }
    return out;
  }
  return [];
}
for (const skill of normalize(template.skills)) {
  const source = ["findskill", "findskills"].includes(skill.source) ? "findskill.com" : skill.source;
  if (mode === "external" && ["local", "plugin"].includes(source)) continue;
  if (mode === "local" && source !== "local") continue;
  console.log(`${source}\t${skill.name}\t${skill.path || ""}\t${skill.id || ""}`);
}
NODE
}

public_skill_names_from_config() {
  skill_names_from_config "$1" external | while IFS=$'\t' read -r _source skill_name _path _id; do
    [ -n "${skill_name}" ] && printf '%s\n' "${skill_name}"
  done
}

install_skill_from_source() {
  local source="$1"
  local skill_name="$2"
  local skill_id="${3:-}"
  case "${source}" in
    findskill|findskills|findskill.com)
      echo "findskill skill '${skill_name}' must be vendored before install; run scripts/vendor-findskills.py and replace it with source=local." >&2
      return 1
      ;;
    repo/inner)
      openclaw skills install --source repo/inner --name "${skill_name}" ${skill_id:+--id "${skill_id}"} --target "${SKILLS_ROOT}"
      ;;
    plugin)
      echo "Skipping plugin skill '${skill_name}' in local-test installer; OpenClaw plugin installer owns plugin skill copy."
      ;;
    local)
      ;;
    *)
      echo "Unsupported skill source '${source}' for skill '${skill_name}'" >&2
      return 1
      ;;
  esac
}

install_public_skills_from_config() {
  local template_file="$1"
  skill_names_from_config "${template_file}" external | while IFS=$'\t' read -r source skill_name _path skill_id; do
    [ -n "${source}" ] || continue
    [ -n "${skill_name}" ] || continue
    install_skill_from_source "${source}" "${skill_name}" "${skill_id}"
  done
}

copy_local_skills() {
  local agent_package_dir="$1"
  local config_template="$2"
  local local_skills_dir="${agent_package_dir}/workspace/skills"

  [ -d "${local_skills_dir}" ] || return 0
  mkdir -p "${SKILLS_ROOT}"

  find "${local_skills_dir}" -mindepth 1 -maxdepth 1 -type d -print | sort | while IFS= read -r skill_dir; do
    skill_name="$(basename "${skill_dir}")"
    if [ ! -f "${skill_dir}/SKILL.md" ]; then
      echo "Invalid local skill '${skill_name}': missing SKILL.md" >&2
      exit 1
    fi

    if public_skill_names_from_config "${config_template}" | grep -Fx -- "${skill_name}" >/dev/null 2>&1; then
      echo "Local skill '${skill_name}' conflicts with a public/private skill declared in config.json" >&2
      exit 1
    fi

    target_dir="${SKILLS_ROOT}/${skill_name}"
    if [ "${PRESERVE_EXISTING}" -eq 1 ] && [ -e "${target_dir}" ]; then
      echo "Preserved existing local skill ${skill_name}"
      continue
    fi
    rm -rf "${target_dir}"
    mkdir -p "${target_dir}"
    cp -a "${skill_dir}/." "${target_dir}/"
    echo "Installed local skill ${skill_name}"
  done
}

upsert_agent_config() {
  CONFIG_FILE="${CONFIG_FILE}" \
  TEMPLATE_FILE="$1" \
  AGENT_ID="$2" \
  WORKSPACE_DIR="$3" \
  AGENT_DIR="$4" \
  LOCAL_SKILLS_DIR="$5" \
  MODEL_OVERRIDE="${MODEL_OVERRIDE}" \
  RUNTIME_AGENT_NAME="${RUNTIME_AGENT_NAME}" \
  MERGE_MODE="${MERGE_MODE}" \
  node <<'NODE'
const fs = require("fs");
const path = require("path");

const configFile = process.env.CONFIG_FILE;
const templateFile = process.env.TEMPLATE_FILE;
const agentId = process.env.AGENT_ID;
const workspaceDir = path.resolve(process.env.WORKSPACE_DIR);
const agentDir = path.resolve(process.env.AGENT_DIR);
const localSkillsDir = process.env.LOCAL_SKILLS_DIR || "";
const modelOverride = process.env.MODEL_OVERRIDE || "";
const runtimeAgentName = process.env.RUNTIME_AGENT_NAME || "";
const mergeMode = process.env.MERGE_MODE || "reconcile";

const config = fs.existsSync(configFile)
  ? JSON.parse(fs.readFileSync(configFile, "utf8"))
  : {};
const template = JSON.parse(fs.readFileSync(templateFile, "utf8"));

config.agents = config.agents && typeof config.agents === "object" ? config.agents : {};
config.agents.list = Array.isArray(config.agents.list) ? config.agents.list : [];

function skillNamesFromTemplate(skills) {
  if (Array.isArray(skills)) {
    return skills.flatMap((item) => {
      if (typeof item === "string" && item.length > 0) return [item];
      if (item && typeof item === "object" && typeof item.name === "string" && item.name.length > 0) return [item.name];
      return [];
    });
  }
  if (!skills || typeof skills !== "object") return [];
  return Object.values(skills)
    .filter(Array.isArray)
    .flat()
    .filter((name) => typeof name === "string" && name.length > 0);
}

function localSkillNames(dir) {
  if (!dir || !fs.existsSync(dir)) return [];
  return fs.readdirSync(dir, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .filter((name) => fs.existsSync(path.join(dir, name, "SKILL.md")));
}

const runtimeSkills = [...new Set([
  ...skillNamesFromTemplate(template.skills),
  ...localSkillNames(localSkillsDir)
])];
const entry = {
  ...template,
  id: agentId,
  name: runtimeAgentName || template.name || agentId,
  workspace: workspaceDir,
  agentDir,
  model: modelOverride || "",
  skills: runtimeSkills
};

const index = config.agents.list.findIndex((candidate) => candidate && candidate.id === agentId);
if (index >= 0) {
  if (mergeMode === "add-only") {
    console.log(`Skipped existing ${agentId} (--add-only)`);
  } else {
    config.agents.list[index] = entry;
  }
} else {
  config.agents.list.push(entry);
}

fs.writeFileSync(configFile, `${JSON.stringify(config, null, 2)}\n`);
NODE
}

ensure_main_can_call_agents() {
  CONFIG_FILE="${CONFIG_FILE}" INSTALLED_AGENT_IDS="${INSTALLED_AGENT_IDS}" MERGE_MODE="${MERGE_MODE}" node <<'NODE'
const fs = require("fs");

const configFile = process.env.CONFIG_FILE;
const installedAgentIds = (process.env.INSTALLED_AGENT_IDS || "").split("\n").filter(Boolean);
const mergeMode = process.env.MERGE_MODE || "reconcile";
if (!fs.existsSync(configFile) || installedAgentIds.length === 0) process.exit(0);

const config = JSON.parse(fs.readFileSync(configFile, "utf8"));
config.agents = config.agents && typeof config.agents === "object" ? config.agents : {};
config.agents.list = Array.isArray(config.agents.list) ? config.agents.list : [];

let mainEntry = config.agents.list.find((entry) => entry && entry.id === "main");
if (!mainEntry) {
  mainEntry = { id: "main" };
  config.agents.list.unshift(mainEntry);
}

mainEntry.subagents = mainEntry.subagents && typeof mainEntry.subagents === "object" ? mainEntry.subagents : {};
const allowAgents = Array.isArray(mainEntry.subagents.allowAgents) ? mainEntry.subagents.allowAgents : [];

let changed = false;
for (const agentId of installedAgentIds) {
  if (!allowAgents.includes(agentId)) {
    allowAgents.push(agentId);
    changed = true;
  }
}

if (mergeMode === "add-only" && !changed) process.exit(0);
mainEntry.subagents.allowAgents = allowAgents;
fs.writeFileSync(configFile, `${JSON.stringify(config, null, 2)}\n`);
console.log(`Ensured main can call installed agents: ${installedAgentIds.join(", ")}`);
NODE
}

mkdir -p "$(dirname "${CONFIG_FILE}")" "${WORKSPACE_ROOT}" "${AGENT_STATE_ROOT}" "${SKILLS_ROOT}"

if [ -f "${CONFIG_FILE}" ]; then
  BACKUP_FILE="${CONFIG_FILE}.bak.$(date -u +%Y%m%dT%H%M%SZ)"
  cp "${CONFIG_FILE}" "${BACKUP_FILE}"
  echo "Backed up config to ${BACKUP_FILE}"
else
  printf '{"agents":{"list":[{"id":"main"}]}}\n' > "${CONFIG_FILE}"
fi

while IFS= read -r agent_name; do
  [ -n "${agent_name}" ] || continue
  if ! agent_template_exists "${agent_name}"; then
    echo "Unknown packaged agent template: ${agent_name}" >&2
    echo "Available agents:" >&2
    find "${PACKAGED_AGENTS_DIR}" -mindepth 1 -maxdepth 1 -type d -exec basename {} \; | sort | sed 's/^/  /' >&2
    exit 2
  fi

  agent_package_dir="${PACKAGED_AGENTS_DIR}/${agent_name}"
  workspace_template="${agent_package_dir}/workspace"
  config_template="${agent_package_dir}/config.json"

  if [ ! -f "${config_template}" ]; then
    echo "Package is incomplete: missing ${config_template}" >&2
    exit 1
  fi

  if [ ! -d "${workspace_template}" ]; then
    echo "Package is incomplete: missing ${workspace_template}" >&2
    exit 1
  fi

  if [ -n "${REQUESTED_AGENT_ID}" ]; then
    agent_id="${REQUESTED_AGENT_ID}"
  else
    agent_id="$(generate_unique_agent_id "${agent_name}")"
  fi

  workspace="${CUSTOM_WORKSPACE:-${WORKSPACE_ROOT}/${agent_id}}"
  agent_dir="${CUSTOM_AGENT_DIR:-${AGENT_STATE_ROOT}/${agent_id}/agent}"

  if [ "${MERGE_MODE}" = "add-only" ] && config_has_agent "${agent_id}"; then
    echo "Skipped existing ${agent_id} (--add-only)"
    continue
  fi

  mkdir -p "${workspace}" "${agent_dir}"
  copy_tree_files "${workspace_template}" "${workspace}"
  copy_local_skills "${agent_package_dir}" "${config_template}"
  install_public_skills_from_config "${config_template}"
  upsert_agent_config "${config_template}" "${agent_id}" "${workspace}" "${agent_dir}" "${agent_package_dir}/workspace/skills"

  INSTALLED_AGENT_IDS="$(append_line "${INSTALLED_AGENT_IDS}" "${agent_id}")"
  echo "Installed ${agent_name} as ${agent_id}"
  echo "  workspace: ${workspace}"
  echo "  agentDir:  ${agent_dir}"
  echo "  skills:    ${SKILLS_ROOT}"
done <<AGENT_NAMES
${SELECTED_AGENT_NAMES}
AGENT_NAMES

ensure_main_can_call_agents

DEFAULT_CONFIG="${HOME}/.openclaw/openclaw.json"
CONFIG_ABS="$(cd "$(dirname "${CONFIG_FILE}")" && pwd)/$(basename "${CONFIG_FILE}")"
DEFAULT_CONFIG_ABS="$(cd "$(dirname "${DEFAULT_CONFIG}")" && pwd)/$(basename "${DEFAULT_CONFIG}")"

if [ "${CONFIG_ABS}" = "${DEFAULT_CONFIG_ABS}" ]; then
  openclaw config validate
  openclaw agents list --json

  if [ "${RESTART_GATEWAY}" -eq 1 ]; then
    openclaw gateway restart || echo "Warning: gateway restart failed; restart it manually if the agents are not immediately available." >&2
  fi
else
  echo "Skipped runtime OpenClaw commands for non-default config: ${CONFIG_FILE}"
fi

cat <<EOF

Install complete.

Installed agent ids:
$(printf '%s\n' "${INSTALLED_AGENT_IDS}" | sed '/^$/d' | sed 's/^/  - /')

Single-agent install example:
  bash scripts/install.sh --agent-name agent1-name1 --agent-id my-agent-001 --name "My Agent 001"

Test an installed agent:
  openclaw agent --agent <agent-id> --message 'xxxxxx' --timeout 180
EOF
```
