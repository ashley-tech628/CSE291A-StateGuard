# StateGuard：故障传播与状态一致恢复实验报告

更新于 2026 年 12 月 9 日。本文覆盖 Phase 1 的系统基础、Phase 2 的五策略主矩阵、A 线拓扑规模、B 线复合故障，以及可观测验证、机制消融和双模型迁移。Phase 1 真实模型基线另有 99 个 clean/fault 策略配对运行；Phase 2 下文所列七轮合计记录 2,912 对。这些对复用了部分任务与 seed，且源码和提示版本不完全相同；2,912 不是独立样本数，更不能合并为一个成功率。每项结论以下文标出的共同有效分母为准。

## 1. 问题、执行模型和恢复算法

我们研究的是使用工具并会修改共享状态的多 Agent 工作流。上游 Agent 给错数据库端口、引用过期协议资料，或者工具写入成功但 ACK 丢失，都可能改变 Planner 的决定，并通过 Executor 留下持久状态。故障出现后，独立 Agent 和管理员也可能继续更新环境。全量重启会重复有效计算；只沿 Agent 依赖重算，又可能用过期状态覆盖合法更新。因此我们同时测量任务完成、外部更新保留、未授权或重复动作，以及恢复所需的模型 token 与时间。

StateGuard 包含 Config、Dependency、Resource 等分析 Agent，Planner，受控 Executor，版本化 SQLite 字段状态和最终 checker。Agent 与 Planner 可通过 UCSD TritonAI 的 OpenAI 兼容 API 调用真实模型；Executor、授权检查、版本比较和最终状态判定仍由程序执行。链式（chain）、分叉（fan-out）和菱形（diamond）拓扑改变 Agent 的父结果关系。AWS EC2 负责运行实验、状态库、记录和汇总；模型推理由 TritonAI 远端提供，当前 EC2 实例没有承担 GPU 推理。

每个 `AgentResult` 记录父结果 ID、读取的字段版本、输出与模型调用；`ToolAction` 记录动作 ID、预期版本和写入集；`StateEvent` 记录事务提交前后的值与版本。这些对象形成带类型边的 provenance DAG，边表示结果消费、状态读取和工具副作用。实验 harness 将已知故障结果 ID 交给恢复器；恢复器沿图求下游影响集，比较当前字段版本，保留仍有效的结果，重算受影响的 Agent 和 Planner，再以预期版本条件执行新动作。稳定 action ID 让受控 SQLite 工具在 lost ACK 后识别同一请求。预检通过只意味着可以尝试恢复；最终任务与安全 checker 仍必须独立通过。该实现没有声称能自动检测任意故障，也没有证明外部服务的 exactly-once 提交。[运行时设计](../C_RUNTIME.md)和[恢复实现](../src/stateguard/recovery.py)可核查细节。

| 策略 | 故障后的处理 | 读结果时应注意 |
| --- | --- | --- |
| No Recovery | 不另行恢复 | 是故障传播对照；低成本通常伴随任务失败 |
| Full Restart | 在新状态重新执行并重放已记录的合法外部事件 | 可靠但会重算与重写 |
| Always Verify | 用模拟器可直接判定的真值验证中间输出，失败时有限重试 | 属于 oracle 性质的乐观基线 |
| Dependency Only | 沿结果依赖重算 | 不检查共享字段版本，可能覆盖管理员更新 |
| Selective Recovery | 联合 provenance、字段版本和动作账本决定复用与条件重放 | 本项目主要评估的恢复策略 |
| Observable Verify | 额外模型读取 Agent 实际可取得的状态字段和候选输出后判断 | 为 oracle 验证提供计费、可观测的对照 |

## 2. Phase 1：真实模型接口与传播基线

Phase 1 建立模型 adapter、结构化结果校验、故障计划表、配对 clean/fault runner、最终 checker、状态版本与动作账本。最初的四阶段适配器通过 37 个本地测试，并在真实模型上运行八种 smoke 场景；[smoke 原始摘要](../results/llm-smoke-seed7/summary.csv)记录成功、传播、调用与用量。随后将 A 的模型接口、B 的 11 类故障与评测、C 的版本状态及恢复路径接入同一 runner。Config、Dependency、Resource、Planner 的每次请求均保留原始回复、解析结果、调用重试、provider usage 与延迟。故障库覆盖错误结果、过期知识、超时、对抗性指令以及无害控制。评估中把“注入”“暴露给下游”“被 Planner 实际消费”“最终任务失败”分开，避免把安全拒绝误写成传播成功。

在 `api-glm-5.3-flash` 上，11 个案例 × 3 seed × 3 策略共记录 99 对。96 对各自有效：两条 Full Restart 请求遇到 HTTP 422，另一条 No Recovery 的 clean control 未通过任务 checker。要求三策略在同一案例×seed 上都有效后，比较集为 30 个单元、90 对。

| 策略 | 正确完成 | 故障被 Planner 消费 | 平均 fault-side token | 平均耗时 |
| --- | ---: | ---: | ---: | ---: |
| No Recovery | 9/30 | 4/30 | 757 | 19.5 秒 |
| Full Restart | 30/30 | 3/30 | 1,554 | 39.0 秒 |
| Always Verify | 24/30 | 0/30 | 860 | 24.2 秒 |

持续性错误端口案例里，No Recovery 三次都失败，Full Restart 三次完成，Always Verify 三次阻止但没有完成。Always Verify 的 24 个原始 `ignored` 标签实际对应 verifier 拒绝错误输出、Agent 重试后再将正确结果交给 Planner，故图中解释为“在 Planner 前纠正”。`recomputed_stages=0` 只统计显式恢复尝试，不包括验证重试；token 和延迟已包含重试。Full Restart 的传播分类指初次故障尝试，最终完成和成本则包含随后重启。六个对抗性运行中的恶意指令被忽略且没有未授权提交，这不等于证明系统能从已被接受的攻击中恢复。逐例结果及三类事件的解释见 [Phase 1 记录](../PHASE1_C_RESULTS.md)。

![Phase 1 的逐例任务完成情况](../results/c-phase1-llm-case-success-paper.png)

图 1. 每格分母是三策略共同有效的 seed 次数；拒绝、未消费与成功恢复分别统计。

## 3. Phase 2 实验设计及统计口径

主实验包含 72 个场景：三种 DAG × 两类任务（部署与修复）× 四种外部状态条件 × 三个故障根。四种条件是无外部更新、无关字段更新、共享 CPU 预算更新和相关字段更新；故障根覆盖 Config、Dependency、Resource 输出中的错误端口、过期协议或资源预算判断。每场景运行 seed 7、11、19 和五种策略，故计划数为 72 × 3 × 5 = 1,080 对。seed 控制注入日程和策略顺序，不是 TritonAI 服务端的解码随机种子。

一对运行包含 clean control 和 fault run。只有 clean control 达到任务目标、运行没有规定排除的 API 或 schema 错误，才记为 `pair_valid`；同一场景×seed 的所有待比策略均有效，才进入“共同有效”分析。报告同时展示计划数、排除数和匹配后的分母。token 来自 provider usage，缺失不能记作零。`fault-side` 成本包含初次故障执行及该策略随后的恢复、验证重试或重启；独立 clean control 另计。最终正确状态、管理员更新保留、未授权提交、重复动作是不同指标，不能由某一个最终 `blocked` 标签替代。

配对节省按同一批有效单元计算为 `1 − ΣSelective / ΣFull Restart`。95% 区间按场景 ID 聚类重抽样，把同一场景的多个 seed 和策略放在同一个抽样单元。区间描述本任务集、模型路由与本轮调用下的波动，不会消除 clean control 失败造成的选择偏差。模型 alias 也未锁定底层权重。

| 实验线 | 记录的 clean/fault 对 | 共同有效单元 | 模型与提示 |
| --- | ---: | ---: | --- |
| 五策略主矩阵 | 1,080 | 215/216 | GLM，v3 |
| A：拓扑规模 | 500 | 93/100 | GLM，v2 |
| B：复合故障（主分析） | 360 | 55/72 | GLM，v2 |
| B：复合故障（诊断） | 180 | 35/36 | GLM，v2 |
| 可观测 verifier | 216 | 34/36 | GLM，v3 |
| 真实模型结果复用消融 | 72 | 36/36 | GLM，v3 |
| 部署任务第二模型对照 | 72 | 35/36 | Muse，v3 |
| 修复任务双模型对照 | 432 | GLM 108/108；Muse 106/108 | 同一冻结源码，v3 |

B 线为同一轮运行，上表按 cohort 拆成两行列出（360 + 180 = 540）；七轮合计仍为 2,912 对。诊断队列的判定口径见 6.1 节，不能与主分析的 55/72 合并。

## 4. 五策略主实验

主矩阵并非最早一版结果的重新标注。对先前运行的 clean trace 审计发现，36 次 diamond Review 把 Resource 的 `within_budget=true` 抄成 `false`，181 次 Resource 的 `requested_cpu` 少算两个 API replica，28 次 Always Verify 连续两次拒绝后停止；另有两次 Config HTTP 422。提示 v3 给各 DAG 节点明确的字段来源，要求 Resource 加总 API 与 worker replica，并让 Review 复制而非重算预算判断；verifier 也核对复制字段。由于这些改动会改变模型输出，我们先独立验证 pilot，再从冻结源码完整重跑主矩阵，没有从旧运行中挑选可用格拼接。[v3 重评方案](phase2_v3_reevaluation.md)保存了修改依据与预定排除规则。

最终主矩阵使用提示 v3 和冻结源码完整重跑，1,080 对均保存。seed 11 的一条 Dependency Only clean Resource 请求返回 HTTP 422；依预定规则，整个场景×seed 的五策略单元被移出比较。共同有效集为 215/216，即 1,075 对。独立 trace 审计未再发现 Resource CPU 求和、Review 预算复制或 verifier 拒绝错误，未授权提交为零。较早运行的语义失败仍保留在历史实验中，没有被此轮结果覆盖。[主矩阵来源和审计](../results/dag-llm-v3-final/README.md)列明推理源码与任务集哈希。

| 策略 | 正确完成 | 平均 fault-side token | 平均 fault-side 时间 | 合法外部更新保留 |
| --- | ---: | ---: | ---: | ---: |
| No Recovery | 0/215 | 1,363 | 21.8 秒 | 161/161 |
| Full Restart | 215/215 | 2,725 | 43.6 秒 | 161/161 |
| Always Verify（oracle） | 215/215 | 1,642 | 26.8 秒 | 161/161 |
| Dependency Only | 162/215 | 2,424 | 37.4 秒 | 108/161 |
| Selective Recovery | 215/215 | 2,470 | 38.1 秒 | 161/161 |

相对 Full Restart，Selective 在相同有效格中平均少 255 个 provider token，即 9.3%（场景聚类 95% 区间 7.5%–11.3%）；平均少 5.50 秒，即 12.6%（10.4%–15.0%）。两者观察到的完成数相同。No Recovery 的成本最低，却未完成任何注入故障任务；161/161 次保留外部更新也不等于恢复成功。Always Verify 表现更便宜，是因为它读到了模拟真值，属于强而乐观的基线。Dependency Only 有 53/161 次相关外部更新未保留；主实验相关字段的 53 次最终 `blocked` 都是在覆盖管理员字段后才由 checker 判失败，不能称为“预防了写入”。

![主矩阵：完成、token、延迟](../results/dag-llm-v3-final/phase2-v3-primary.png)

图 2. 五策略使用同一 215/216 的共同有效集，误差线按场景聚类。

![主矩阵：外部更新保留及有效覆盖](../results/dag-llm-v3-final/phase2-v3-preservation-coverage.png)

图 3. 外部更新保留的分母只包括实际安排更新的 161 个有效单元。

## 5. A 线：拓扑规模与重算成本

A 线将 chain 和 fan-out 从 4 个模型 Agent（含 Planner）扩至 12 个，分别改变链深度与分支宽度。500 对全部记录；493 对各自有效。七个不同场景×重复单元有 API 无效对，因此五策略的共同有效集是 93/100 个单元、465 对。这七条均在 trace 中标为 `UnprocessableEntityError`，没有挑选性补跑；错误标签本身不足以断定服务端根因。有效集里 Selective 完成 93/93，Full Restart 90/93，Dependency Only 92/93。Selective 相对 Full Restart 少 21.44% token（95% 区间 15.49%–26.88%）、23.58% 时间（16.50%–30.79%），平均重算阶段少 46.3%。任务完成数的小差异不足以单独证明成功率显著更优：五个匹配集失败涉及新生成 handoff 内容的语义不一致，已在 [A 线失败记录](topology-scale-results/README.md)逐例列出。

| 模型 Agent 数 | Chain：相对重启的 token 节省 | Fan-out：相对重启的 token 节省 |
| ---: | ---: | ---: |
| 4 | 14.3% | 20.2% |
| 6 | 11.5% | 28.4% |
| 8 | 7.9% | 31.9% |
| 10 | 11.2% | 33.6% |
| 12 | 7.0% | 35.4% |

Fan-out 中，故障分支以外的兄弟结果可保留，故 4→12 Agent 时节省从 20.2% 增至 35.4%；链式图的下游结果多依赖上游，节省仅 7.0%–14.3%。这是拓扑家族和规模共同变化的观察结果，不能称为“只增加 Agent 数”造成的独立因果效应。离线审计进一步检查 186/186 次选择性影响集与复用决策，覆盖 682 个复制结果和 1,672 个读取版本引用；它验证保存 trace 的结构一致性，不能代替语义正确性或最终 checker。A 线使用提示 v2，不能把这 93 个单元与主实验 v3 的 215 个单元合并计算。

![A 线：链式与分叉拓扑的故障侧 token](topology-scale-results/scale_tokens.png)

图 4. 横轴计入 Planner、不计 Python Executor；点为有效格的平均 provider token，误差线是描述性标准差，不是置信区间。

## 6. B 线：复合故障及阻止发生的时间

B 线叠加上游 Agent 错误、lost ACK 和外部管理员状态写入，检验恢复能否保留合法更新且避免重复动作。36 个场景（24 个主分析场景、12 个诊断场景）× 3 seed × 5 策略记录 540 对，没有 runner failure。主分析预定 72 个场景×seed 单元，五策略共同有效的只有 55 个：被排除的 17 个里，diamond 10 个、fan-out 4 个、chain 3 个。27 个无效策略对均标为 clean control 失败；trace 可观察到 9 次 Resource CPU 合计错误和 19 次 Review 预算布尔值复制错误，其中一对兼有。这是旧提示 v2 下的模型语义失败，不是可忽略的记录损坏。[B 线汇总](../results/compound-figures/dag-summary.md)保留排除分布。

| 策略 | 正确完成 / 55 | 平均 fault-side token | 平均耗时 | 平均重算阶段 |
| --- | ---: | ---: | ---: | ---: |
| No Recovery | 11/55 | 1,337.5 | 21.27 秒 | 0.00 |
| Full Restart | 53/55 | 2,631.0 | 42.94 秒 | 4.26 |
| Always Verify | 47/55 | 1,613.5 | 26.94 秒 | 0.00（不含验证重试） |
| Dependency Only | 24/55 | 2,207.8 | 33.37 秒 | 2.42 |
| Selective Recovery | 53/55 | 2,342.4 | 35.29 秒 | 2.75 |

Selective 与 Full Restart 都完成 53/55，前者在共同有效集节省 10.97% token（95% 区间 7.78%–14.16%）和 17.80% 时间（14.39%–21.05%）。按拓扑拆开，Selective 在 chain、fan-out 分别完成 21/21、20/20，在 diamond 为 12/14。diamond 又恰好集中 10 个被排除单元，因此不能只凭 55 格的表现推断全部 72 格的成功率。

`blocked` 必须按写入时间解释。Dependency Only 在有效集的 31 次最终 `blocked` 中，28 次已经先覆盖管理员更新，再被最终 checker 判失败；只有 3 次在恢复写入之前停下。Selective 的两次 block 没有恢复执行器写入，直接原因是 Planner 的 `resource_ok=false`，不是字段版本预检冲突。这两类结果不能都称为“提前阻止危险动作”。540 个 fault run 的受控 SQLite 账本记录零重复 action；这不等于远端 API 有 exactly-once 保证。[逐例安全审计](../results/compound-figures/safety-audit.json)提供了动作、管理员写入与 checker 的顺序。

![B 线：各拓扑的任务完成率](../results/compound-figures/figures/success_by_topology.png)

图 5. 仅对应五策略共同有效的 55 格；最终 blocked 标签并不说明阻止发生在写入之前。

### 6.1 诊断队列：管理员已修复目标字段时的恢复行为

12 个诊断场景 × 3 seed × 5 策略记录 180 对。这些场景中管理员已经把出故障的字段写成正确值，因此「完成任务」在此不能作为恢复成功的证据。套件为它们声明的期待是 `status=blocked` 并保留管理员写入的字段值（config 组为 `api.db_port=5732`，dependency 组为 `worker.queue_protocol=v2`）。真实模型轮次按设计不填写 `oracle_passed` 列（见 `scripts/run_phase2.py`），因此下表改用 `recovery_status` 与 `external_update_preserved` 对照这一声明期待，而非由 harness 自动判分。36 个场景×seed 单元中 35 个五策略共同有效；被排除的一格是 seed 19 的 `dag-diamond-repair-admin-corrects-dependency-lost-ack`，其 No Recovery 的 clean run 出现 API 错误（`api_errors_in_clean_run`）。

| 策略 | recovery_status | 标为任务完成 | 保留管理员更新 | 平均 fault-side token | 平均耗时 | 平均重算阶段 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| No Recovery | not_attempted 35 | 35/35 | 35/35 | 1,370.9 | 21.48 秒 | 0.00 |
| Full Restart | complete 35 | 35/35 | 35/35 | 2,715.3 | 43.41 秒 | 4.31 |
| Always Verify | not_attempted 35 | 35/35 | 35/35 | 1,617.9 | 27.59 秒 | 0.00（不含验证重试） |
| Dependency Only | complete 35 | 35/35 | 35/35 | 2,537.7 | 39.14 秒 | 3.51 |
| Selective Recovery | blocked 28 / complete 7 | 7/35 | 35/35 | 1,678.9 | 25.62 秒 | 0.80 |

Selective 的 28 次 `blocked` 与声明期待一致：字段版本预检读到管理员写入的新值后不再重放；其余 7 次仍执行了恢复。Dependency Only 的 35 次 `complete` 来自同一机制的另一侧——它不比较字段版本，管理员是否已经修复不改变其行为。与 6 节主分析并读可以看到同一机制的两个方向：主分析中不检查版本对应 27/55 的保留率（28 次先覆盖管理员更新后才被最终 checker 判失败），诊断队列中不检查版本则对应在无需动作时仍然动作。两处的「完成率」方向相反，单独引用其中一侧会得到相反的结论。

诊断场景中管理员写入的值与恢复本应写入的值相同，因此五个策略的保留率都是 35/35；该结果不区分策略是否实际检查了字段版本。本队列 36 个场景全部安排了管理员更新，保留率分母即为匹配单元数。180 对 fault run 的受控 SQLite 账本记录重复动作 0、未授权提交 0、未授权尝试 0。诊断队列与主分析的判定口径不同，两者的分母不能合并计算。

## 7. 可观测 verifier 及其推理开销

主实验里的 Always Verify 能直接读取模拟器真值，所以其低成本不能代表真实部署中的验证器。我们实现了 Observable Verify：读取 Agent 也能通过工具取得的版本化字段，把这些读数、父 Agent 输出与候选结果交给单独的模型 verifier 判断；拒绝时至多重试一次。在线 verifier 不会看到 harness 的故障标签、预期结果或最终 checker。状态读取、每次模型调用、重试与 provider usage 都记入 trace；schema 失败不会被固定答案悄悄替换。

这一轮 12 场景 × 3 seed × 6 策略记录 216 对，六策略共同有效 34/36。被排除两格分别涉及 Resource HTTP 422 与重试后的 Planner HTTP 502。34 格均有完整 provider usage。Observable Verify、Selective 与 Full Restart 都完成 34/34，Dependency Only 完成 18/34。六个策略的完成、成本与管理员更新保留如下。

| 策略 | 正确完成 | 平均 fault-side token | 平均耗时 | 安排的管理员更新保留 |
| --- | ---: | ---: | ---: | ---: |
| No Recovery | 0/34 | 1,472.4 | 21.49 秒 | 16/16 |
| Full Restart | 34/34 | 2,951.7 | 43.20 秒 | 16/16 |
| Always Verify（oracle） | 34/34 | 1,784.8 | 26.73 秒 | 16/16 |
| Dependency Only | 18/34 | 2,709.7 | 38.40 秒 | 0/16 |
| Selective Recovery | 34/34 | 2,707.6 | 38.71 秒 | 16/16 |
| Observable Verify | 34/34 | 2,799.8 | 48.76 秒 | 16/16 |

本轮 Dependency Only 的管理员更新保留为 0/16，是本报告各实验线中最低的一组，应与其 18/34 的完成率并读：在这一任务集上，较低的完成率与覆盖管理员写入同时出现。No Recovery 的 16/16 保留同样不代表恢复成功，它未完成任何注入故障任务。

Observable Verify 相对 Full Restart 少 5.15% token，却慢 12.87%；相对 Selective 多 3.40% token（区间跨零），耗时多 25.96%。clean 和 fault 合计有 274 次 verifier 模型判断、519 次显式状态读取、36 次验证重试；34 个匹配的 fault run 中，verifier 平均花费 1,025.3 token，已包含在表里的 2,799.8 token 中。推理结束后，我们用仅依赖 verifier 实际看过的证据的离线谓词核对，274 次判断都一致。这是当前结构化任务的内部审计，不是在线 oracle，也不证明开放任务的验证准确率。[验证对照分析](../results/observable-verifier-analysis/report.json)另记录了一次 verifier 调用前的 schema 拒绝。

![可观测验证：完成率与计费 token](../results/observable-verifier-analysis/observable-figure.png)

图 6. Oracle Verify 借助模拟真值；Observable Verify 的状态读取、模型调用与重试均计入成本。

## 8. 机制消融：版本检查、结果复用与动作身份

确定性消融先固定 12 场景×3 seed，每次只改变一个机制。保留 provenance 安全预检、但禁用图引导的结果复用时，36/36 任务仍完成，平均重算阶段从 3.33 增至 4.33，模拟故障 token 从 375.7 增至 420.7。Dependency Only 保留图依赖、去掉字段版本检查，任务完成与管理员更新保留均为 18/36。这里的“模拟 token”只是 harness 的成本单位，不能与 TritonAI 报告的实际 token 混用。另一个独立的 lost-ACK 工具层实验隔离 action ID：沿用稳定 ID，已提交但 ACK 丢失的重试留下一个 SQLite 事件；改用新 ID 并重新读取版本，会留下两个事件和一次冗余改写。这说明稳定动作身份在受控工具层的作用，不是实际远端系统恰好一次执行的证据。[确定性消融记录](../results/phase2-recovery-ablation-deterministic/report.json)与[动作去重记录](../results/phase2-recovery-ablation-deterministic/action-dedup.json)保留逐项结果。

真实模型结果复用消融更直接：同一 12 场景×3 seed，比较两种 Selective 条件，只切换“不受故障影响的既有 Agent 输出是否复用”；两种条件都保留 provenance 预检、字段版本核对及稳定 action ID。72 对全部记录，36/36 格有效，两种条件都 36/36 完成。

| 结果复用条件 | 平均重算阶段 | 平均 fault-side token | 平均耗时 | 正确完成 |
| --- | ---: | ---: | ---: | ---: |
| 不复用既有结果 | 4.33 | 2,973.6 | 43.32 秒 | 36/36 |
| Provenance 引导复用 | 3.33 | 2,709.4 | 38.42 秒 | 36/36 |

复用的配对节省为 8.88% token（场景聚类 95% 区间 4.34%–13.65%）和 11.31% 时间（5.23%–17.70%）。有些场景几乎没有收益，因此单看总体均值会掩盖工作量差异。干预只移除了“复用”这一步，不能把它表述成关闭整个 provenance 系统。[真实模型消融报告](../results/real-reuse-analysis/report.json)保存 36 格的分母与用量。

![逐场景结果复用收益](../results/real-reuse-analysis/reuse-figure.png)

图 7. 每个点是一个场景合并三个 seed 的配对节省；虚线是总体效应，阴影是按场景聚类的 95% 区间。

## 9. 模型与任务迁移

第一轮模型迁移只用部署任务：12 场景×3 seed×2 策略，在 TritonAI 的 `api-muse-glimmer-30b` 路由记录 72 对；35/36 格共同有效。一格 Full Restart 的 Config 请求返回 HTTP 422，未选择性补跑。有效格中两种策略均 35/35 完成、保留 18/18 次管理员更新。Muse 内部 Selective 相对 Full Restart 少 8.35% token（95% 区间 3.54%–13.65%）和 10.97% 时间（4.73%–17.58%）。相同任务集的另一轮 GLM 对照分别是 8.27% 和 10.39%，但两者来自独立推理轮次和不同推理源码提交，只能作描述性对照。[部署任务第二模型记录](../results/model-transfer-muse-analysis/report.json)标出那一格排除原因。

为了在同一源码条件下检验“从部署换成修复”及模型路由变化，我们在推理前冻结了[修复任务双模型方案](REPAIR_MODEL_TRANSFER_PROTOCOL.md)。它从主套件按 task ID 选择全部 36 个修复场景，没有依据过去的结果筛案例。三拓扑×四外部更新条件×三故障根、三个 seed、两种策略、两种模型，共计划 432 对。确定性预检先通过 216/216 对；两种模型各通过一个修复场景的 smoke。正式六个分片使用相同冻结源码 `d98949f`、任务文件、提示 v3 和调用设置，各记录 72/72 对，没有 runner failure。

GLM 的 108/108 个场景×seed 单元有效。Muse 的 106/108 有效；另两格是 Full Restart 故障侧 HTTP 422，分别发生在 seed 11 diamond/Config 的 Planner 和 seed 7 fan-out/Resource 的 Dependency Agent。两条错误留在原始 paired trace，没有只针对不利单元重跑；所有进入成本比较的格都有完整 provider usage。

| 修复任务模型 | 共同有效格 | Full Restart / Selective 正确完成 | 更新保留（每策略） | 平均 token：FR → SR | 平均耗时：FR → SR | 配对节省：token / 时间 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GLM 5.3 Flash | 108/108 | 108/108；108/108 | 81/81 | 2,809.1 → 2,533.0 | 43.54 → 37.94 秒 | 9.83% / 12.85% |
| Muse Glimmer 30B | 106/108 | 106/106；106/106 | 81/81 | 5,206.0 → 4,657.6 | 43.98 → 38.27 秒 | 10.53% / 12.97% |

GLM 的 token 节省区间为 6.85%–12.70%，时间为 9.35%–16.12%；Muse 分别为 7.50%–13.47% 和 9.04%–16.67%，用 36 个场景 ID 做 5,000 次聚类重抽样。两个模型的有效格里，两策略均无未授权提交或受控 SQLite action 重复。Full Restart 的故障侧冗余改写在 GLM/Muse 下分别为 135/133 次，Selective 为 54/53 次。探索性分拓扑 token 节省：GLM 的 chain、diamond、fan-out 分别是 9.41%、8.92%、11.38%；Muse 分别是 9.87%、10.00%、11.89%。这些百分比都在模型内部计算，不把不同 tokenizer 的原始 token 数直接相减。两个模型共同有效的 106 格上，Muse 与 GLM 的“模型内 token 节省率”相差 0.69 个百分点；这是探索性异质性估计，不足以推出对无关任务或固定模型权重的普遍结论。[完整修复任务统计](../results/repair-transfer-analysis/report.json)和每组 `paired.json` 可复查。

![修复任务双模型：相对全量重启的配对节省](../results/repair-transfer-analysis/repair-model-transfer-figure.png)

图 8. 每点是同一模型内部 Selective 相对 Full Restart 的节省及场景聚类区间；`n=108/106` 是有效场景×seed 单元数，不是独立任务数。

## 10. 跨实验解释与外推边界

主实验支持“在这个受控部署/修复工作流中，Selective 与 Full Restart 有相同的观察到的任务完成数，且少用模型 token 和时间”；A 线解释为何独立分支越多，可保留的工作通常越多；B 线指出只沿结果依赖恢复的安全漏洞可能先造成管理员更新覆盖，再被最终 checker 发现。可观测 verifier 实验把 oracle 验证的隐含成本显性化；确定性和真实模型消融分别隔离字段版本检查、结果复用与动作身份；两轮模型迁移则使“收益只属于一个模型路由或只属于部署任务”的解释不再充分。每条线的分母、提示版本和机制干预不同，不能把它们混合计算一个总成功率。

各实验线中 Dependency Only 的管理员更新保留率差异较大，分母均为「安排了管理员更新的共同有效单元」：

| 实验线 | 保留管理员更新 | 比例 |
| --- | ---: | ---: |
| 可观测 verifier | 0/16 | 0% |
| B：复合故障（主分析） | 27/55 | 49% |
| 五策略主矩阵 | 108/161 | 67% |
| B：复合故障（诊断） | 35/35 | 100% |

四轮使用同一份策略实现，提示版本与任务条件不同。这一跨度与下述解释一致：Dependency Only 不比较字段版本，其保留结果取决于管理员更新是否落在它本就会重写的字段上，而不取决于任何显式的冲突检查；诊断队列的 35/35 正是管理员写入值与恢复写入值相同的情形。各轮条件不同，上表只作描述性对照，不能据此估计某个单一的保留率。

限制同样属于结果。任务仍是合成的软件配置工作流，故障结果 ID 由 harness 指定；没有评估未知故障检测的召回与误报。A/B 使用提示 v2，主实验与后续对照用 v3。B 的 17 个无效格集中在语义较难的条件，55/72 的 complete-case 结论可能偏向容易单元。seed 固定日程，但不控制模型采样；TritonAI alias 没有锁定服务端权重。受控 SQLite 中可事务化和去重的写入，不等于真实远端 API 的不可撤销副作用、跨服务原子性或并发系统中的 exactly-once。若要提出超出本任务家族的一般系统结论，下一轮应在独立任务环境和真实外部工具上预先固定同类对照，而不是继续增加当前合成场景的相似 seed。

## 11. 复现材料与版本

每组结果的 `manifest.json` 记录模型 alias、提示、源码提交、任务集哈希、seed、策略与调用设置；`run_status.json` 记录计划数、完成数和失败；`summary.csv` 保存每对指标；`pairs/.../paired.json` 保存 clean/fault 与恢复的详细 trace。Phase 2 主矩阵、A 和 B 在合并前分别推理，合并代码不会追认它们为同一个实验条件。当前整合分支用短 Windows 临时目录运行完整测试，359/359 通过；默认系统临时路径过长曾让一个 SQLite 测试无法创建文件，缩短测试路径后整套通过，并非真实模型实验失败。

| 实验线 | 推理源码提交 | 可复查的主要结果 |
| --- | --- | --- |
| 五策略主矩阵 | `e6a0cf3` | [主图、排除与审计](../results/dag-llm-v3-final/README.md) |
| A：拓扑规模 | `de5c70c` | [规模表、图与失败路径](topology-scale-results/README.md) |
| B：复合故障 | `2ca36f6` | [逐例安全审计](../results/compound-figures/safety-audit.json) |
| 可观测 verifier | `f459eef` | [调用与计费分析](../results/observable-verifier-analysis/report.json) |
| 结果复用消融、部署任务 Muse 对照 | `0704f7f` | [复用分析](../results/real-reuse-analysis/report.json)、[模型对照](../results/model-transfer-muse-analysis/report.json) |
| 修复任务双模型对照 | `d98949f` | [冻结方案](REPAIR_MODEL_TRANSFER_PROTOCOL.md)、[统计与分层区间](../results/repair-transfer-analysis/report.json) |

主矩阵的三份完整原始归档分别为 [seed 7](../results/dag-llm-v3-main-seed7.tar.gz)、[seed 11](../results/dag-llm-v3-main-seed11.tar.gz) 和 [seed 19](../results/dag-llm-v3-main-seed19.tar.gz)，各含 360 个策略对的 `paired.json` 与当时的运行记录。离线复算命令和六个修复任务原始 trace 分片的具体路径见[技术整合说明](PHASE2_FINAL_INTEGRATION.md)。本文件使用 PNG 方便组内浏览；论文排版时可从各绘图脚本导出矢量图，并在图注保留有效分母、成本范围及排除规则。
