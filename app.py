"""
全球股票 / ETF 组合实时回测看板 (Streamlit + yfinance + Plotly)
================================================================
功能亮点：
1. 支持输入全球任意美股/ETF、港股(.HK)、A股(.SS/.SZ)、新加坡股(.SI)及加密货币(-USD)代码。
2. 交互式表格自由增删标的与权重，支持一键载入经典策略预设。
3. 支持两种历史区间处理模式：
   - 共同上市日对齐（所有标的均具备真实历史数据的区间）
   - 成立前由第一基准替代（例如某新ETF上市前仓位自动由 SPY 替代，便于长周期回测）
4. 支持 每周 / 每月 / 每季度 / 每半年 / 每年 / 不调仓 六种再平衡频率。
5. 提供累计净值曲线（线性/对数坐标）、动态回撤曲线、年度收益柱状图、相关性热力图与 CSV 导出。
"""

import datetime as dt
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

# =============================================================================
# 1. 页面基础配置与自定义金融风格样式
# =============================================================================
st.set_page_config(
    page_title="全球股票/ETF 组合实时回测看板",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.5rem;
        padding-bottom: 2.5rem;
    }
    div[data-testid="stMetric"] {
        background-color: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 12px;
        padding: 14px 16px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    }
    div[data-testid="stMetricValue"] {
        font-variant-numeric: tabular-nums;
        font-weight: 700;
    }
    .stTabs [data-baseweb="tab-list"] {
        gap: 8px;
    }
    .stTabs [data-baseweb="tab"] {
        border-radius: 8px 8px 0 0;
        padding: 8px 16px;
        font-weight: 600;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# =============================================================================
# 2. 预设组合模板
# =============================================================================
PRESETS: Dict[str, List[Dict[str, object]]] = {
    "四合一美股 ETF (SPMO/MOAT/IWY/SCHD)": [
        {"代码": "SPMO", "权重(%)": 25.0},
        {"代码": "MOAT", "权重(%)": 25.0},
        {"代码": "IWY", "权重(%)": 25.0},
        {"代码": "SCHD", "权重(%)": 25.0},
    ],
    "美股核心科技 + 红利 (QQQ/NVDA/MSFT/SCHD)": [
        {"代码": "QQQ", "权重(%)": 40.0},
        {"代码": "NVDA", "权重(%)": 15.0},
        {"代码": "MSFT", "权重(%)": 15.0},
        {"代码": "SCHD", "权重(%)": 30.0},
    ],
    "经典全天候股债金 (VOO/TLT/GLD/SHY)": [
        {"代码": "VOO", "权重(%)": 45.0},
        {"代码": "TLT", "权重(%)": 25.0},
        {"代码": "GLD", "权重(%)": 20.0},
        {"代码": "SHY", "权重(%)": 10.0},
    ],
    "中美科技跨境组合 (QQQ/0700.HK/510300.SS)": [
        {"代码": "QQQ", "权重(%)": 50.0},
        {"代码": "0700.HK", "权重(%)": 25.0},
        {"代码": "510300.SS", "权重(%)": 25.0},
    ],
}

# =============================================================================
# 3. 雅虎财经实时数据拉取（带 1 小时缓存与多版本兼容处理）
# =============================================================================
@st.cache_data(ttl=3600, show_spinner=False)
def fetch_adjusted_prices(
    tickers: Tuple[str, ...],
    start_date: dt.date,
    end_date: dt.date,
) -> Tuple[pd.DataFrame, List[str]]:
    """
    批量拉取复权收盘价（auto_adjust=True，含股息再投资总回报）。
    返回：(价格DataFrame, 拉取失败或无数据的代码列表)
    """
    unique_tickers = list(dict.fromkeys(tickers))
    if not unique_tickers:
        return pd.DataFrame(), []

    # 往前多取 10 天缓冲，确保周线重采样首期有前值
    query_start = start_date - dt.timedelta(days=10)
    query_end = end_date + dt.timedelta(days=2)

    try:
        raw = yf.download(
            tickers=unique_tickers,
            start=query_start.strftime("%Y-%m-%d"),
            end=query_end.strftime("%Y-%m-%d"),
            auto_adjust=True,
            progress=False,
            threads=True,
        )
    except Exception as exc:
        raise RuntimeError(f"雅虎财经接口请求失败：{exc}") from exc

    if raw is None or raw.empty:
        return pd.DataFrame(), unique_tickers

    # 兼容 yfinance 单标的与多标的返回的不同列结构
    if isinstance(raw.columns, pd.MultiIndex):
        if "Close" in raw.columns.get_level_values(0):
            prices = raw["Close"].copy()
        elif "Adj Close" in raw.columns.get_level_values(0):
            prices = raw["Adj Close"].copy()
        else:
            prices = raw.xs(raw.columns.get_level_values(0)[0], axis=1, level=0).copy()
    else:
        col_name = "Close" if "Close" in raw.columns else raw.columns[0]
        prices = raw[[col_name]].copy()
        prices.columns = [unique_tickers[0]]

    # 去除时区信息并统一日期索引
    if getattr(prices.index, "tz", None) is not None:
        prices.index = prices.index.tz_localize(None)
    prices.index = pd.to_datetime(prices.index)
    prices = prices.sort_index()

    # 检查哪些代码完全缺失
    missing_tickers = []
    valid_cols = []
    for t in unique_tickers:
        if t not in prices.columns or prices[t].dropna().empty:
            missing_tickers.append(t)
        else:
            valid_cols.append(t)

    prices = prices[valid_cols].dropna(how="all")
    return prices, missing_tickers


# =============================================================================
# 4. 核心回测与指标计算引擎
# =============================================================================
def get_rebalance_flags(dates: pd.DatetimeIndex, freq_code: str) -> np.ndarray:
    """
    根据调仓频率生成布尔数组：True 表示在该期开盘/期初执行再平衡。
    """
    n = len(dates)
    flags = np.zeros(n, dtype=bool)
    if freq_code == "none" or n <= 1:
        return flags

    if freq_code == "weekly":
        prev_keys = [(d.isocalendar().year, d.isocalendar().week) for d in dates]
    elif freq_code == "monthly":
        prev_keys = [(d.year, d.month) for d in dates]
    elif freq_code == "quarterly":
        prev_keys = [(d.year, (d.month - 1) // 3) for d in dates]
    elif freq_code == "semi":
        prev_keys = [(d.year, 0 if d.month <= 6 else 1) for d in dates]
    elif freq_code == "annual":
        prev_keys = [d.year for d in dates]
    else:
        return flags

    for i in range(1, n):
        if prev_keys[i] != prev_keys[i - 1]:
            flags[i] = True
    return flags


def run_portfolio_backtest(
    prices_raw: pd.DataFrame,
    port_weights: Dict[str, float],
    benchmarks: List[str],
    start_date: dt.date,
    end_date: dt.date,
    sample_freq: str,
    rebalance_freq: str,
    align_mode: str,
    initial_capital: float,
    rf_rate_pct: float,
) -> Dict[str, object]:
    """
    执行完整的组合与基准回测，返回净值曲线、回撤序列、核心指标与年度收益表。
    """
    port_tickers = list(port_weights.keys())
    all_tickers = list(dict.fromkeys(port_tickers + benchmarks))

    # 1. 重采样（周线 W-FRI 或 日线）
    if sample_freq == "W":
        df_px = prices_raw[all_tickers].resample("W-FRI").last()
        periods_per_year = 52.0
    else:
        df_px = prices_raw[all_tickers].ffill()
        periods_per_year = 252.0

    # 计算单期收益率
    rets = df_px.pct_change()

    # 按用户选定的起止日期切片
    rets = rets.loc[
        (rets.index >= pd.Timestamp(start_date))
        & (rets.index <= pd.Timestamp(end_date))
    ].copy()

    # 记录各标的在区间内的真实首日
    first_valid_dates = {}
    for t in all_tickers:
        valid_series = rets[t].dropna()
        first_valid_dates[t] = (
            valid_series.index[0].strftime("%Y-%m-%d") if not valid_series.empty else "无数据"
        )

    # 2. 处理缺失历史（成立前对齐方式）
    primary_bench = benchmarks[0] if benchmarks else None
    proxy_notes: List[str] = []

    if align_mode == "proxy" and primary_bench is not None and primary_bench in rets.columns:
        # 先以主基准的有效区间为基准时间轴
        rets = rets[rets[primary_bench].notna()].copy()
        for t in all_tickers:
            if t == primary_bench:
                continue
            missing_mask = rets[t].isna()
            if missing_mask.any():
                missing_count = int(missing_mask.sum())
                rets.loc[missing_mask, t] = rets.loc[missing_mask, primary_bench]
                if t in port_tickers:
                    proxy_notes.append(
                        f"**{t}** 在上市前共 {missing_count} 期由基准 **{primary_bench}** 替代"
                    )
    else:
        # 严格共同上市日对齐：仅保留所有选中标的均有数据的日期
        rets = rets.dropna(subset=all_tickers).copy()

    if len(rets) < 2:
        raise ValueError("所选时间区间内有效交易数据不足（少于 2 期），请调宽日期或更换标的。")

    dates = rets.index
    n = len(dates)

    # 3. 模拟组合再平衡净值演进
    rebal_flags = get_rebalance_flags(dates, rebalance_freq)
    sleeves = {t: initial_capital * port_weights[t] for t in port_tickers}

    port_equity = np.zeros(n, dtype=float)
    port_rets = np.zeros(n, dtype=float)
    prev_val = initial_capital

    for i in range(n):
        if rebal_flags[i]:
            cur_total = sum(sleeves.values())
            for t in port_tickers:
                sleeves[t] = cur_total * port_weights[t]

        new_total = 0.0
        for t in port_tickers:
            r = float(rets.iloc[i][t])
            sleeves[t] *= 1.0 + r
            new_total += sleeves[t]

        port_equity[i] = new_total
        port_rets[i] = (new_total / prev_val) - 1.0
        prev_val = new_total

    # 4. 构造净值与收益率汇总表
    equity_df = pd.DataFrame(index=dates)
    ret_df = pd.DataFrame(index=dates)

    equity_df["自定义组合"] = port_equity
    ret_df["自定义组合"] = port_rets

    for t in all_tickers:
        r_arr = rets[t].to_numpy(dtype=float)
        equity_df[t] = initial_capital * np.cumprod(1.0 + r_arr)
        ret_df[t] = r_arr

    # 5. 计算回撤曲线与核心风控绩效指标
    drawdown_df = pd.DataFrame(index=dates)
    metrics: Dict[str, Dict[str, float]] = {}

    years_span = max((dates[-1] - dates[0]).days / 365.25, 1.0 / periods_per_year)

    for col in equity_df.columns:
        eq = equity_df[col].to_numpy(dtype=float)
        r_series = ret_df[col].to_numpy(dtype=float)

        # 加上期初本金计算峰值，确保第一期下跌也能准确反映回撤
        eq_with_start = np.concatenate(([initial_capital], eq))
        running_peak = np.maximum.accumulate(eq_with_start)[1:]
        dd = (eq / running_peak - 1.0) * 100.0
        drawdown_df[col] = dd

        final_val = float(eq[-1])
        total_ret_pct = (final_val / initial_capital - 1.0) * 100.0
        cagr_pct = ((final_val / initial_capital) ** (1.0 / years_span) - 1.0) * 100.0
        max_dd_pct = float(np.min(dd))
        ann_vol_pct = float(np.std(r_series, ddof=1) * np.sqrt(periods_per_year) * 100.0)
        sharpe = (cagr_pct - rf_rate_pct) / ann_vol_pct if ann_vol_pct > 1e-9 else 0.0
        calmar = cagr_pct / abs(max_dd_pct) if abs(max_dd_pct) > 1e-9 else 0.0

        metrics[col] = {
            "final_val": final_val,
            "total_ret": total_ret_pct,
            "cagr": cagr_pct,
            "max_dd": max_dd_pct,
            "ann_vol": ann_vol_pct,
            "sharpe": sharpe,
            "calmar": calmar,
        }

    # 6. 计算自然年度收益率明细
    annual_df = (1.0 + ret_df).groupby(ret_df.index.year).prod() - 1.0
    annual_df = annual_df * 100.0
    annual_df.index = annual_df.index.astype(str)

    # 7. 计算成分标的相关系数矩阵
    corr_df = ret_df[port_tickers].corr() if len(port_tickers) >= 2 else pd.DataFrame()

    return {
        "dates": dates,
        "years_span": years_span,
        "equity_df": equity_df,
        "ret_df": ret_df,
        "drawdown_df": drawdown_df,
        "metrics": metrics,
        "annual_df": annual_df,
        "corr_df": corr_df,
        "proxy_notes": proxy_notes,
        "first_valid_dates": first_valid_dates,
    }


# =============================================================================
# 5. 侧边栏：组合配置与回测参数
# =============================================================================
if "portfolio_df" not in st.session_state:
    st.session_state.portfolio_df = pd.DataFrame(
        PRESETS["四合一美股 ETF (SPMO/MOAT/IWY/SCHD)"]
    )

with st.sidebar:
    st.title("⚙️ 组合回测配置")

    # 快捷预设
    selected_preset = st.selectbox(
        "快速载入经典组合模板",
        options=["（自定义编辑）"] + list(PRESETS.keys()),
        index=0,
    )
    if selected_preset != "（自定义编辑）":
        if st.button("应用此模板", use_container_width=True):
            st.session_state.portfolio_df = pd.DataFrame(PRESETS[selected_preset])
            st.rerun()

    st.markdown("##### 1. 投资组合标的与权重")
    st.caption(
        "可直接修改代码、双击改权重，或点表格底部 `+` 新增任意标的。"
        "美股填 `AAPL`/`SPMO`，港股填 `0700.HK`，A股填 `510300.SS`/`159915.SZ`。"
    )

    edited_df = st.data_editor(
        st.session_state.portfolio_df,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        column_config={
            "代码": st.column_config.TextColumn(
                "代码 (Ticker)",
                help="输入雅虎财经代码，如 SPMO, NVDA, 0700.HK, 510300.SS",
                required=True,
            ),
            "权重(%)": st.column_config.NumberColumn(
                "权重 (%)",
                min_value=0.0,
                max_value=100.0,
                step=5.0,
                format="%.1f",
                required=True,
            ),
        },
        key="portfolio_editor",
    )

    # 清洗用户编辑后的标的与权重
    cleaned_weights: Dict[str, float] = {}
    for _, row in edited_df.iterrows():
        raw_ticker = str(row.get("代码", "")).strip().upper()
        raw_w = row.get("权重(%)", 0.0)
        if raw_ticker and pd.notna(raw_w) and float(raw_w) > 0:
            cleaned_weights[raw_ticker] = cleaned_weights.get(raw_ticker, 0.0) + float(raw_w)

    raw_weight_sum = sum(cleaned_weights.values())
    if raw_weight_sum <= 0:
        st.error("请至少保留 1 个权重大于 0 的有效标的。")
    elif abs(raw_weight_sum - 100.0) > 0.01:
        st.warning(f"当前权重合计 **{raw_weight_sum:.1f}%**，回测将自动按比例归一化至 100%。")
    else:
        st.success("当前权重合计 100.0%")

    st.divider()
    st.markdown("##### 2. 对比基准与回测区间")

    bench_input = st.text_input(
        "对比基准代码（英文逗号分隔）",
        value="SPY, QQQ",
        help="第一个基准将作为“成立前替代模式”的默认替代标的。",
    )
    benchmarks = [
        b.strip().upper() for b in bench_input.split(",") if b.strip()
    ]

    today = dt.date.today()
    default_start = dt.date(today.year - 10, 1, 1)
    col_d1, col_d2 = st.columns(2)
    with col_d1:
        start_date = st.date_input("开始日期", value=default_start, min_value=dt.date(1995, 1, 1), max_value=today)
    with col_d2:
        end_date = st.date_input("结束日期", value=today, min_value=start_date, max_value=today)

    align_choice = st.radio(
        "新上市标的（历史缺失段）处理方式",
        options=["成立前由第1基准替代（适合长周期）", "共同上市日对齐（全真实数据）"],
        index=0,
    )
    align_mode = "proxy" if align_choice.startswith("成立前") else "intersection"

    st.divider()
    st.markdown("##### 3. 资金与调仓规则")

    initial_capital = st.number_input(
        "初始投入本金",
        min_value=100.0,
        max_value=100_000_000.0,
        value=10000.0,
        step=1000.0,
    )

    rebal_label_map = {
        "每半年再平衡": "semi",
        "每年再平衡": "annual",
        "每季度再平衡": "quarterly",
        "每月再平衡": "monthly",
        "每周再平衡": "weekly",
        "买入并持有（不调仓）": "none",
    }
    rebal_label = st.selectbox("调仓频率", options=list(rebal_label_map.keys()), index=0)
    rebalance_freq = rebal_label_map[rebal_label]

    freq_label = st.radio("行情采样精度", options=["周线 (W-FRI，推荐)", "日线 (1D)"], horizontal=True)
    sample_freq = "W" if freq_label.startswith("周线") else "D"

    rf_rate_pct = st.number_input("无风险利率 (%，用于夏普比率)", min_value=0.0, max_value=10.0, value=2.0, step=0.25)

# =============================================================================
# 6. 主界面标题与执行回测
# =============================================================================
st.title("📈 全球股票 / ETF 组合实时回测看板")
st.caption("实时拉取 Yahoo Finance 复权历史行情（含股息再投资），自由组合任意标的并与大盘基准对比。")

if raw_weight_sum <= 0:
    st.info("请在左侧边栏输入至少 1 个股票或 ETF 代码及权重。")
    st.stop()

norm_weights = {t: w / raw_weight_sum for t, w in cleaned_weights.items()}
all_query_tickers = tuple(dict.fromkeys(list(norm_weights.keys()) + benchmarks))

with st.spinner("正在从 Yahoo Finance 实时拉取复权历史行情并计算回测..."):
    try:
        prices_df, missing_tickers = fetch_adjusted_prices(all_query_tickers, start_date, end_date)
    except Exception as exc:
        st.error(f"数据获取失败：{exc}")
        st.stop()

if missing_tickers:
    st.warning(
        f"以下标的在所选区间内未找到有效数据，已自动忽略：{', '.join(missing_tickers)}。"
        "（提示：港股需加 `.HK`，上交所加 `.SS`，深交所加 `.SZ`）"
    )

# 过滤掉无效标的并重新归一化
valid_port_weights = {t: w for t, w in norm_weights.items() if t in prices_df.columns}
valid_benchmarks = [b for b in benchmarks if b in prices_df.columns]

if not valid_port_weights:
    st.error("组合中没有任何有效标的具备历史行情数据，请检查代码拼写。")
    st.stop()

v_sum = sum(valid_port_weights.values())
valid_port_weights = {t: w / v_sum for t, w in valid_port_weights.items()}

try:
    res = run_portfolio_backtest(
        prices_raw=prices_df,
        port_weights=valid_port_weights,
        benchmarks=valid_benchmarks,
        start_date=start_date,
        end_date=end_date,
        sample_freq=sample_freq,
        rebalance_freq=rebalance_freq,
        align_mode=align_mode,
        initial_capital=initial_capital,
        rf_rate_pct=rf_rate_pct,
    )
except Exception as exc:
    st.error(f"回测计算出错：{exc}")
    st.stop()

# =============================================================================
# 7. 回测区间提示与核心 KPI 卡片
# =============================================================================
actual_start = res["dates"][0].strftime("%Y-%m-%d")
actual_end = res["dates"][-1].strftime("%Y-%m-%d")
weight_summary = " · ".join([f"{t} {w*100:.1f}%" for t, w in valid_port_weights.items()])

info_msg = (
    f"**实际回测区间：** `{actual_start}` 至 `{actual_end}`（共 **{len(res['dates'])}** 期 / **{res['years_span']:.2f}** 年） | "
    f"**调仓方式：** {rebal_label} | **当前仓位：** {weight_summary}"
)
if res["proxy_notes"]:
    info_msg += "\n\n**成立前替代说明：** " + "；".join(res["proxy_notes"]) + "。"
st.info(info_msg)

# 顶部 KPI 对比区
port_m = res["metrics"]["自定义组合"]
bench1 = valid_benchmarks[0] if len(valid_benchmarks) >= 1 else None
bench1_m = res["metrics"][bench1] if bench1 else None

kpi_cols = st.columns(5)
with kpi_cols[0]:
    delta_final = (
        f"vs {bench1}: {port_m['final_val'] - bench1_m['final_val']:+,.0f}"
        if bench1_m
        else None
    )
    st.metric("组合期末总资产", f"${port_m['final_val']:,.0f}", delta=delta_final)
with kpi_cols[1]:
    delta_tot = (
        f"vs {bench1}: {port_m['total_ret'] - bench1_m['total_ret']:+.2f}%"
        if bench1_m
        else None
    )
    st.metric("累计总收益率", f"{port_m['total_ret']:+.2f}%", delta=delta_tot)
with kpi_cols[2]:
    delta_cagr = (
        f"vs {bench1}: {port_m['cagr'] - bench1_m['cagr']:+.2f}%"
        if bench1_m
        else None
    )
    st.metric("年化收益率 (CAGR)", f"{port_m['cagr']:.2f}%", delta=delta_cagr)
with kpi_cols[3]:
    delta_mdd = (
        f"vs {bench1}: {port_m['max_dd'] - bench1_m['max_dd']:+.2f}%"
        if bench1_m
        else None
    )
    st.metric("区间最大回撤", f"{port_m['max_dd']:.2f}%", delta=delta_mdd)
with kpi_cols[4]:
    delta_sharpe = (
        f"vs {bench1}: {port_m['sharpe'] - bench1_m['sharpe']:+.2f}"
        if bench1_m
        else None
    )
    st.metric("夏普比率 (Sharpe)", f"{port_m['sharpe']:.2f}", delta=delta_sharpe)

# =============================================================================
# 8. 交互式图表区（Plotly）
# =============================================================================
tab_equity, tab_dd, tab_annual, tab_struct = st.tabs(
    ["📈 累计净值走势", "🌊 动态回撤曲线", "📊 年度收益与明细", "🧩 仓位与相关性分析"]
)

PALETTE = ["#1e3a8a", "#059669", "#ea580c", "#7c3aed", "#e11d48", "#0891b2", "#d97706", "#4f46e5"]

# --- Tab 1: 累计净值走势 ---
with tab_equity:
    c_opt1, c_opt2 = st.columns([2, 1])
    with c_opt1:
        show_constituents = st.checkbox("在主图中叠加显示各成分股/ETF 独立净值曲线", value=False)
    with c_opt2:
        use_log_scale = st.toggle("启用对数坐标 (Log Scale)", value=False)

    fig_eq = go.Figure()
    eq_df = res["equity_df"]

    # 组合主线
    fig_eq.add_trace(
        go.Scatter(
            x=eq_df.index,
            y=eq_df["自定义组合"],
            name="自定义组合",
            mode="lines",
            line=dict(color="#1e3a8a", width=3.0),
            hovertemplate="<b>自定义组合</b>: $%{y:,.0f}<extra></extra>",
        )
    )

    # 基准线
    bench_colors = ["#059669", "#ea580c", "#64748b", "#0d9488"]
    for idx, b in enumerate(valid_benchmarks):
        fig_eq.add_trace(
            go.Scatter(
                x=eq_df.index,
                y=eq_df[b],
                name=f"基准: {b}",
                mode="lines",
                line=dict(
                    color=bench_colors[idx % len(bench_colors)],
                    width=2.0,
                    dash="dash" if idx == 0 else "solid",
                ),
                hovertemplate=f"<b>{b}</b>: $%{{y:,.0f}}<extra></extra>",
            )
        )

    # 可选叠加单只标的
    if show_constituents:
        for idx, t in enumerate(valid_port_weights.keys()):
            if t in valid_benchmarks:
                continue
            fig_eq.add_trace(
                go.Scatter(
                    x=eq_df.index,
                    y=eq_df[t],
                    name=t,
                    mode="lines",
                    line=dict(color=PALETTE[(idx + 3) % len(PALETTE)], width=1.4),
                    opacity=0.82,
                    hovertemplate=f"<b>{t}</b>: $%{{y:,.0f}}<extra></extra>",
                )
            )

    fig_eq.update_layout(
        height=480,
        hovermode="x unified",
        template="plotly_white",
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        yaxis=dict(
            title="资产总值 ($)",
            type="log" if use_log_scale else "linear",
            tickprefix="$",
            tickformat=",.0f",
        ),
        xaxis=dict(title=""),
    )
    st.plotly_chart(fig_eq, use_container_width=True)

# --- Tab 2: 动态回撤曲线 ---
with tab_dd:
    fig_dd = go.Figure()
    dd_df = res["drawdown_df"]

    fig_dd.add_trace(
        go.Scatter(
            x=dd_df.index,
            y=dd_df["自定义组合"],
            name="自定义组合",
            mode="lines",
            fill="tozeroy",
            fillcolor="rgba(30, 58, 138, 0.12)",
            line=dict(color="#1e3a8a", width=2.4),
            hovertemplate="<b>自定义组合</b>: %{y:.2f}%<extra></extra>",
        )
    )
    for idx, b in enumerate(valid_benchmarks):
        fig_dd.add_trace(
            go.Scatter(
                x=dd_df.index,
                y=dd_df[b],
                name=f"基准: {b}",
                mode="lines",
                line=dict(
                    color=bench_colors[idx % len(bench_colors)],
                    width=1.8,
                    dash="dash" if idx == 0 else "solid",
                ),
                hovertemplate=f"<b>{b}</b>: %{{y:.2f}}%<extra></extra>",
            )
        )

    fig_dd.update_layout(
        height=420,
        hovermode="x unified",
        template="plotly_white",
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        yaxis=dict(title="回撤幅度 (%)", ticksuffix="%", range=[min(dd_df.min().min() * 1.1, -5), 1]),
        xaxis=dict(title=""),
    )
    st.plotly_chart(fig_dd, use_container_width=True)

# --- Tab 3: 年度收益率与完整绩效表 ---
with tab_annual:
    ann_df = res["annual_df"]
    bar_cols = ["自定义组合"] + valid_benchmarks

    fig_bar = go.Figure()
    bar_colors = ["#1e3a8a", "#10b981", "#f97316", "#64748b"]
    for idx, col in enumerate(bar_cols):
        fig_bar.add_trace(
            go.Bar(
                x=ann_df.index,
                y=ann_df[col],
                name=col,
                marker_color=bar_colors[idx % len(bar_colors)],
                hovertemplate=f"<b>{col}</b>: %{{y:+.2f}}%<extra></extra>",
            )
        )
    fig_bar.update_layout(
        barmode="group",
        height=380,
        template="plotly_white",
        margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        yaxis=dict(title="年度收益率 (%)", ticksuffix="%"),
    )
    st.plotly_chart(fig_bar, use_container_width=True)

    st.markdown("##### 综合风险收益指标对比表")
    summary_rows = []
    for col, m in res["metrics"].items():
        summary_rows.append(
            {
                "标的 / 组合": col,
                "期末资产 ($)": f"${m['final_val']:,.0f}",
                "累计总收益 (%)": f"{m['total_ret']:+.2f}%",
                "年化收益 CAGR (%)": f"{m['cagr']:.2f}%",
                "最大回撤 (%)": f"{m['max_dd']:.2f}%",
                "年化波动率 (%)": f"{m['ann_vol']:.2f}%",
                "夏普比率": f"{m['sharpe']:.2f}",
                "卡玛比率": f"{m['calmar']:.2f}",
            }
        )
    st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

    st.markdown("##### 历年收益率明细表 (%)")
    formatted_ann = ann_df.map(lambda v: f"{v:+.2f}%" if pd.notna(v) else "-")
    st.dataframe(formatted_ann, use_container_width=True)

    csv_bytes = res["equity_df"].round(2).to_csv().encode("utf-8-sig")
    st.download_button(
        label="⬇️ 导出完整净值明细 (CSV)",
        data=csv_bytes,
        file_name=f"portfolio_backtest_{actual_start}_to_{actual_end}.csv",
        mime="text/csv",
    )

# --- Tab 4: 仓位分布与相关性矩阵 ---
with tab_struct:
    col_pie, col_corr = st.columns([1, 1.3])
    with col_pie:
        st.markdown("##### 目标权重分布")
        fig_pie = go.Figure(
            data=[
                go.Pie(
                    labels=list(valid_port_weights.keys()),
                    values=[round(w * 100, 2) for w in valid_port_weights.values()],
                    hole=0.48,
                    marker_colors=PALETTE[: len(valid_port_weights)],
                    textinfo="label+percent",
                )
            ]
        )
        fig_pie.update_layout(
            height=360,
            margin=dict(l=10, r=10, t=20, b=10),
            showlegend=False,
        )
        st.plotly_chart(fig_pie, use_container_width=True)

    with col_corr:
        st.markdown("##### 成分标的收益率相关性矩阵")
        corr_df = res["corr_df"]
        if not corr_df.empty:
            fig_corr = go.Figure(
                data=go.Heatmap(
                    z=corr_df.values,
                    x=corr_df.columns,
                    y=corr_df.index,
                    zmin=-1,
                    zmax=1,
                    colorscale="RdBu_r",
                    text=np.round(corr_df.values, 2),
                    texttemplate="%{text}",
                    hovertemplate="%{x} vs %{y}: %{z:.2f}<extra></extra>",
                )
            )
            fig_corr.update_layout(
                height=360,
                margin=dict(l=10, r=10, t=20, b=10),
            )
            st.plotly_chart(fig_corr, use_container_width=True)
        else:
            st.info("组合包含 2 个及以上标的时将显示相关性热力图。")

st.caption(
    "免责声明：行情数据来源于 Yahoo Finance 复权收盘价，历史回测业绩不代表未来收益；未计入交易佣金、滑点及跨境股息预扣税。"
)
