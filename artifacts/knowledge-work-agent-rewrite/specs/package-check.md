# Agent 检测与风险剔除 Checklist

> 本 checklist 用于新增、迁移、批量生成或清理 `agent-packs/` 下的 OpenClaw agents。执行目标是确保 agent 能安装、能识别、能使用、可合规、可维护。

## 1. 检测范围

- 检查对象：`agent-packs/*/manifest.json`、`agent-packs/*/agents/*/config.json`、`agent-packs/*/agents/*/workspace/`、`agent-packs/packs.json`、各 pack `README.md`。
- 检查时机：新增 agent、迁移外部 agent、批量生成 agent、删除 agent、发布 pack 前。
- 检查结果：输出问题清单、风险等级、建议动作，并在删除后更新索引、manifest、README 和清理记录。

## 2. 准入结构检查

- [ ] `agent-packs/` 下每个子目录都是独立 pack，并包含 `manifest.json`， 且符合 `manifest.json` 规范。
- [ ] 每个 pack 至少包含 1 个 agent；清理后为空的 pack 必须删除。
- [ ] `manifest.json.packageType` 为 `openclaw-agent-pack`。
- [ ] 新生成的 `manifest.json.id` 必须符合标准模板 ID 规则：`tpl-a-${local}-${random}`，其中 `local` 只能为 `cn` 或 `bp`（`cn` 表示国内，`bp` 表示海外），`random` 为固定 12 位小写字母和数字；正则为 `^tpl-a-(cn|bp)-[a-z0-9]{12}$`。已生成、已发布或已分发的历史模板 ID 保持兼容，不因不符合新规则而作为阻断项；仅在新建模板或显式迁移时按新规则生成。
- [ ] `manifest.json.compat.openclaw` 和 `manifest.json.compat.node` 必填。
- [ ] `manifest.json.install` 明确支持单 agent 安装、全量安装、冲突策略和本地测试脚本。
- [ ] `manifest.json.agents[].config` 指向存在的 `config.json`， 且符合 `config.json` 规范。
- [ ] `manifest.json.agents[].workspace` 指向存在的 `workspace/`。
- [ ] `workspace/IDENTITY.md` 必须存在，且包含与 `manifest.json.id` 完全一致的模板 ID 标记（新模板推荐 `模板ID：tpl-a-${local}-${random}` 或 `templateId: ...`；历史模板允许保留既有 ID）和与 `manifest.json.agents[].name` / `config.json.name` / 目录名一致的 agent 名称标记（推荐 `Agent名称：{agent-name}` 或 `agentName: ...`）。
- [ ] `manifest.json.agents[].version` 与对应 `config.json.version` 一致。
- [ ] `manifest.json.agents[].promptsCount` 与 `config.json.prompts.length` 一致，且数量为 3-5。
- [ ] `manifest.json.agents[].testCasesCount` 与 `config.json.testCases.length` 一致，且数量为 3-5。
- [ ] 每个 agent 至少有 1 个 `testCases[].tags` 包含 `smoke`。
- [ ] `workspace/skills/{skill-name}/SKILL.md` 存在，且只用于 `source: "local"` 的本地 skill。
- [ ] 从外部 zip 导入模板时，zip 内已有的 `*.md` 文件必须按原样保留，禁止二次编辑或覆盖；仅允许为缺失的必需 Markdown 文件生成补齐内容，并以不破坏原始 zip 包内容为前提生成 pack 包。
- [ ] `config.json.metadata`、`agents/{agent}/metadata.json` 和其他随包分发的 agent 元数据 JSON 只能保留更新时间类字段；不得包含 `pdsaOwner`、`manager`、`owner`、`直属上级`、`关联客户`、`客户场景`、`制作人` 等客户/人员/归属字段。

## 3. 安装可用性检查

- [ ] `scripts/install.sh` 存在时通过 `bash -n scripts/install.sh`。
- [ ] `scripts/install.sh --list` 能成功运行，并且输出数量与 `manifest.json.agents.length` 一致。
- [ ] 支持 `--agent-name` 指定模板 agent。
- [ ] 支持 `--agent-id` 指定运行时 id；未指定时能生成随机唯一 id。
- [ ] 支持 `--all` 批量安装。
- [ ] 默认非 debug；只有显式传入 `--debug` 才启用 debug 输出。
- [ ] `manifest.json.defaultModel` 必须存在且为 `""`；agent-pack 作为模板分发，当前不指定默认模型。
- [ ] `config.json.model` 必须存在且为 `""`；agent 模板不提供模型参数配置。
- [ ] `config.json.skills` 能被安装逻辑读取并扁平化为运行时 skills 数组。
- [ ] `scripts/install.sh` 必须兼容结构化 `config.json.skills[]`、旧版 source map 和字符串数组；若仍发现 `findskill.com`、`findskill`、`findskills` 源必须失败并提示先固化为本地 skill。
- [ ] `config.json.providers` 必须存在且为 `[]`；agent-pack 不提供模型参数、endpoint 或 API key 环境变量配置。
- [ ] `findskill`、`findskills`、`findskill.com` 来源仅允许作为导入阶段临时来源；发布或上传 TOS 前必须执行 `python3 scripts/vendor-findskills.py <pack-or-pack-root> --overwrite` 下载到 `agents/{agent}/workspace/skills/{skill-name}` 并改写为 `source: "local"`。
- [ ] 发布态 `config.json.skills[]` 不得残留 `findskill`、`findskills`、`findskill.com`；残留时必须阻断上传，错误信息包含 pack、agent、config 路径、skill 名、source、id/path（如有）和固化建议。
- [ ] 固化后的本地 skill 目录必须存在且包含 `SKILL.md`，`manifest.json.agents[].skillSources` 必须同步更新为 `local`。
- [ ] 本地 skill 从 `agents/{agent}/workspace/skills/{skill-name}` 复制，且校验 `SKILL.md`。
- [ ] 本地 skill 的目录名、`config.json.skills[].name`、`config.json.skills[].path` 最后一段、`SKILL.md` frontmatter `name` 必须完全一致；不一致时统一以 `workspace/skills/{skill-name}` 目录名为准修正。
- [ ] 为兼容新老 OpenClaw，`config.json.tools` 默认不得包含 `profile`；如确需使用，必须提高 `compat.openclaw` 并使用目标版本支持的枚举值。
- [ ] 为兼容新老 OpenClaw，`config.json.tools` 默认只保留 `allow` / `deny` / `alsoAllow`；`fs`、`elevated`、`exec` 等高版本 runtime 扩展字段默认不得包含。
- [ ] `config.json.tools.allow` 允许为空数组；生成器、迁移器和安装脚本不得强制回填默认 allow 工具列表。确需开放工具时，由具体 agent 显式声明。
- [ ] `config.json.tools.deny` 必须存在且不得为空，默认至少包含 `process`、`sessions_send`、`gateway`、`nodes`、`agents_list` 等高风险能力；迁移、生成、reconcile、重打包时不得随意删除或清空已有 deny 项。
- [ ] `config.json.tools.alsoAllow` 为可选增量补口数组，允许为空，缺省按 `[]` 处理；新生成或新迁移 pack 推荐显式写入 `"alsoAllow": []`。`alsoAllow` 不得用于恢复 profile、runtime policy 或 `tools.deny` 已拒绝的工具，存量 pack 不因缺失该字段而被批量改写。
- [ ] 如确需使用 `fs`、`elevated`、`exec` 等扩展字段，必须提高 `compat.openclaw` 并确认目标 schema 支持。
- [ ] `config.json.icon` 是模板展示字段，允许保留已有图标枚举值或为空；安装器写入 OpenClaw runtime 时必须忽略或投影掉该字段，不得将其作为运行时配置字段透传，也不得因 icon 非空阻断发布。
- [ ] 除 `config.json.icon` 外，随包分发且可能被安装器或 runtime 读取的 JSON 默认不得包含 `avatar`、`logo` 等 UI-only 字段；发布前扫描 `manifest.json`、`metadata.json`、workspace JSON，发现 `avatar/logo` 默认删除。
- [ ] 不依赖数据库、Redis、外部专有服务等无法开箱即用的基础设施；确需依赖时必须在 README 和 config 中显式说明。

## 3.1 OpenClaw 多版本兼容性检查

> 基于 OpenClaw 历史演进风险：旧版更依赖本地脚本直接写 `openclaw.json`，新版由插件侧 agent-pack 安装器维护 canonical/runtime 双目录；旧版 runtime/skill loader 可能严格拒绝未知 JSON key，新版又可能新增 tools/profile 等枚举与扩展字段。发布前必须按多版本矩阵验证，避免“在当前开发机可用、在用户 OpenClaw 版本不可用”。

- [ ] 记录本 pack 的兼容矩阵：最低声明版本（`compat.openclaw` 下界）、当前主版本、如声明 `compat.openclawMax` 则包含超过上界的拒绝/告警用例。
- [ ] `manifest.json.compat.openclaw` 下界与实际字段匹配：只使用稳定 runtime 字段时可声明宽范围；一旦使用高版本字段，必须提升下界并说明原因。
- [ ] `config.json.compat.openclaw` 仅在单 agent 需要更高版本时使用；安装器按 pack 与 agent 的 semver range 交集校验，交集为空必须拒绝安装。
- [ ] 安装器在任何文件复制、配置写入、skill 安装之前完成 OpenClaw/Node 版本校验；禁止先产生副作用再报兼容错误。
- [ ] 安装器写入 `openclaw.json` 前做 schema 投影，只保留当前 runtime 支持的字段；`providers` 必须保持空数组，`prompts`、`testCases`、`validation` 等 pack 扩展字段默认写 agent 状态文件。
- [ ] 旧版 source map 格式的 `skills` 可读入并转换为结构化数组；新 pack 统一结构化数组；未知 `source` 直接失败，禁止静默忽略。
- [ ] `findskill`、`findskills` 仅作为历史别名兼容输入；新配置如临时引用 Find Skill，固化后必须统一改写为 `local`。
- [ ] Find Skill 固化是上传 TOS 的硬性准入条件，不能降级为 warning，也不能因安装器后续可能失败而延后到用户安装阶段。
- [ ] 本地 skill 名称以目录名为唯一可信名称；旧版 skill 包内 `SKILL.md` name 不一致或缺失时，发布前必须修正，避免安装器、skill loader、runtime 各自使用不同名称。
- [ ] 本地测试脚本不得作为标准安装协议依赖项；标准入口仍是 OpenClaw 插件 `/acteam install_agents` 或 `core/agent/agent-pack`。
- [ ] 运行时 id 使用最终 `agent-id`，不得直接复用模板目录名；同一模板多实例安装不会互相覆盖。
- [ ] `main.subagents.allowAgents` 只写最终安装成功的 runtime agent id；卸载/重装时能 reconcile，不残留模板 id。
- [ ] 默认 `tools.allow` 允许为空数组，不得由生成器或安装脚本强制回填 `read`、`write`、`edit`、`apply_patch`、`exec`、`process`、`code_execution`、`web_search`、`web_fetch`、`x_search`、`memory_search`、`memory_get`、`browser`、`canvas`、`message`、`cron`、`gateway` 等历史默认工具列表；默认 `tools.deny` 必须非空，至少保留 `process`、`sessions_send`、`gateway`、`nodes`、`agents_list` 等高风险能力；`tools.alsoAllow` 缺省按空数组处理，新 pack 推荐显式为空数组。确需调整 allow/deny/alsoAllow 时应由具体 agent 显式声明原因，且不得在迁移或重打包时无理由删除 deny 或用 alsoAllow 绕过 deny。
- [ ] 多渠道网关场景不假设只有本地 CLI：README/安装摘要需说明 gateway、subagent、skill 安装失败时的排障边界。

## 4. 功能可辨识检查

- [ ] `id`、`name`、目录名表达 agent 功能，不使用昵称、编号或含义不明的泛化名称。
- [ ] `workspace/IDENTITY.md` 的模板 ID、agent 名称、身份说明与 manifest/config 保持一致；不得出现制作人、客户名称、Owner、PDSA、直属上级、提交人等来源追踪或人员归属信息。
- [ ] `displayName` 是清晰中文名称，不能是“专业智能体专家”等通用占位。
- [ ] `role` 明确说明 agent 职责，不能复用“专业智能体专家”等模板占位。
- [ ] `description` 体现领域、输入、处理能力和输出结果，不能是批量模板句。
- [ ] `config.json.description` 使用固定三段式 Markdown：`## 我的介绍`、`## 能帮你做什么`、`## 内置技能`，标题顺序和文案必须一致，不缺段、不乱序、不替换标题。
- [ ] `## 我的介绍` 是 1 个自然段，说明 agent 角色、领域/场景、主要输入、核心处理能力和输出价值；不得出现制作人、客户、Owner、PDSA 等来源追踪信息或泛化占位。
- [ ] `## 能帮你做什么` 使用 4-8 条中文 bullet，覆盖典型输入、关键处理动作和可交付输出；能力项之间不能只是同义改写。
- [ ] `## 内置技能` 只列出 `config.json.skills` 或 `workspace/skills/` 中实际存在的 skill，并说明其工作流职责；无技能时必须写“无内置技能依赖”及内置能力边界。
- [ ] `category` 与 pack 分类一致，避免业务定位错位。
- [ ] `prompts` 是可直接点击使用的真实场景入口，不能全部是“请帮我分析需求”这类泛化提示。
- [ ] `testCases` 覆盖核心能力、失败边界和 smoke 验收，不能只是重复 prompts。
- [ ] `README.md` 能让用户在安装前理解每个 agent 的用途和适用边界。
- [ ] README 的 `## 描述文案` 区块由 `config.json.description` 自动生成或与其逐字一致；生成器不得分别自由改写 README 和 description。
- [ ] README 自动生成内容包含模板信息、三段式描述、快捷 Prompt、验收用例、本地技能、安装与校验；更新时只同步派生区块，不覆盖用户维护的非派生说明。
- [ ] 所有描述文本已脱敏，不出现客户名、人名、制作人、客户信息、PDSA 信息、Owner、manager、直属上级等内部交付或来源追踪信息。

## 5. 重复与聚合关系检查

- [ ] 同一 pack 内不得存在功能、名称、描述高度重复的 agent。
- [ ] 聚合包与分类包允许同源重复，但必须保持 agent 配置一致或说明差异。
- [ ] 同一 agent 同时出现在聚合包和分类包时，删除或修改必须同步两处。
- [ ] 重复 agent 的保留优先级：功能更明确、配置更完整、prompts/testCases 更具体、合规风险更低。
- [ ] 仅名称不同但能力描述、prompts、testCases 基本一致的 agent 视为明显重复，应合并或删除。

## 6. 中文化检查

- [ ] 面向用户的 `displayName`、`role`、`description`、`prompts`、`testCases` 使用中文。
- [ ] `README.md` 和 workspace 中的说明性内容使用中文。
- [ ] 机器字段可保留英文，例如 `id`、`name`、目录名、skill 名、provider id。
- [ ] 外部来源 agent 迁移后不得保留无法理解的英文占位说明。

## 7. 合规风险检查

### 7.1 必须删除

- [ ] 个人信息高风险处理：用户画像、身份图谱、未授权数据提取、客户资料抓取、设备标识追踪、行为轨迹分析。
- [ ] 自动化营销触达高风险：电话外呼、短信骚扰、私域批量触达、无同意基础的营销线索拓客。
- [ ] 违法违规规避：绕过平台风控、规避监管、规避实名或审查、爬取受限数据。

### 7.2 谨慎保留

- [ ] 金融类仅保留财务、会计、报表、预算、合规审查等非投资建议能力。
- [ ] 医疗类仅保留科普、合规审核、医学内容质量检查等不构成诊疗建议的能力。
- [ ] 营销类仅保留内容策划、合规审查、公开素材优化等不直接触达个人的能力。
- [ ] 安全类仅保留防御性安全审计、威胁检测、合规加固，不保留攻击、绕过或武器化能力。
- [ ] 法律类必须限定为合规审查、材料整理、风险提示，不输出确定性法律结论或替代律师意见。

## 8. 外部平台与地域风险检查

- [ ] 删除明确依赖国外网站或平台的 agent，例如 YouTube、Google 等无法稳定服务本地使用场景的平台专用 agent。
- [ ] 删除必须登录特定境外服务、依赖专有 API 或明显无法在目标环境使用的 agent。
- [ ] 保留通用能力时，应将平台专名替换为本地可理解的中性表述或国内适配场景。

## 9. 敏感信息与密钥安全检查

- [ ] agent-pack 包内不得包含真实 `token`、`access_token`、`refresh_token`、`api_key`、`apikey`、`secret`、`password`、`passwd`、`pwd`、`密码`、`ak`、`sk`、`AK/SK` 等敏感字段值。
- [ ] 不得提交真实 Cookie、Session、JWT、Bearer Token、OAuth 凭证、飞书/云服务登录态、浏览器 profile 或调试抓取 Cookie。
- [ ] 不得提交云厂商访问凭证，例如 `AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`、`VOLCENGINE_ACCESS_KEY`、`VOLCENGINE_SECRET_KEY`、`ALIYUN_ACCESS_KEY_ID`、`TENCENTCLOUD_SECRET_ID`、`TENCENTCLOUD_SECRET_KEY`。
- [ ] 不得提交私钥或证书材料，例如 `BEGIN PRIVATE KEY`、`BEGIN RSA PRIVATE KEY`、`BEGIN OPENSSH PRIVATE KEY`、`.pem`、`.p12`、`.pfx`、`.key`。
- [ ] 不得提交数据库、Redis、MQ、SaaS、内部系统的真实连接串、账号密码、Webhook URL 或带签名的临时下载链接。
- [ ] `config.json.model` 必须为空字符串，`config.json.providers` 必须为空数组；不得在 agent-pack 中通过 `model`、`endpoint_env`、`api_key_env` 等字段提供模型参数或模型凭证配置。
- [ ] README、workspace Markdown、测试用例、示例命令只能使用占位符，例如 `<YOUR_API_KEY>`、`${API_KEY}`、`请在环境变量中配置`。
- [ ] 本地 skill 包解压后也必须扫描敏感信息；第三方 zip 中如包含真实凭证、调试 Cookie、用户数据或历史会话文件，必须删除后再入包。
- [ ] 允许保留纯字段名说明，例如“需要提供火山 AK/SK”，但必须明确要求用户通过环境变量或安全凭证管理配置，不能提供真实值。
- [ ] agent 描述、README、workspace Markdown、skill 文档、manifest/config 文本字段不得包含具体客户名称、人员姓名、制作人、PDSA Owner、客户场景、关联客户、直属上级、manager 等非必要来源信息；命中必须删除或泛化。
- [ ] 发现真实敏感值时必须立即移除文件或替换为占位符，并记录为 `Critical` 安全问题；已经提交到仓库的需要按密钥泄露流程轮换凭证。

## 10. 风险分级与处理动作

| 等级     | 判定标准                                                                          | 处理动作                                                 |
| -------- | --------------------------------------------------------------------------------- | -------------------------------------------------------- |
| Critical | manifest 引用缺失、无法安装、合规红线、高风险违法违规用途、真实密钥或敏感凭证泄露 | 直接删除或从 manifest 移除，并记录原因；敏感凭证必须轮换 |
| High     | 功能不可辨识、明显重复、装上不知道干什么、清理后空 pack                           | 删除、合并或重命名重做；空 pack 删除                     |
| Medium   | 描述泛化、prompts 泛化、testCases 弱、README 不完整                               | 保留但标记优化，发布前优先修复                           |
| Low      | 文案风格、分类细节、示例可读性问题                                                | 后续迭代修复                                             |

## 11. 删除后复核

- [ ] 删除 agent 目录后，同步删除所有 manifest 中对应 `agents[]` 条目。
- [ ] 删除聚合包 agent 时，同步检查分类包是否有同名 agent。
- [ ] 删除分类包 agent 时，同步检查聚合包是否有同名 agent。
- [ ] 删除后为空的 pack 目录必须删除。
- [ ] 重新生成 `agent-packs/packs.json`，确保 `packCount` 和 `agentsCount` 准确。
- [ ] 重新生成根 `README.md` 和 `agent-packs/README.md`。
- [ ] 写入清理记录，例如 `compliance-removals.json` 或 `best-practice-removals.json`。
- [ ] 确认删除项只出现在清理记录中，不残留在 manifest、config、README、packs.json。
- [ ] 确认清理过程产生的临时抓取文件、Cookie、登录态、下载 URL、调试网络包没有进入 agent-pack。

## 12. 打包与安装指令检查

- [ ] agent 制作完成后，必须先执行完整 checklist 检测；存在 Critical/High 阻断项时不得生成 zip。
- [ ] 生成 zip 前必须确认：manifest/config/workspace 路径一致、`IDENTITY.md` 标记一致、prompts/testCases 数量合规、至少 1 个 smoke、description 三段式、本地 skill 已固化、敏感信息扫描通过、`scripts/install.sh --list` 与 `bash -n scripts/install.sh` 通过（如存在脚本）。
- [ ] zip 生成后必须向用户输出一条可直接复制的 acteam 安装测试指令；命令必须使用本次生成 zip 的 TOS URL 或绝对 zip 路径，不得使用 pack 根目录、agent 目录、过期 URL 或占位路径。
- [ ] 参考 `docs/pack-usage.md`，整包安装命令为 `/acteam install_agents <zip-url-or-absolute-zip-path> --all`；单 agent 安装命令为 `/acteam install_agents <zip-url-or-absolute-zip-path> --agent-name <agent-name>`。

## 13. 推荐自动校验命令

```bash
python3 scripts/validate-agent-packs.py
bash agent-packs/{pack}/scripts/install.sh --list
bash -n agent-packs/{pack}/scripts/install.sh
python3 scripts/vendor-findskills.py agent-packs --dry-run
rg -n -i "(access[_-]?token|refresh[_-]?token|api[_-]?key|secret|password|passwd|pwd|密码|ak/sk|private key|BEGIN (RSA |OPENSSH |EC )?PRIVATE KEY|bearer [a-z0-9._-]+)" agent-packs
rg -n -i "(pdsa|pdsa[ _-]?owner|manager|owner|直属上级|关联客户|客户场景|客户名称|制作人|负责人|经办人|提交人|上传人|Agent模版 Owner)" agent-packs
```

如果没有独立校验脚本，可临时执行以下检查：

```bash
python3 - <<'PY'
import json, pathlib, re, subprocess

root = pathlib.Path("agent-packs")
findskill_sources = {"findskill", "findskills", "findskill.com"}
packs = [p for p in root.iterdir() if p.is_dir() and (p / "manifest.json").exists()]
errors = []
agent_count = 0
sensitive_pattern = re.compile(
    r"(access[_-]?token|refresh[_-]?token|api[_-]?key|secret|password|passwd|pwd|密码|ak/sk|"
    r"bearer\\s+[a-z0-9._-]+|BEGIN\\s+(RSA\\s+|OPENSSH\\s+|EC\\s+)?PRIVATE\\s+KEY)",
    re.IGNORECASE,
)
allowed_placeholder = re.compile(
    r"(<YOUR_|\\$\\{|_env\\b|示例|占位|请在环境变量中配置|需要提供)",
    re.IGNORECASE,
)
allowed_metadata_keys = {"updatedAt", "lastUpdated", "lastUpdateTime", "最后更新时间"}
forbidden_metadata_key = re.compile(
    r"(pdsa|owner|manager|直属上级|关联客户|客户场景|客户名称|制作人|负责人|经办人|提交人|上传人|creator|producer|maker|customer|client|Agent模版)",
    re.IGNORECASE,
)
forbidden_text_pattern = re.compile(
    r"(PDSA|pdsa|PDSA\\s*Owner|客户名称|关联客户|客户场景|制作人|负责人|直属上级|Owner|owner|manager|经办人|提交人|上传人|Agent模版 Owner)",
    re.IGNORECASE,
)
text_field_names = {"description", "shortDescription", "role", "displayName", "title", "input"}

def walk_json(value, prefix=""):
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{prefix}.{key}" if prefix else str(key)
            yield child_path, key, child
            yield from walk_json(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            child_path = f"{prefix}[{index}]"
            yield child_path, str(index), child
            yield from walk_json(child, child_path)

def check_metadata_object(obj, source, errors):
    if not isinstance(obj, dict):
        return
    for key in obj:
        if key not in allowed_metadata_keys:
            errors.append(f"forbidden metadata key: {source}.{key}; only updated time keys are allowed")
        if forbidden_metadata_key.search(key):
            errors.append(f"forbidden metadata owner/customer key: {source}.{key}")

def check_text_fields(obj, source, errors):
    for path, key, value in walk_json(obj):
        if not isinstance(value, str):
            continue
        if key in text_field_names or "prompts[" in path or "testCases[" in path:
            if forbidden_text_pattern.search(value):
                errors.append(f"forbidden customer/person/PDSA text: {source}:{path}")

def normalize_skills(raw_skills):
    if raw_skills is None:
        return []
    if isinstance(raw_skills, list):
        out = []
        for item in raw_skills:
            if isinstance(item, str) and item.strip():
                out.append({"name": item.strip(), "source": "findskill.com"})
            elif isinstance(item, dict) and str(item.get("name") or "").strip():
                entry = dict(item)
                entry["name"] = str(entry["name"]).strip()
                entry["source"] = entry.get("source") or "findskill.com"
                out.append(entry)
        return out
    if isinstance(raw_skills, dict):
        out = []
        for source, names in raw_skills.items():
            if not isinstance(names, list):
                continue
            normalized_source = "findskill.com" if source in {"findskill", "findskills"} else source
            for name in names:
                if isinstance(name, str) and name.strip():
                    out.append({"name": name.strip(), "source": normalized_source})
        return out
    return []

for pack in packs:
    manifest = json.loads((pack / "manifest.json").read_text())
    agents = manifest.get("agents") or []
    if not agents:
        errors.append(f"empty pack: {pack.name}")
    agent_count += len(agents)

    for item in agents:
        config = pack / item.get("config", "")
        workspace = pack / item.get("workspace", "")
        if not config.exists():
            errors.append(f"missing config: {pack.name}/{item.get('name')}")
            continue
        if not workspace.exists():
            errors.append(f"missing workspace: {pack.name}/{item.get('name')}")

        data = json.loads(config.read_text())
        check_metadata_object(data.get("metadata"), f"{config}:metadata", errors)
        check_text_fields(data, str(config), errors)
        metadata_path = config.parent / "metadata.json"
        if metadata_path.exists():
            metadata_data = json.loads(metadata_path.read_text())
            check_metadata_object(metadata_data, str(metadata_path), errors)
            check_text_fields(metadata_data, str(metadata_path), errors)
        if item.get("version") != data.get("version"):
            errors.append(f"version mismatch: {pack.name}/{item.get('name')}")
        if item.get("promptsCount") != len(data.get("prompts") or []):
            errors.append(f"promptsCount mismatch: {pack.name}/{item.get('name')}")
        if item.get("testCasesCount") != len(data.get("testCases") or []):
            errors.append(f"testCasesCount mismatch: {pack.name}/{item.get('name')}")
        if data.get("displayName") == "专业智能体专家" or data.get("role") == "专业智能体专家":
            errors.append(f"generic identity: {config}")
        for skill in normalize_skills(data.get("skills")):
            skill_name = skill.get("name")
            source = skill.get("source")
            if source in findskill_sources:
                errors.append(f"findskill source must be vendored before upload: pack={pack.name} agent={item.get('name')} config={config} skill={skill_name} source={source} id={skill.get('id') or skill.get('path') or ''}; run scripts/vendor-findskills.py")
                continue
            if source == "local":
                local_path = str(skill.get("path") or f"workspace/skills/{skill_name}")
                skill_dir = config.parent / local_path
                if not skill_dir.is_dir() or not (skill_dir / "SKILL.md").is_file():
                    errors.append(f"missing local skill files: pack={pack.name} agent={item.get('name')} config={config} skill={skill_name} path={skill_dir}")

    script = pack / "scripts" / "install.sh"
    if script.exists():
        result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        if result.returncode:
            errors.append(f"install syntax failed: {script}")

    for path in pack.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".zip", ".gz", ".tar", ".pdf"}:
            continue
        text = path.read_text(errors="ignore")
        for line_no, line in enumerate(text.splitlines(), 1):
            if sensitive_pattern.search(line) and not allowed_placeholder.search(line):
                errors.append(f"sensitive keyword needs review: {path}:{line_no}")
            if path.suffix.lower() in {".md", ".txt"} and forbidden_text_pattern.search(line):
                errors.append(f"forbidden customer/person/PDSA text: {path}:{line_no}")

index = json.loads((root / "packs.json").read_text())
if index.get("packCount") != len(packs):
    errors.append("packs.json packCount mismatch")
if index.get("agentsCount") != agent_count:
    errors.append("packs.json agentsCount mismatch")

if errors:
    print("\\n".join(errors))
    raise SystemExit(1)
print(f"OK: {len(packs)} packs, {agent_count} agents")
PY
```

## 14. 清理记录模板

```json
{
  "policy": "清理策略名称",
  "removedAt": "YYYY-MM-DD",
  "criteria": ["删除标准 1", "删除标准 2"],
  "removedAgents": [
    {
      "pack": "pack-name",
      "agent": "agent-name",
      "displayName": "中文名称",
      "path": "agent-packs/pack-name/agents/agent-name",
      "severity": "critical",
      "reason": "删除原因"
    }
  ],
  "removedEmptyPacks": ["pack-name"]
}
```

## 15. 发布前最终确认

- [ ] `agent-packs/packs.json` 统计准确。
- [ ] 所有 pack 的 `manifest.json` 可以被解析。
- [ ] 所有 agent 的 `config.json` 可以被解析。
- [ ] 所有 manifest 引用的 config 和 workspace 都存在。
- [ ] 所有 pack 至少包含 1 个 agent。
- [ ] 所有本地安装脚本语法检查通过。
- [ ] 所有 `--list` 输出数量与 manifest 一致。
- [ ] 所有 Find Skill 来源 skill 均已通过 `scripts/vendor-findskills.py` 固化为 `source: "local"`，且 `workspace/skills/{skill-name}/SKILL.md` 存在；残留项已阻断上传并输出明确原因。
- [ ] README 链接有效。
- [ ] agent-pack 内不存在真实 token、password、密码、AK/SK、私钥、Cookie、Session、连接串等敏感信息。
- [ ] config、README、workspace、skills 中的密钥相关内容均使用环境变量名或占位符。
- [ ] 所有 metadata 已脱敏，仅保留更新时间类字段，不包含 PDSA、客户、人员、owner、manager、直属上级等来源追踪字段。
- [ ] 所有描述文本已脱敏，不包含客户名、人名、制作人、PDSA、客户场景、关联客户、Owner、manager 等制作人或客户信息。
- [ ] 所有 `config.json.description` 均符合三段式要求，且 README 的 `## 描述文案` 与 description 保持一致。
- [ ] 三段式 `## 内置技能` 中列出的 skill 均能在 `config.json.skills` 或 `workspace/skills/` 中定位；不存在的 skill 已删除或补齐。
- [ ] 外部 zip 导入模板的原始 Markdown 内容未被二次编辑；生成 pack 包时只补齐缺失文件，不覆盖 zip 内已有 `*.md`。
- [ ] 删除记录完整，且删除项没有在业务入口文档中残留。
- [ ] IDE diagnostics 或仓库校验脚本无新增错误。

## 16. Agent Creator 实现审查与补齐计划

> 本节用于约束 `gui/agent-creator` 的实现质量。凡是 GUI 声称支持 agent-pack 创建、导入、安装、调试、导出、发布或 macOS DMG 交付，必须满足本节的真实可用性准入；不得只用 fixture、mock、静态展示或 service-level smoke 代替产品闭环。

### 16.1 当前实现差距清单

| ID        | 严重度   | 差距                                                                                                                                     | 当前风险                                                        | 需要补齐的方向                                                                                                              |
| --------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| AC-GAP-01 | Critical | GUI 主链路只暴露 `preview/validate/checklist`，未暴露真实安装、导入落盘、导出包、Skill 固化等执行型 RPC                                  | 用户无法从 GUI 完成 agent-pack 生命周期；测试通过不代表产品可用 | 补齐 `agent.install/uninstall/sync`、`import.stage`、`skill.vendor/importZip`、`export.create/verify` 等 IPC 与 preload API |
| AC-GAP-02 | Critical | `task.enqueueWorker` 默认 worker 只返回 accepted，不执行模板扫描、zip 导入、pack 导出、敏感扫描                                          | UI 可显示任务成功但实际没有产物和检查结果                       | 为四类 heavy task 接入真实 service，并输出 blocked findings / artifacts                                                     |
| AC-GAP-03 | Critical | pack 校验器覆盖面不足，缺 packageType、semver、promptsCount/testCasesCount、workspace、providers/model、metadata、local skill 等硬性准入 | 坏包、不可安装包、不合规包可能被标记为 passed                   | 拆分 manifest/config/skill/compliance validator，统一 findings schema                                                       |
| AC-GAP-04 | Critical | OpenClaw/Node 兼容性只支持最简单 `>=x.y.z`，没有 `openclawMax` 和 agent 级 compat 交集                                                   | 合法 range 被误拒，超过上界或更严格 agent 版本被误放行          | 使用 semver range 解析，所有副作用前完成兼容 preflight                                                                      |
| AC-GAP-05 | Critical | 安装实现不是 canonical pack + runtime agent/workspace 双目录模型，未做 runtime schema 投影和状态文件写入                                 | 多实例、升级、旧版 runtime schema、smoke validation 都不可靠    | 拆 canonical importer、runtime generator、schema projector、state writer、smoke validator                                   |
| AC-GAP-06 | High     | Skill 固化和 Skill ZIP 导入缺少路径逃逸防护、存在性检查、frontmatter name 一致性、敏感内容扫描                                           | 恶意 skill 可覆盖文件，导入后 runtime/loader 名称不一致         | 统一 skill normalizer、archive path guard、frontmatter repair、sensitive scan                                               |
| AC-GAP-07 | High     | 导入预览只粗略识别结构，manifest parse error、缺 config/workspace、冲突策略、完整校验未闭环                                              | 用户导入坏包时得到 ready/warning 假象                           | `import.preview` 复用完整 validator，暴露 conflictStrategy，并生成可执行 importPlan                                         |
| AC-GAP-08 | High     | 敏感信息与 metadata 脱敏扫描远低于 checklist 要求                                                                                        | 真实密钥、客户/人员/Owner/PDSA 信息可能进入发布包               | 独立 sensitive/compliance scanner，覆盖 manifest/config/README/workspace/SKILL.md                                           |
| AC-GAP-09 | High     | Renderer 大量页面由 fixtures 驱动，按钮无 mutation，表单 uncontrolled                                                                    | 看起来有功能但无法真实扫描、编辑、安装、搜索、聊天、导入导出    | 建立 feature container：React Query 管服务端事实数据，Zustand 只管 UI selection                                             |
| AC-GAP-10 | High     | Chat 调试目标与安装目标写完整草稿 config，未复用 runtime schema projector                                                                | 调试行为与真实安装不一致，旧 runtime 可能因未知字段失败         | chat draft 与 install 共用 projector，draft 元数据写状态文件                                                                |
| AC-GAP-11 | High     | E2E/RC 大量 mock，`mac-package-smoke` 不构建真实 DMG、不启动打包态 app                                                                   | RC 通过不能证明 DMG 可安装、可打开、可签名/公证                 | 区分 service harness、Electron E2E、packaged mac release E2E                                                                |
| AC-GAP-12 | High     | mac packaging 配置和测试不足，签名/公证 fail-closed、entitlements 最小化、asar 产物检查缺失                                              | 用户下载后可能被 Gatekeeper 阻断，或包内资源缺失/过宽权限       | release 脚本串联 typecheck/test/build/sign/notarize/verify，并检查真实产物                                                  |

### 16.2 AI 最小实现粒度与 TDD 准出要求

每个任务必须遵循 TDD：先写失败测试，再实现最小代码，再重构；不得把多个独立风险点合并成一次“大改”。每个任务完成前至少运行对应 focused tests、`npm run typecheck`，涉及格式变化时运行 `npm run format`。

**落地状态审查口径（2026-05-16）：**

- `✅ 完成`：验收条款有真实实现与测试证据，且不是只靠 UI 壳、fixture 或 mock harness。
- `🟡 部分完成`：有 service/RPC/UI/测试中的一部分证据，但缺少某些验收条款、真实端到端链路或产物级验证。
- `❌ 未完成`：核心功能未实现，或当前证据主要是占位/mock，不能支撑验收。
- 当前审查汇总：✅ 完成 24 / 24，🟡 部分完成 0 / 24，❌ 未完成 0 / 24；严格完成占比 **100%**（若部分完成按 0.5 折算，折算进度 **100%**）。
- 后续维护要求：每完成一个 AC-HARDEN 任务，必须同步更新本表的“落地状态”“审查备注”和上方完成占比；不得只在对话中声明完成。

| 任务 ID      | 落地状态    | 最小实现粒度                                    | 必改范围                                                                                    | TDD 准出                                                                                                                                                                                                            | 审查备注                                                                                                                                                                                                                |
| ------------ | ----------- | ----------------------------------------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| AC-HARDEN-01 | ✅ 完成     | 补齐 pack validator 的 manifest/config 基础准入 | `packValidator.ts`、`packValidator.test.ts`                                                 | `packageType` 非 `openclaw-agent-pack` blocked；pack/agent semver 非法 blocked；`promptsCount/testCasesCount` 与 config 长度不一致 blocked；缺 workspace/config 引用 blocked                                        | pack validator 输入已补 `workspaceFiles` 并阻断 manifest workspace 引用未落盘的包；import preview 与 export checklist 均复用该校验，覆盖 packageType、semver、count、config 引用与 workspace 引用存在性；focused unit tests 与 `typecheck` PASS。                                                                                 |
| AC-HARDEN-02 | ✅ 完成     | providers/model 与 testCase 字段强校验          | `packValidator.ts`、contracts/tests                                                         | `config.providers` 缺失、非数组、非空均 blocked；`config.model` 缺失或非空 blocked；testCase 缺 `description/expected/tags`、id 重复、`timeoutSec > 600` blocked                                                    | 实现和单测覆盖 providers/model 与 testCase 必填、重复 id、timeout 上界。                                                                                                                                                |
| AC-HARDEN-03 | ✅ 完成     | OpenClaw/Node semver range preflight            | `agentPreflight.ts`、preflight tests                                                        | `>=0.5.0 <2.0.0` 对 `1.4.0` passed、对 `2.0.0` blocked；manifest 与 config compat 交集为空 blocked；`openclawMax` 超上界 blocked；失败时未调用任何 write/mkdir/install mock                                         | preflight 服务覆盖 range/交集/openclawMax；安装服务已在 profile mkdir、config/workspace write、OpenClaw install 前强制执行 compat preflight，RPC install contract 透传 manifest/config/runtime 字段；focused unit tests 与 `typecheck` PASS。 |
| AC-HARDEN-04 | ✅ 完成     | runtime schema projector                        | 新增或扩展 runtime projector、`agentInstall.ts`、`chatPrepareTarget.ts`                     | 投影结果只含 stable runtime 字段；不含 `icon/avatar/logo/providers/prompts/testCases/validation`；`tools.profile/fs/exec/elevated` 默认被剥离或因 compat 不足 blocked                                               | runtime projector 已被 install/chat prepare 复用，稳定字段剥离与 elevated compat blocker 有测试。                                                                                                                       |
| AC-HARDEN-05 | ✅ 完成     | canonical/runtime 安装模型与状态文件            | `agentInstall.ts`、`agentManager.ts`、安装 tests                                            | 安装后 runtime agent/workspace 以最终 `agentId` 分离；状态文件含 `packId/templateId/agentVersion/prompts/testCases/validation`；同模板安装两个实例不互相覆盖；`main.subagents.allowAgents` 只追加最终 agentId       | runtime profile、workspace、状态文件、多实例隔离与 allowAgents 最终 ID 投影已覆盖。                                                                                                                                     |
| AC-HARDEN-06 | ✅ 完成     | 安装后 smoke validation                         | `testcaseRunner.ts`、`agentInstall.ts`、tests                                               | 至少执行 `tags` 含 `smoke` 的 testCases；失败时 agent 状态为 failed/blocked 且 validation 写入状态文件；`--skip-validate` 或 GUI skip 必须有显式用户动作和日志                                                      | smoke 执行、失败状态、显式 skip 日志已覆盖；存在 smoke testCases 但缺 validation deps 时安装服务会在 mkdir/write/install 前 fail-closed，避免静默 `not-run` 安装成功；focused unit tests 与 `typecheck` PASS。        |
| AC-HARDEN-07 | ✅ 完成     | 统一敏感信息与 metadata 合规扫描器              | 新增 `sensitiveScanner.ts`、接入 `exportChecklist/importPreview/skillZipImport/skillVendor` | `BEGIN PRIVATE KEY`、Bearer/JWT/Cookie、AK/SK、连接串 blocked；`metadata.owner/pdsaOwner/客户场景/制作人/manager` blocked；`<YOUR_API_KEY>`、`${API_KEY}` 不误报；finding 包含文件路径、字段路径、命中关键词、建议  | scanner 已覆盖私钥、Bearer/JWT/Cookie、凭据赋值、连接串，并允许 `${API_KEY}`/`<YOUR_API_KEY>` 占位符；metadata owner/pdsaOwner/客户场景/制作人/manager 均 blocked；export/import 风险与 skill zip/vendor 阻断错误已保留 path/field/keyword/suggestion；focused unit tests 与 `typecheck` PASS。 |
| AC-HARDEN-08 | ✅ 完成     | Skill 固化安全闭环                              | `skillVendor.ts`、tests                                                                     | 下载包中 `../x`、绝对路径、空路径拒绝且不写文件；`found=false` 或网络/JSON 错误 blocked；旧 source map 可规范化为结构化数组；固化后 `source: local` 且 `path` 在 `workspace/skills/` 内                             | 路径逃逸、空路径、found=false、旧 source map、固化后 local/path 均有实现和测试。                                                                                                                                        |
| AC-HARDEN-09 | ✅ 完成     | Skill ZIP 导入 frontmatter 与重命名修复         | `skillZipImport.ts`、tests                                                                  | 缺 `SKILL.md` blocked；frontmatter `name` 缺失自动补齐为目录名；name 与目录不一致输出 repair；`SKILL.md` 含敏感内容 blocked；rename 后写入路径使用最终 skillName                                                    | 缺 SKILL.md、frontmatter 补齐/修复、敏感内容阻断、rename 最终路径均已覆盖。                                                                                                                                             |
| AC-HARDEN-10 | ✅ 完成     | 导入预览完整校验与冲突策略                      | `importPreview.ts`、router/preload/contracts、tests                                         | manifest JSON 非法 blocked；manifest 引用缺 config/workspace blocked；冲突无 strategy 返回 `needs-strategy`；传入 rename/overwrite/skip 生成明确 action；router/preload 暴露 `conflictStrategy`                     | import preview 已阻断非法 manifest JSON、复用完整 pack validator 校验 config 引用/字段/计数，并校验 workspace 引用存在；冲突策略 importPlan 保持覆盖。                                                                   |
| AC-HARDEN-11 | ✅ 完成     | 真实 heavy worker handlers                      | `taskWorkerOrchestrator.ts`、router default worker、service tests                           | `template-scan` 调用真实扫描并返回 findings；`sensitive-scan` 命中敏感项 blocked；`pack-export` 在 checklist blocked 时拒绝；cancel 后不得继续写文件；task result 包含 artifacts/finding counts                     | template-scan/sensitive-scan/pack-export/cancel 与 `zip-import` 默认 worker 均已覆盖；zip-import 会先 preview/block，再 stage 到 temporary root，取消时停止后续写入并 rollback。                                      |
| AC-HARDEN-12 | ✅ 完成     | 补齐执行型 RPC 与 preload API                   | `router.ts`、`preload/api.ts`、`shared/contracts/app.ts`、RPC/preload tests                 | preload channel 与 router `channels()` 完全一致；`agent.install/uninstall/sync`、`import.stage`、`skill.vendor/importZip`、`export.create/verify` 均有 zod input/output；blocked checklist 时 export API 拒绝       | shared contracts 已补齐执行型 RPC 的 zod input/output schema，router 复用共享 schema 注册 agent/import/skill/export/task 执行面；preload channel 与 router surface 已由 RPC 测试验证一致，blocked checklist 仍拒绝 export。 |
| AC-HARDEN-13 | ✅ 完成     | Renderer 去 fixture 化的数据容器                | `AppShell`、feature containers、renderer tests                                              | mock RPC 返回真实模板/Agent 后页面不出现 demo fixtures；loading/success/error 三态可见；mutation success 后 invalidate 对应 query；feature container 不直接 import AppShell fixture                                 | AppShell 容器已移除内联 demo fixtures；TemplateEditor/Chat 缺少扫描数据时显示 loading/empty/error 状态，ImportExport 仅展示 RPC mutation 返回结果，Settings 由 app/openclaw/update/task query 数据派生诊断。          |
| AC-HARDEN-14 | ✅ 完成     | TemplateEditor 受控表单与 wizard                | `TemplateEditor.tsx`、renderer tests                                                        | 修改 displayName/prompts 后 save mutation 收到新值；少于 3 prompts 阻断；点击 step 只显示当前主编辑区；保存失败跳转并聚焦首个 blocking 字段                                                                         | TemplateEditor 输入已移除 readOnly 并通过 `onDraftChange` 受控更新；AppShell 维护编辑草稿、wizard active step 与 saveAttempted 状态，并将保存前校验 mutation 接到 `template.validate` payload；阻断项仍跳转到首个字段。 |
| AC-HARDEN-15 | ✅ 完成     | TemplateLibrary 真实扫描与选择加载              | `TemplateLibrary.tsx`、container、renderer tests                                            | 点击重新扫描调用 `task.enqueueWorker({ type: 'template-scan' })`；scan success 展示 task 返回模板；选择模板后编辑器显示该模板数据；组件不再使用 `dangerouslySetInnerHTML`                                           | 重新扫描、task result 展示、选择后编辑器加载和 XSS 修复已落地；无 root 时禁用扫描并显示添加根目录引导，running/failed template-scan 已接 `task.cancel/retry` payload。                                                   |
| AC-HARDEN-16 | ✅ 完成     | SkillCenter 搜索、固化、Zip 导入动作            | `SkillCenter.tsx`、container、renderer tests                                                | 输入 query 回车调用 `skill.search`；搜索 unavailable 显示可重试错误；点击固化后模板 draft 中 skill 变 `local`；恶意 zip 显示 blocker 且导入按钮 disabled                                                            | 搜索、unavailable、固化 mutation 和 draft local 合并已落地；安全 zip 导入按钮渲染 `skill.importZip` payload 并接入 mutation/result/error 状态，恶意 zip blocker 会隐藏 payload 且禁用导入。                              |
| AC-HARDEN-17 | ✅ 完成     | AgentManager 安装/同步/卸载/回滚动作            | `AgentManager.tsx`、container、renderer tests                                               | `agent.listInstalled` 驱动列表；preflight blocker 时安装按钮 disabled；同步失败显示 rollback；卸载要求确认且不会删除 canonical template                                                                             | renderer action/payload/确认/rollback UI 已接；install/sync payload 现在从 template-scan canonical 数据映射 packId/config/prompts/testCases/skills/workspaceFiles/version/hash，AgentManager diff 展示 version/contentHash 变化；`npm run test:renderer` 与 `npm run typecheck:web` PASS。                    |
| AC-HARDEN-18 | ✅ 完成     | ChatDebugger 真实 OpenClaw 调试闭环             | `ChatDebugger.tsx`、chat RPC/services、renderer/e2e tests                                   | 选择 template draft 后调用 `chat.prepareTarget`；发送消息产生 user message 与 started/delta/completed events；cancel 调用 runtime cancel；保存为 Prompt/TestCase 草稿更新当前模板；临时 profile cleanup 有测试             | router/preload/shared contracts 已暴露 `chat.prepareTarget/send/cancel/saveAsPrompt/saveAsTestCase`；ChatDebugger 容器从扫描模板构造调试目标与真实 action payload，Prompt/TestCase 保存按钮分别暴露独立 payload/action；send/cancel/save 走 chat service，cleanup 由 lifecycle 单测覆盖。 |
| AC-HARDEN-19 | ✅ 完成     | Import/Export 页面执行闭环                      | `ImportExportPage.tsx`、container、renderer/e2e tests                                       | 选择目录/zip 后调用 preview；切换 conflict strategy 更新 plan；checklist blocker 时导出 disabled；修复后可导出；导出完成自动 reimport verify 并展示失败 finding；导出报告包含版本 diff 摘要与 quality gate 摘要。                                                     | `rpcQueries` 已暴露 `import.preview/stage` 与 `export.buildChecklist/create/verify` mutation；ImportExport 容器从扫描模板构造真实导入/导出 payload，页面渲染可执行 action payload；导出 payload/report 已包含 `VersionDiffSummary` 与 `QualityGateSummary`，缺 cost/toolSpans 等指标时显式显示 `B-incomplete`，并通过 renderer 测试与 `typecheck:web` 验证。           |
| AC-HARDEN-20 | ✅ 完成     | TaskCenter 接入 main task RPC                   | `TaskCenter.tsx`、task store/query、renderer tests                                          | `task.list` 驱动任务列表；点击 cancel/retry 调用 `window.api.task.cancel/retry`；日志通过 `task.logs({ page,pageSize })` 分页加载；running→success polling 可刷新 UI                                                | `rpcQueries` 已暴露 `task.logs/cancel/retry`；Dashboard 中的 TaskCenter 容器通过 React Query 读取 `task.list` 与分页日志，渲染 cancel/retry/logs payload，并以 2000ms polling 刷新任务列表。                               |
| AC-HARDEN-21 | ✅ 完成     | Inspector 修复动作注册表                        | `InspectorPanel.tsx`、inspector store、renderer tests                                       | `skill-source-not-vendored` 导航到 SkillCenter 并预选 skill；`missing-workspace-doc` 导航到 TemplateEditor workspace step；close 后面板收起，不继续展示旧 finding                                                   | Inspector 已根据 finding code/field/path 生成修复 action metadata；AppShell 将修复 action 接到 workspace/template/skillQuery 导航；`close()` 清空 target/findings/logs/suggestions，renderer 测试覆盖 stale finding 清理。 |
| AC-HARDEN-22 | ✅ 完成     | 真实 Electron E2E runner                        | e2e 配置、Electron tests                                                                    | 测试必须实际 launch Electron；真实 BrowserWindow 中 `process/require/ipcRenderer` 不可访问；`window.api` 只暴露 allowlist；真实 IPC roundtrip 成功；非 allowlist navigation/window.open/permission 被拒绝           | 新增真实 Electron probe E2E：先 build 再启动 `out/main/index.js` 创建 BrowserWindow，断言 renderer 无 `process/require/ipcRenderer`、`window.api` 仅暴露 allowlist、`getAppInfo` IPC roundtrip 成功，且外部 navigation/window.open/permission 被拒绝。 |
| AC-HARDEN-23 | ✅ 完成     | 真实 mac DMG release smoke                      | package scripts、release tests                                                              | `release:mac` 串联 typecheck、unit/electron/e2e、build、sign、notarize、verify；`dist/*.dmg` 存在；DMG 可挂载并定位 `.app`；`codesign --verify`、`spctl --assess`、`stapler validate` 失败则红                      | 新增 `release:mac` 串联 typecheck、unit/electron/e2e、mac build 与真实 DMG smoke verifier；`release-mac-smoke.mjs` 会查找 `dist/*.dmg`、挂载 DMG、定位 `.app`，并 fail-closed 执行 `codesign --verify`、`spctl --assess`、`stapler validate`，electron/releaseCandidate 测试覆盖成功与 stapler 失败分支。 |
| AC-HARDEN-24 | ✅ 完成     | packaging 资源、asar 与 updater 准入            | `electron-builder.yml`、packaging tests                                                     | `example.com` release URL 失败；`app.asar` 不含 `tests/src/fixtures`；OpenClaw runtime 位于预期 `Resources/openclaw` 或明确 unsigned 模式；entitlements 只允许批准项并有理由；缺签名/公证凭据时 release fail-closed | packaging 配置已显式排除 `tests/**`、fixtures 与 `__fixtures__`，OpenClaw/native 资源目录有 release placeholder 并通过 `extraResources` 放到 Resources；update URL 改为 `AGENT_CREATOR_UPDATE_BASE_URL` 且 preflight 拒绝 example.com/非 https/缺签名公证变量；entitlements 收敛为批准项并逐项注释，packaging/release smoke 测试覆盖缺凭据 fail-closed。 |

### 16.3 任务执行顺序建议

1. **先补安全与准入底座**：AC-HARDEN-01 ~ AC-HARDEN-10。没有完整 validator、compat、projector、scanner 前，GUI 执行动作容易把坏包写入磁盘或 runtime。
2. **再补主进程执行闭环**：AC-HARDEN-11 ~ AC-HARDEN-12。所有重任务和执行型 RPC 必须先可测试、可取消、可失败、可恢复。
3. **再补 renderer 真实交互**：AC-HARDEN-13 ~ AC-HARDEN-21。页面必须从 RPC/query 驱动，fixtures 只允许存在于测试或 story。
4. **最后补交付级 E2E 与 mac release**：AC-HARDEN-22 ~ AC-HARDEN-24。service harness 只能作为快速集成测试，不能作为 DMG 发布准入。

### 16.4 准出红线

- [ ] 新增功能不得只新增 UI 壳；必须有 renderer 操作 → preload → IPC/router → service → artifact/state 的端到端测试或分层替代证据。
- [ ] 任何标记为 `passed/success/ready` 的任务必须有真实检查结果或产物；禁止默认 worker 返回 accepted 即代表成功。
- [ ] 任何写文件、安装、导出、固化、解压动作必须先完成路径 containment、兼容性、敏感信息与合规 preflight。
- [ ] 发布态 RC 不得以 `:mock` evidence 作为唯一证据；mock harness 只能用于快速回归。
- [ ] macOS release 准入必须使用真实打包产物；未签名/未公证模式只能用于本地开发，不能标记为可交付 DMG。
