# writing_reference.md — Method 边角料速查（SchemaGen）

供论文 Method 章节引用的事实性素材。来源：`README.md`、`docs/spec_cpmk_annotation.md`、
`distill_runlog.py` / `analyze_runlog.py` / `compile.py` / `inject_k.py`（及 ALFWorld 对应脚本）。

---

## 1. C / P / M / K 划分

一份可运行 schema（`task_spec.json` + `subtask_spec.json`）按"知识来源"分解为四层：

| 层 | 名称 | 领域相关? | 执行器(8B)相关? | 需要运行反馈? | 来源 |
|---|---|---|---|---|---|
| **C** | Compiled skeleton（编译骨架） | 是 | 否 | **否** — 从 `workflow.md` + `tools.py` 机械导出 | 文档→IR→编译 |
| **P** | Structural invariants（结构不变量） | 否 | 否 | **否** — 静态 lint / 编译器检查 | 编译器规则 |
| **M** | Model-capability priors（执行器能力先验） | 否 | **是**（按 8B 档位调） | **否** — 模板，按执行器 tier 挂载 | 执行器 profile |
| **K** | Domain-perception residue（领域感知残差） | 是 | 是 | **是（有界）** — 运行日志确认措辞 | 失败反馈回路 |

- C 不并入 P/M/K：它是每个领域重新生成的主体，按体积占 ~65–75%；若把 C 折进 P 会虚高"免费先验"的占比。
- 剩余设计决策的划分（手写 telecom spec 的标注，18 项）：P 6 项 (~33%)、M 7 项 (~39%)、K 5 项 (~28%)；按行数体积 M ~13%、P ~9%、K ~6%。
- **K 的操作性定义**："文档驱动的生成器（Tier-1+2, 即 C+P+M）必然漏掉、必须由修复回路补回的东西"。它不在文档里——是"这个执行器在哪儿会看错"的经验知识。

### 各层内容举例

- **C**：节点/子任务、工具与参数、状态字段写入、触发条件、goal 映射——纯粹是 workflow 文档 + 工具源码的编译产物。
- **P**（编译器 lint，与领域无关）：gated-sticky walk 的全局短路；写操作 allow-list；共享非终端子任务不得写 `resolved`；`done_when_all` 必须覆盖所有下游 guard 读取的字段；`escalated` 阻断下游；派生路由布尔量（DSL 无 NOT/IN）。此外 compile.py 还做可终止性/可达性修复：可满足的 enum done、延迟生效 fix 降级、guard 展平为无括号 DNF、丢弃无工具节点、幂等 fix 的 null-tolerant gate、dep-lint（guard 读的字段无生产者→注入读工具）等。
- **M**（8B 脚手架模板）：一子任务一工具（拆多工具步骤）、`retest_guard`、`on_enter_reset` 清陈旧字段、CHECK_* 节点"只读不修"、toggle "至多调用一次"、guard 写成 `!= goal` 而非 `== 精确值`、带 worked example 的详细 `executor_sys_rules`。
- **K**（telecom 中共 5 个概念、广播到 ~17 个位点；修复预算按概念数 5 计，广播是静态 pass）：
  - K1 信号 'Excellent' 是信号强度不是网速（只能由 `run_speed_test` 设置 speed）— 两个工具输出同一字符串、语义碰撞；
  - K2 `can_send_mms` 输出含 'cannot'/'not' → false（8B 把否定句读成肯定）；
  - K3/K4 APN/MMSC 的 'broken' / 'Not Set' 哨兵值语义；
  - K5 合同到期日与钉死的 current_date 严格早于比较（锚点+反错示例是场景特定的）。
- 可写进论文的细分观察：5 个 K 中 ≥3 个（K1/K3/K4，字符串碰撞/哨兵模式）可由静态审计器从工具输出样本**提名**、可能免运行预置；只有 K2 这类否定解析真正需要 8B 先失败一次才能确定措辞；K5 半 P 半 K。

---

## 2. K induction：从失败中学，不从成功轨迹学

**回答"是否从 failure 和 success 学习"：默认只从失败案例学习（`reward == 0` 的任务）。**
成功信息有两种受限形式进入回路，但都不是"从成功轨迹归纳"：

1. 每个失败 case 内嵌该任务的 **success_criteria**（环境的 `expected_actions` + `env_assertions`，即 env 的 ground truth，非 golden traces）——告诉分析器"成功本来需要什么"，用作诊断参照；
2. `distill_runlog.py --all` 可以把通过的任务也打包进 cases（ALFWorld 版同理），但**默认关闭**，正常流程不用。

全回路不读 golden：`compile.py` 从不读 golden，`diff.py` 是唯一的 golden 读取方且 eval-only（diff 数字不得回流生成/选择，防泄漏）。

### 回路三步（telecom；ALFWorld 结构相同）

```
tau2 run → distill_runlog.py → cases.json → analyze_runlog.py → repairs.json → compile.py 注入
           (本地纯蒸馏,无模型)              (外部大模型诊断)              (write-scope 锁定)
```

**Step 1 — 蒸馏（本地、无模型调用、无 golden）**：从 run 的 `results.json` 里筛出 reward=0 的仿真，每个压成紧凑 case：工具调用轨迹（连续相同调用折叠成 repeat 计数——重复 ≥5 次即 loop 签名）、工具输出截断到 140 字符、`termination_reason`、failure_signal（未满足的 env assertions、缺失/错误 actions、loop）、success_criteria。

**Step 2 — 诊断（外部大模型，如 GPT-5.5）**：prompt = cases.json + 当前 spec 的**相关子集**（只带失败轨迹中出现过工具的子任务定义，保持 prompt 精简）+ workflow 文档（ground-truth 流程）。要求逐 case 诊断失败原因并提出 repair，硬约束：
- **只能编辑已有 subtask 的 `parse_rules` / `executor_sys_rules` 文本**；不得新增/删除子任务、不得改 trigger/guard/allow-list/done_when_all/sequence；
- 若真正的修法是结构性的，报 `kind="STRUCTURAL"`——**上报给人、不自动应用**；
- 每条 repair 必须**引用具体日志证据**（工具输出原文或 loop）；
- 措辞面向字面阅读的 8B：显式两分支值映射、字面哨兵处理；
- 分类 `kind`："R" = 领域感知 caveat（即 K）、"P" = 编译器应始终 emit 的可泛化措辞、"STRUCTURAL" = 需人工。
- 输出为结构化 JSON：`{addresses_task_ids, subtask_type, field, evidence, diagnosis, proposed_text, kind}`。

**Step 3 — 注入（write-scope 锁定）**：`compile.py` 自动注入 `<WS>/repairs.json`，只允许落到 `parse_rules` / `executor_sys_rules` 两个文本面（注入时二次强制约束）；结构性提案打印报告后跳过。**回路自演化但结构不漂移**。ALFWorld 版的两个写面是 `executor_sys_rules`（REPLACE，上限 3 条）和 `operation_space` 末尾 `[EXPERIENCE NOTES]` 段（APPEND 一行）。

### 另一条路：静态注入（对照/消融用）

`inject_k.py` 把人工撰写的 `k_caveats.json` 直接放置到相关子任务（放置规则：显式子任务列表，或"retest 工具是 X → 挂 caveat Y"的可推导 tool+field 匹配），追加到同样两个文本面，幂等、同样不改结构、不读 golden。快、不需要跑 benchmark。

---

## 3. 顺手可用的数字/表述

- telecom_strat90（90 任务、1–8 层叠加故障、本地 qwen3-8b）：**89/90 = 98.9%，0 超时**；唯一失误是 depth-6 MMS（长链上 SLM 逐步误差累积，非 schema 缺陷）。手写 sealed spec 上限 2285/2285。
- 分数构成的叙述："C+P+M（纯文档结构）给出无超时骨架；薄 K 层（少量领域感知 caveat，经运行日志回路从真实失败中学得，无 golden）补齐其余。"
- 泛化：同一 pipeline 已移植 ALFWorld（第三个领域，ESSA/LightWM-teamwork 目标），K 回路同构。
- golden attach 是显式、带 provenance 戳的偏离开关（`gen_ir.py --golden`，默认关；`provenance.json` 随 spec 进 eval），golden-assisted 数字必须单独报告。
- 诚实性 caveat：C/P/M/K 的手写 spec 标注是 *a priori* 眼估（非测量），边界项保守推向 K（修复工作量的上界）；最终由 "编译器输出 vs 手写 spec 的 diff" 验证——残差即真实 K。
