# SchemaGen 泛化性 Benchmark 选型调研

> 目的：为 SchemaGen 的**泛化性**主张挑选验证 benchmark。
> 主张 = **SchemaGen 喂新域的 docs+tools → 自动生成 schema → 8B 跑出高 solo 成功率，且不靠逐域手调**。
> 现状：tau2-bench telecom 已达 ~89.5%（SchemaGen 初版）。
> 调研日期：2026-06-23。

---

## 选型标准（schema/LightWM 范式 + 泛化线优先级）

一个 bench 要纳入**泛化性主证据**，必须同时满足：

1. **solo / 无 user simulator** —— 这条线刻意规避 user 这个不稳定噪声源；变量应来自 schema 质量，不是 flaky 的 user sim。
2. **任务前置全指定** —— 任务一次性说清，agent 无需向 user 追问。
3. **状态化程序判定（state-based）** —— 确定性成功率，不靠 LLM-judge 模糊评分。
4. **policy / SOP / 决策树足够丰富** —— SchemaGen 有东西可编译进 schema；horizon 足够长，崩溃才会发生、schema 才有价值。
5. 加分：**判定不泄漏 golden**（契合 SchemaGen "diff is EVAL-ONLY, golden=leakage" 纪律）。

> 注：**pass^k 稳定性已在 tau 上做掉**，不是这条线的目标。
> 注：**自带 user simulator 是减分项**（引入要规避的不稳定），不是加分项。

---

## 排序结论

| Bench | 适配度 | 关键事实（已核实） | 判断 |
|---|---|---|---|
| **AppWorld** (ACL'24 best resource) | ★★★ **首选** | 无 user sim：任务=固定 instruction + supervisor；**state-based 单元测试**（前后快照，查"该变的变了 + 不该变的没动"）；自带 **FunctionCallingAgent + MCP server，一行切到工具调用模式**；750 任务 / 457 API / 9 apps / ~101 表；最强开源模型仅 TGC≈24（Test-N）→ headroom 极大；solution 加密防训练泄漏 | MCP 工具模式消解 code-gen 模态错位；state-test = 确定性 solo 指标；答案加密契合 SchemaGen 反泄漏纪律。**这条线最好的 bench** |
| **Agent-Diff** (2026.02) | ★★★ 强 | **state-diff 合约** ΔS=Diff(S0,S1)，纯 outcome、无 user；真实企业 API（Slack/Box/Linear/gCalendar）沙箱化；224 任务 / 4 服务；错误分布 **reasoning 53.6% / param 43.3% / 幻觉 36.8%** | 那三类失败正是 world-model/schema 该压制的 → 叙事贴合度极高。**风险**：新、规模小、未经检验；默认 scripting/code-exec 层，需确认有无纯工具调用入口 |
| **CRMArena（单轮 / 原版）** | ★★ 好（限单轮） | function-call；任务类别字面含 **Policy Compliance + Workflow Execution**（=schema 编码物）；**只取单轮子集**，避开 Pro 的 multi-turn persona（=不要的 user sim） | 企业 policy 味最浓；**基建重（要 Salesforce sandbox）**；务必只用单轮 |
| **ToolHop** (ACL'25) | △ 便宜广度 | query-driven、无交互 user、本地可执行工具、可验证答案；995 query / 3912 tool；GPT-4o 49% | 无 user + 本地执行 = 基建最轻；但偏"多跳工具依赖分解"，**policy/SOP 单薄**，schema 卸载展示不足，近 AppBench 的规划轴 |
| ~~ToolSandbox~~ (Apple) | ✗ 出局 | 内置 user simulator 是设计核心（on-policy 对话评测） | 正是要规避的 user 不稳定源 |
| ~~AppBench~~ (EMNLP'24) | ✗ 出局 | 单轮静态 API 规划（把多轮对话压成一条指令 → 规划 API DAG），**无 stateful horizon** | 无崩溃可压；测的是组合规划，正交于 headline。可作次要"规划"轴，别当泛化主证据 |
| ~~WorkArena / SaaS-Bench / WebArena~~ | ✗ 出局 | web/DOM/多模态 | 瓶颈在感知 grounding，不在 control，schema 帮不上 |
| ~~BFCL v3/v4 / ACEBench~~ | △ 仅 sanity | FC 准确率，policy 层薄 | 只能当底线对照 |

---

## retail/airline 的张力（重要）

tau2 自身记录：**telecom 是 ticket-backed 所以 solo-capable；airline/retail = 0 tickets，interaction-only，必须靠 user simulator**。

→ 原计划"等动态调度 user 模式好了再上 retail/airline"，恰恰把要规避的 **user 不稳定因素请回来**。在 SchemaGen 泛化线上，retail/airline 是 tau2 家族里**最不对齐**的两个。

**建议**：retail/airline 留给 pass 稳定性 / 对话线（user 模式本就是为它们做的），**不算进 SchemaGen 泛化性主证据**。泛化主证据用 solo 的 AppWorld / Agent-Diff。

---

## 推荐方案：2 主 + 1 可选

- **主加（solo 泛化主证据）**：**AppWorld + Agent-Diff**
  - 一个个人-apps 域、一个企业-SaaS 域；都是 state-based 无 user、确定性判定；docs 丰富供 SchemaGen 编译；判定不泄漏 golden。
  - 两个不同域 + 不同来源 = 站得住的跨基准泛化。
- **可选第三（重 policy 味）**：CRMArena 单轮子集（若接受 Salesforce sandbox 成本）。
- **便宜兜底**：ToolHop 作轻量 solo 广度点，非主证据。

**故事线**：telecom（tau2, ~89.5%）+ AppWorld + Agent-Diff = 三个 solo、程序化、无 user 的域，全用 SchemaGen 自动产 schema，比成功率 → 直接证"SchemaGen 跨域泛化"。

---

## 落地优先级与待办

1. **AppWorld 先落地**：成熟、MCP 工具调用模式贴 DSL 范式、state-test 干净、headroom 大。
2. **Agent-Diff 开放风险**：默认 code-exec，需确认有无工具调用入口（否则 schema 得驱动代码）。
3. **接入成本待摸**（两者皆需）：能否离线跑 / 是否吃 chat-completions 本地 8B / 工具调用接口形态 / 评测脚本调用方式。
4. **待拍板**：retail/airline 是否按上述切分划给对话线。

---

## Sources

- AppWorld — https://arxiv.org/abs/2407.18901 · https://github.com/StonyBrookNLP/appworld · https://appworld.dev/
- Agent-Diff — https://arxiv.org/abs/2602.11224 · https://github.com/agent-diff-bench/agent-diff
- CRMArena — https://arxiv.org/abs/2411.02305
- CRMArena-Pro — https://arxiv.org/abs/2505.18878
- ToolHop — https://arxiv.org/abs/2501.02506
- ToolSandbox — https://arxiv.org/abs/2408.04682
- AppBench (EMNLP'24) — https://aclanthology.org/2024.emnlp-main.856/
- WorkArena++ — https://openreview.net/forum?id=PCjK8dqrWW
- τ²-bench — https://arxiv.org/pdf/2506.07982
