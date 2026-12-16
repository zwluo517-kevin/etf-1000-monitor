import os
from datetime import datetime, timedelta
import pandas as pd
import streamlit as st
import plotly.express as px

st.set_page_config(page_title="中证1000 ETF份额与趋势监测", page_icon="📊", layout="wide")
st.title("中证1000 ETF份额与趋势监测")
st.caption("样本：512100、159845、560010｜收盘后研究工具，不构成交易信号")

DATA_FILE = "data/etf_history.csv"
META_FILE = "data/update_status.txt"
NAMES = {
    "512100": "南方中证1000ETF（沪市）",
    "159845": "华夏中证1000ETF（深市）",
    "560010": "广发中证1000ETF（沪市）",
}

@st.cache_data(ttl=900)
def load_data():
    if not os.path.exists(DATA_FILE):
        return pd.DataFrame()
    try:
        df = pd.read_csv(DATA_FILE, dtype={"code": str})
        if df.empty:
            return df
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        for c in ["shares", "close", "amount", "pct_change"]:
            if c in df:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["date", "code", "shares"])
        df["code"] = df["code"].astype(str).str.zfill(6)
        return df.sort_values(["code", "date"]).drop_duplicates(["code", "date"], keep="last")
    except Exception:
        return pd.DataFrame()

df = load_data()
if df.empty:
    st.warning("目前还没有历史数据。请先按项目说明运行 GitHub Actions 的“ETF Daily Data Update”工作流。")
    st.info("首次回填需要时间；数据写入 data/etf_history.csv 后，刷新网页即可查看。")
    st.stop()

df["name"] = df["code"].map(NAMES).fillna(df["code"])
latest_date = df["date"].max()
st.caption(f"本地数据最新日期：{latest_date:%Y-%m-%d}。份额来自交易所公开披露；价格来自公开行情接口。若数据尚未更新，结论可能滞后。")

with st.sidebar:
    st.header("分析设置")
    window = st.selectbox("份额分位数历史窗口", ["60个交易日", "1年", "3年"], index=1)
    pct_n = {"60个交易日": 60, "1年": 250, "3年": 750}[window]
    st.caption("历史样本不足时，分位数使用实际可用样本并显示样本数。")
    selected = st.multiselect("查看ETF", list(NAMES.keys()), default=list(NAMES.keys()))
    st.caption("份额单位统一为“份”。估算净申购额 = 份额变化 × 当日收盘价，不等同于官方披露的投资者净买入。")

view = df[df["code"].isin(selected)].copy()
if view.empty:
    st.warning("所选ETF没有可用数据。")
    st.stop()

def percentile_rank(series):
    s = pd.to_numeric(series, errors="coerce").dropna()
    if len(s) < 2:
        return float("nan")
    return float((s <= s.iloc[-1]).mean() * 100)

rows = []
for code, g in view.groupby("code"):
    g = g.sort_values("date").copy()
    g["share_change"] = g["shares"].diff()
    g["flow_est"] = g["share_change"] * g["close"]
    g["share_change_pct"] = g["shares"].pct_change() * 100
    latest = g.iloc[-1]
    sample = g.tail(pct_n)
    q_pct = percentile_rank(sample["shares"])
    g20 = g["shares"].pct_change(20) * 100
    g5flow = g["flow_est"].rolling(5, min_periods=3).sum()
    g20flow = g["flow_est"].rolling(20, min_periods=10).sum()
    flow5pct = percentile_rank(g5flow.tail(pct_n))
    flow20pct = percentile_rank(g20flow.tail(pct_n))
    growth20pct = percentile_rank(g20.tail(pct_n))
    rows.append({
        "代码": code,
        "ETF": NAMES.get(code, code),
        "最新份额（亿份）": latest["shares"] / 1e8,
        "份额历史分位数（%）": q_pct,
        "最新日份额变化（亿份）": latest["share_change"] / 1e8 if pd.notna(latest["share_change"]) else float("nan"),
        "估算净申购额（亿元）": latest["flow_est"] / 1e8 if pd.notna(latest["flow_est"]) else float("nan"),
        "5日估算净申购（亿元）": g5flow.iloc[-1] / 1e8 if len(g5flow) else float("nan"),
        "20日估算净申购（亿元）": g20flow.iloc[-1] / 1e8 if len(g20flow) else float("nan"),
        "20日份额变化率（%）": g20.iloc[-1] if len(g20) else float("nan"),
        "5日净申购历史分位数（%）": flow5pct,
        "20日净申购历史分位数（%）": flow20pct,
        "20日份额变化率历史分位数（%）": growth20pct,
        "样本数": len(sample),
    })

summary = pd.DataFrame(rows)
st.subheader("1. 最新资金与份额概览")
st.dataframe(summary.round(2), use_container_width=True, hide_index=True)

st.subheader("2. ETF份额历史分位数")
fig = px.line(view, x="date", y="shares", color="code", title="每日ETF总份额（原始交易所披露）",
              labels={"date":"日期","shares":"份额（份）","code":"ETF代码"})
st.plotly_chart(fig, use_container_width=True)

st.subheader("3. 估算净申购额")
flow_view = view.sort_values(["code","date"]).copy()
flow_view["份额变化"] = flow_view.groupby("code")["shares"].diff()
flow_view["估算净申购额（亿元）"] = flow_view["份额变化"] * flow_view["close"] / 1e8
fig2 = px.bar(flow_view, x="date", y="估算净申购额（亿元）", color="code", barmode="group",
              title="每日估算净申购额（份额变化 × 收盘价）")
st.plotly_chart(fig2, use_container_width=True)

st.subheader("4. 价格与份额变化是否背离")
if "pct_change" in flow_view.columns:
    fig3 = px.line(flow_view, x="date", y="pct_change", color="code",
                   title="ETF每日涨跌幅（公开行情数据）",
                   labels={"date":"日期","pct_change":"涨跌幅（%）","code":"ETF代码"})
    st.plotly_chart(fig3, use_container_width=True)

st.subheader("5. 自动化解读（规则提示，不是预测保证）")
for _, r in summary.iterrows():
    st.markdown(f"**{r['代码']}｜{r['ETF']}**")
    q = r["份额历史分位数（%）"]
    f20 = r["20日估算净申购（亿元）"]
    f20p = r["20日净申购历史分位数（%）"]
    if pd.isna(q) or pd.isna(f20):
        st.write("数据不足，暂不解读。")
    else:
        notes = []
        if q >= 80:
            notes.append("总份额处于当前历史窗口的较高分位；这表示份额存量高，不等于马上见顶。")
        elif q <= 20:
            notes.append("总份额处于当前历史窗口的较低分位；低配置本身不代表马上反弹。")
        else:
            notes.append("总份额处于当前历史窗口的中间区间。")
        if f20 > 0:
            notes.append(f"近20日估算净申购为正（约{f20:.2f}亿元），观察是否持续。")
        elif f20 < 0:
            notes.append(f"近20日估算净申购为负（约{f20:.2f}亿元），观察赎回是否扩大。")
        if pd.notna(f20p):
            notes.append(f"20日净申购历史分位数约为{f20p:.0f}%，基于当前可用历史样本。")
        st.write(" ".join(notes))

st.subheader("6. 数据质量与口径说明")
st.markdown("""
- **真实披露数据**：交易所公布的ETF每日基金份额。
- **估算数据**：估算净申购额 = 当日份额变化 × 当日收盘价；并非交易所直接公布的资金流，也无法识别资金主体。
- **历史分位数**：仅使用本地已成功采集的历史数据；样本不足时不应把它当成完整一年或三年分位数。
- **滞后问题**：交易所数据更新时间不同，深市份额数据可能比沪市晚；跨市场比较时要看各代码的实际最新日期。
- **缺失值**：不插值、不把缺失数据填成零。
- 这三个样本都属于中证1000 ETF，不能单独代表创业板、科创50或整个A股市场。
""")

st.download_button("下载当前数据 CSV", data=df.to_csv(index=False).encode("utf-8-sig"),
                   file_name="etf_history.csv", mime="text/csv")
