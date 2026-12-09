# StateGuard Phase 2：实验结果与交付核对

截至 2026 年 12 月，主实验、拓扑规模实验、复合故障实验、可观测 verifier 对照、真实模型结果复用消融，以及两轮模型迁移对照都已完成。七轮共记录 2,912 个 clean/fault 策略配对运行。它们有重叠的任务、seed 和模型，**2,912 不是独立样本数**；每轮结果都按该轮共同有效的场景与 seed 统计。

| 实验 | 记录的配对 | 共同有效格 | 主要结果 |
| --- | ---: | ---: | --- |
| 五策略主实验，GLM 路由 | 1,080 | 215/216 | Selective Recovery 215/215；较 Full Restart 少 9.3% fault-side token、12.6% 时间 |
| A：拓扑规模，GLM 路由 | 500 | 93/100 | Selective 93/93；少 21.4% token。Fan-out 从 4 扩到 12 个 Agent 时，节省约从 20% 增至 35% |
| B：复合故障，GLM 路由 | 540 | 55/72 | Selective 53/55；Dependency Only 24/55。两者对管理员更新的处理差异明显 |
| 可观测 verifier，GLM 路由 | 216 | 34/36 | 真实模型 verifier 34/34，但其额外调用显著增加延迟 |
| 结果复用消融，GLM 路由 | 72 | 36/36 | 开启 provenance 引导复用后少 8.88% token、11.31% 时间 |
| 第二模型，Muse 路由 | 72 | 35/36 | Selective 35/35；较 Full Restart 少 8.35% token、10.97% 时间 |
| 修复任务双模型迁移 | 432 | GLM 108/108；Muse 106/108 | 同一版代码与任务：Selective 分别少 9.83% / 10.53% token、12.85% / 12.97% 时间 |

## 各轮实验回答了什么

**主实验**比较 No Recovery、Full Restart、Always Verify、Dependency Only 和 Selective Recovery。在三种 DAG 结构、三个 seed 的完整矩阵里，Selective 在 215 个共同有效格全部完成任务，成本低于全部重启。它是系统的整体结果；不同实验轮次的原始 token 数不能直接合并。

**A 的拓扑规模实验**检验结构变大后是否仍能节省重算。结果显示 fan-out 越大，可跳过的无关工作越多；链式结构的收益较小。A 使用较早的 v2 提示版本，因此适合作为独立的规模趋势证据，不能把 93 个有效格加到 v3 主实验的 215 个格上重新算总成功率。[A 的图与数据](topology-scale-results/README.md)记录了分拓扑结果和 API 错误排除。

**B 的复合故障实验**把上游错误与 lost ACK、外部管理员写入等情况叠加。55 个共同有效格中，Selective 完成 53 个，Dependency Only 完成 24 个。后者 31 次最终标成“blocked”，其中 28 次已经先覆盖管理员写入，之后才被最终 checker 拦住。因此不能把它们写成“阻止了危险写入”。B 的 72 个预定格有 17 个未进入共同有效集，主要由旧 v2 提示下的 Resource CPU 合计和 Review 预算判断错误造成；报告应同时给出 55/72 的分母。[逐例安全审计](../results/compound-figures/safety-audit.json)保留了写入与拦截的先后顺序。

**可观测 verifier 对照**处理了 Always Verify 使用模拟器真实状态这一不公平优势。新 verifier 只能读 Agent 也能通过工具获得的版本化字段和候选输出，每次模型验证和重试都计入成本。在 34 个六策略共同有效格上，Observable Verify、Selective 和 Full Restart 均为 34/34；平均 fault-side token 分别为 2,799.8、2,707.6、2,951.7，平均时间分别为 48.76、38.71、43.20 秒。Observable 比 Full Restart 少 5.15% token，却慢 12.87%；相对 Selective 的 token 差异区间跨过零，时间则慢 25.96%。原来使用模拟真值的 Always Verify 只需 1,784.8 token、26.73 秒，不能当作真实可部署 verifier 的成本。[六策略图](../results/observable-verifier-analysis/observable-figure.png)和[完整分析](../results/observable-verifier-analysis/report.json)列出了两次被排除的 provider 错误及验证调用。

**真实模型结果复用消融**只关闭“复用不受故障影响的既有 Agent 输出”；provenance 安全预检、状态版本检查、动作 ID 均保留。这比把整个 provenance 机制关掉更容易解释。72 对全部完成，36 个格全部有效。复用让平均重算阶段从 4.33 降到 3.33，fault-side token 从 2,973.6 降到 2,709.4，时间从 43.32 降到 38.42 秒。配对节省为 8.88% token（场景聚类 bootstrap 95% 区间 4.34%–13.65%）和 11.31% 时间（5.23%–17.70%）。[场景级图](../results/real-reuse-analysis/reuse-figure.png)显示收益随场景变化；[分析表](../results/real-reuse-analysis/report.json)有全部分母。

**第二模型对照**使用 TritonAI 的 `api-muse-glimmer-30b` 路由，在同一套 12 个场景、三个 seed 上比较 Full Restart 与 Selective。72 对全部记录，35/36 个格共同有效，排除的一格是 seed 7 的 Full Restart Config 调用返回 HTTP 422。35 个有效格中两策略均完成，Selective 少 8.35% token（95% 区间 3.54%–13.65%）和 10.97% 时间（4.73%–17.58%）。相同场景的独立 GLM 轮次给出 8.27% token、10.39% 时间节省。两个模型路由上的**相对收益**接近；不能跨模型汇总原始 token 数，也不能由此推断对其他任务同样有效。[模型对照图](../results/model-transfer-muse-analysis/model-transfer-figure.png)和[分析表](../results/model-transfer-muse-analysis/report.json)保留了各自的样本与区间。

**修复任务双模型迁移**进一步检查上面的模型结果是否只在部署任务成立。实验开始前先固定方案，从主任务集中取全部 36 个修复场景，不按旧结果挑选；三种 DAG、三个 seed、两种模型、两种策略共计划并完成 432 对。两台 AWS CPU 实例并行运行，真实推理由 TritonAI 提供。六份运行记录每份 72/72、无 runner failure，且源码提交、任务文件哈希和提示版本一致。GLM 的 108/108 格有效，Muse 的 106/108 格有效；后者两格的 Full Restart 故障侧返回 HTTP 422，保留原记录并按预定规则排除，没有只补跑这两格。

在有效格中，两种策略的最终状态均正确；有管理员更新的格中，两策略在两个模型下都保留 81/81 次更新，未见未授权提交或受控 SQLite ledger 内的重复动作。与 Full Restart 相比，Selective 在 GLM 下节省 9.83% fault-side token（场景聚类 95% 区间 6.85%–12.70%）、12.85% 时间（9.35%–16.12%）；在 Muse 下节省 10.53% token（7.50%–13.47%）、12.97% 时间（9.04%–16.67%）。链式、菱形、fan-out 三种结构分别分析时，两种模型也都有正向节省，不过这属于探索性分组结果。这里比较的是**每个模型内部**的策略差异，不能拿 GLM 和 Muse 的原始 token 数直接相减。完整的[预先固定方案](REPAIR_MODEL_TRANSFER_PROTOCOL.md)、[分析表](../results/repair-transfer-analysis/report.json)、[论文图](../results/repair-transfer-analysis/repair-model-transfer-figure.png)与[原始 paired trace](../results/repair-transfer-glm-seed7)可供核查。

## 设计检验与边界

离线的定向消融补充了上面的真实模型实验：保留安全预检但关闭结果复用，36/36 完成、模拟成本升高；省去字段版本检查的 Dependency Only 为 18/36。lost-ACK 的动作 ID 测试在受控 SQLite ledger 内避免了重复提交。这些是机制检查，不能写成已经证明外部服务的 exactly-once 语义。

所有百分比都是**同一轮、共同有效格上的配对差异**。bootstrap 按场景聚类，保留同场景的三个 seed；它不能消除无效格排除带来的选择偏差。seed 固定故障日程和策略顺序，不固定 API 服务端的采样；模型名是 TritonAI alias，也没有锁定底层权重。任务集仍是合成的结构化部署/修复工作流，真实外部系统的并发写入和不可撤销副作用还需要单独验证。

复现命令、源码提交、原始 `paired.json`、排除规则和各轮 manifest 见[技术整合说明](PHASE2_FINAL_INTEGRATION.md)。论文中宜把主实验、A、B 和后三个补充实验分别报告，再在讨论中对照它们回答的问题；避免把不同源码版本或模型路由混成一个总成功率。
