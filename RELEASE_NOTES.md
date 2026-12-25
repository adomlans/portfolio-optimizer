# 版本记录（Release Notes）

本仓采用「口径变更也留版本」的原则：任何改变数值口径的修改都升版本号，旧口径数字不删除，只在
`REVISION_LOG.md` 里标为历史口径。

---

## v1.1.0 — 2026-12-25

**唯一实质变更：等权基准的口径对称化**（不是策略变更）。

- 基准由 `open → close`（买入日开盘买、持有到决策日收盘）改为 `close → close`
  （`scripts/backtest_ext.py` 的 `nav_eq`），manifest 增加
  `bench_convention: close_to_close_symmetric`。
- **策略净值五组逐位不变**；变化的只有等权基准，因为它此前承担了整段隔夜跳空。
- 等权基准年化：2022+ 58 期窗口 −0.24% → **−0.96%**；全区间 78 期窗口 +5.23% → **+3.93%**。
- 相对等权年化超额：2022+ **+3.41pp → +4.12pp**；全区间 78 期 **−0.28pp → +1.02pp**。
  注意：全区间由「略跑输」变「小幅跑赢」，但前 20 期（2019-12~2022-01）年化仍跑输 7.66pp，
  符号完全由窗口切点决定——**本项目不作 alpha 声明**。
- 旧口径数字（含对外引用过的 **+3.42pp**）见 `REVISION_LOG.md` §2 / §4；`+3.42pp` 是把
  「算术净 +2.19」与「复利 +1.22」两个已四舍五入的分量相加得到的，精确值为 **+3.41pp**。
- 回归：`pytest` **119 passed**；五组回测（`full_all` / `full_ex13` / `full2022` / `d02` / `d05`）
  全部 EXIT=0。

配套提交：`50c369e`（代码）→ `5daa563`（五组改数）→ `696b828` / `396a052` / `239fd73`（manifest
契约测试与子进程编码修复）。

---

## v1.0（未打 tag，仅口径名）

- 数据层冻结入仓：`data/industry_map.csv`（549 只，sha256 `cf780b83…`）、
  `data/bench_weights_full.csv`（97 月，official 35 / selfmade_adj 61 / selfmade_raw 1）、
  `data/industry_map_csindex.csv`、`data/industry_map_manual.csv`（13 只人工补录）。
- 口径为 `open → close`，等权基准含隔夜跳空；2022+ 总超额 **+3.41pp**（几何差）。
- 该版本没有独立 tag：v1.0 的数字定版在 `REVISION_LOG.md` §2，回看历史提交即溯到。
