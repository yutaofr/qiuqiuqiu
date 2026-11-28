# 核心模型假设

1. 任何 `Adjusted Close` 必须是 **point-in-time adjusted**。禁止使用后向复权序列回灌历史。
2. 周 $t$ 的决策时间点只能使用该周最后一个已知观测之前的数据。禁止回写。
3. 所有协方差、平方根矩阵、求逆必须记录数值健康日志；失败则触发 `h_t^{state}=0`。
4. **工程越权声明：** 马氏距离计算使用谱分解托底后的 `cov_reg`（而非数学规范 §6.3 的 $\Sigma^{raw} + \epsilon I$）。谱分解托底仅提升次特征值、不膨胀主方向，在几何与数值稳定性上优于简单岭回归。数学规范 §6.3 的 $\epsilon_t I$ 视为"或等效的选择性谱分解托底"。
5. **协方差 NaN 延迟衰减语义：** 当 `RobustEWCov2D.update` 收到含 NaN 的二维输入时，`mean`、`cov_raw`、`cov_reg`、特征值和特征向量均保持不变，`warmup_count` 不增加，但 `pending_missing_steps` 增加 1。下一次有效输入到达时，递推使用 `effective_rho = rho ** (pending_missing_steps + 1)`，并用 `1 - effective_rho` 作为新观测的权重补集。更新成功后 `pending_missing_steps` 重置为 0。该行为等价于把缺失周的指数衰减延迟累计到下一次有效观测，避免用 NaN 或静默填充值污染状态。
6. **宏观价格契约边界：** `MacroMarketPriceContract` 仅允许用于 `state_stress_only` 诊断回放。它可以接收 `vendor_backward_adjusted`、`vendor_raw_close` 或 `official_market_close` 价格基准，不声明 PIT 微观层合规性。该契约禁止用于微观层、生产 `h_t` 和生产 `rho_t`；这些路径仍必须依赖 PIT 微观契约。
7. **FRED API ICE BofA 系列截断与 HYOAS CSV 覆盖策略：** FRED 免费 API 对 ICE BofA 系列（包括 `BAMLH0A0HYM2`）自约 2023 年 4 月起施加许可限制，仅提供约 3 年历史数据（~705 日行 → ~141 周行）。其余 7 个必需系列（美联储、芝加哥联储、CBOE 来源）不受影响，历史完整至 2000 年。这导致状态层双记忆因子无法完成 260 周预热，`build_replay_bundle()` 的 265 有限 theta 行门控失败，实时回放被锁定在 `"degraded"` 模式。

8. **Weekly Digest 编排约定：** `scripts/run_weekly_orchestration.sh` 的默认周目录在非 dry-run 时写入 `outputs/weekly/<week_end>`；`--dry-run` 未指定 `--output-dir` 时写入 `.temp/weekly/<week_end>`。`.env` 只能通过 allowlist loader 读取 `DISCORD_WEBHOOK_URL`，不得使用 `source .env`。

9. **Weekly Digest 工作根与权限约定：** `scripts/run_weekly_orchestration.sh` 的默认 `WORK_ROOT` 是 `SCRIPT_ROOT`，不依赖调用者 cwd；测试和高级操作可用 `--work-root PATH` 覆盖。若 `WORK_ROOT/.env` 存在，其文件权限必须严格为 `0600`，否则编排在读取前拒绝执行。

   **解决方案：** 在 `RealReplayConfig` 中设置 `hyoas_csv` 字段，指向包含长历史 `BAMLH0A0HYM2` 数据的 CSV 文件。CSV 格式要求：一个日期列（支持 `date`、`day`、`week_end`、`index` 等名称，或默认取第一列），一个数值列（支持 `BAMLH0A0HYM2`、`hyoas`、`hy_oas`、`hy_spread`、`value` 等名称，或默认取第二列）。列名大小写不敏感。建议时间跨度 ≥ 10 年（每日频率），以保证周重采样后有 ≥ 265 个有限 theta 行（建议原始日行 ≥ `MIN_WARMUP_ROWS = 525` 行）。

   **为什么不换用其他 HY 利差系列：** 替换为不同的利差序列（如 `BAMLH0A0HYM2EY` 或其他 OAS 变体）会改变 `compute_liquidity_factor()` 在整个历史上的数值结果，违反模型数学冻结约束（FF-2 边界）。`hyoas_csv` 必须包含原始 `BAMLH0A0HYM2` 数据（或经过文档记录的历史拼接版本）。

   **自动回归拼接（auto-splice）：** 当 FRED 返回的 `BAMLH0A0HYM2` 行数少于 `MIN_WARMUP_ROWS = 525` 且未提供 `hyoas_csv` 覆盖时，引擎自动调用 `_build_hyoas_splice()`：拉取 `BAA10Y`（美联储 Baa 公司债-国债利差，自 1962 年起免费提供），对已获取的 VIXCLS 和 NFCI 进行周频对齐，在 BAMLH0A0HYM2 实际数据的重叠窗口上校准 OLS 回归（BAA10Y, log(VIX), NFCI），将预测值填补至实际数据起点之前，与实际数据拼接后存入 `cache/real_replay/raw/hyoas_baa10y_splice.csv`。拼接方法记录在 manifest 的 `hyoas_splice_method` 字段（如 `"OLS(BAA10Y,lvix,nfci) R²=0.919 on 140w overlap"`）。`hyoas_source` 字段值为 `"baa10y_splice"`。

   **降级行为：** 显式 CSV 加载失败（文件不存在、列识别失败、日期范围内无数据）时，引擎记录 `source_errors["BAMLH0A0HYM2_csv_override"]` 并回退到 FRED API 路径（或 auto-splice）。auto-splice 失败时记录 `source_errors["BAMLH0A0HYM2_splice"]` 并保持 `hyoas_source = "fred_api"`。不进行静默替换。`series_coverage` 字段记录所有 8 个系列的原始日行数、最早日期和最晚日期，用于诊断未来的截断问题。

10. **微观层日历与非股票持仓过滤：** `_compute_weekly_h_t_from_stores()` 使用标准美股交易所休市日历（`qqq_cycle.core.calendar.us_equity_trading_days`），避免感恩节等常规休市日被误判为数据缺失并清空 `previous_day_weights`。真实交易日缺失快照仍维持 fail-closed，不做隐式前推。`CsvConstituentStore` 与 `scripts/refresh_micro_prices.py` 过滤非股票资产（如股指期货 `index future`、保证金 `currency collateral` 及现金占位符 `CUSIP:CASHUSD00`），防止非股票行缺少价格序列时拖垮整个微观层。

11. **Phase 15 宏观降级参考仓位（`macro_degraded_advisory`）：** 当微观层暂缺（`mode == "degraded"`、`h_t == null`、`backfill_mode` 非 `block`/`degraded_backfill`）且宏观信号元组 `(k_hat_t, p_t, s_t)` 完整有效时，Phase 15 在保持 `signal_eligible = false`、`execution_allowed = false`、`orders_count = 0` 及 `target_weights` 锁定前期仓位不变的前提下，额外按模型规范 §10.1–§10.3 输出非执行宏观参考仓位：以 `h_t_lead = 0.5`（`n_t = 0`）作为宏观风险下界 `advisory_macro_risk_floor = m_t`，以 `h_t_lead = 0.75`（未观测微观脆弱性区间 `[0.5, 1.0]` 中点，`n_t = 0.5`）作为保守风险读数 `advisory_macro_risk_cautious` 映射至策略桶，仅供人工决策参考，严禁作为自动执行信号。

12. **Phase 14 提前发布 SLA 评估语义：** 当本周五快照在周六 `12:00 America/New_York` SLA 截止前已提前发布（`required_week_end < latest_week_end <= required_week_end + 7d`）时，`qqq_cycle.ops.alerts` 与 `qqq_cycle.ops.status` 以最新已发布周作为当前运维健康评估对象；若更早的 `required_week_end` 缺失，则记录非阻断的 `historical_snapshot_gap`（`warn`），不因历史缺档把最新已发布周误报为 `BLOCK`。若最新已发布周仍落后于 `required_week_end` 或超出 7 天合理提前窗口，维持原有 `missing_required_snapshot`（`block`）拦截。

13. **`stores/strict/prices/` 价格刷新与 `yfinance` 后向复权边界：** `scripts/refresh_micro_prices.py` 将拉取的价格行截断至 `trade_date <= week_end` 并采用按 `trade_date` 非破坏式合并（upsert）写入，防止回跑较早日期时截断已归档的较新行情。需注意：`yfinance` 的 `Adj Close` 在发生拆股或分红后会对历史列进行供应商后向复权（vendor backward adjustment）；每日盘后归档（`com.qiuqiuqiu.daily_micro`，周一至周四）保证的是实时持仓 `U_tau`、权重 `w_tau` 与未复权收盘价 `raw_close` 的 PIT 连续积累。如未来引入独立企业行为台账，应以不可变 `raw_close` 与 PIT 复权因子替代 `yfinance` `Adj Close`。
