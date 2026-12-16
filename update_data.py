import os
import time
from datetime import datetime, timedelta
import pandas as pd
import akshare as ak

os.makedirs("data", exist_ok=True)
OUT = "data/etf_history.csv"
CODES = {"512100": "SSE", "159845": "SZSE", "560010": "SSE"}

def fetch_sse_day(day):
    ds = day.strftime("%Y%m%d")
    try:
        x = ak.fund_etf_scale_sse(date=ds)
        if x is None or x.empty:
            return pd.DataFrame()
        x["基金代码"] = x["基金代码"].astype(str).str.zfill(6)
        x = x[x["基金代码"].isin(["512100", "560010"])].copy()
        if x.empty:
            return pd.DataFrame()
        x["date"] = pd.to_datetime(x["统计日期"], errors="coerce")
        x["shares"] = pd.to_numeric(x["基金份额"], errors="coerce")
        x["code"] = x["基金代码"]
        return x[["date", "code", "shares"]].dropna()
    except Exception as e:
        print(f"SSE {ds} failed: {e}")
        return pd.DataFrame()

def fetch_szse_range(start, end):
    try:
        x = ak.fund_scale_daily_szse(
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            symbol="ETF",
        )
        if x is None or x.empty:
            return pd.DataFrame()
        x["基金代码"] = x["基金代码"].astype(str).str.zfill(6)
        x = x[x["基金代码"] == "159845"].copy()
        if x.empty:
            return pd.DataFrame()
        x["date"] = pd.to_datetime(x["日期"], errors="coerce")
        x["shares"] = pd.to_numeric(x["基金份额"], errors="coerce")
        x["code"] = x["基金代码"]
        return x[["date", "code", "shares"]].dropna()
    except Exception as e:
        print(f"SZSE range failed: {e}")
        return pd.DataFrame()

def fetch_prices(code, start, end):
    try:
        x = ak.fund_etf_hist_em(
            symbol=code,
            period="daily",
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            adjust="",
        )
        if x is None or x.empty:
            return pd.DataFrame()
        x = x.rename(columns={"日期":"date", "收盘":"close", "涨跌幅":"pct_change", "成交额":"amount"})
        x["date"] = pd.to_datetime(x["date"], errors="coerce")
        for c in ["close", "pct_change", "amount"]:
            if c in x:
                x[c] = pd.to_numeric(x[c], errors="coerce")
        keep = [c for c in ["date", "close", "pct_change", "amount"] if c in x.columns]
        return x[keep].dropna(subset=["date"])
    except Exception as e:
        print(f"Price {code} failed: {e}")
        return pd.DataFrame()

today = datetime.now().date()
# 首次运行回填约1年；之后每次重抓最近10个自然日以覆盖交易所延迟更新。
if os.path.exists(OUT):
    old = pd.read_csv(OUT, dtype={"code": str})
    old["date"] = pd.to_datetime(old["date"], errors="coerce")
    start = today - timedelta(days=14)
else:
    old = pd.DataFrame()
    start = today - timedelta(days=370)

# 上海交易所份额接口按日期查询。回填时逐日请求，遇到非交易日/无数据会跳过。
sse_rows = []
d = start
while d <= today:
    if d.weekday() < 5:
        z = fetch_sse_day(d)
        if not z.empty:
            sse_rows.append(z)
        time.sleep(0.15)
    d += timedelta(days=1)

new_parts = sse_rows[:]
# 深圳交易所接口单次查询区间不超过约6个月，分段请求。
if start <= today:
    cursor = start
    while cursor <= today:
        chunk_end = min(cursor + timedelta(days=170), today)
        z = fetch_szse_range(cursor, chunk_end)
        if not z.empty:
            new_parts.append(z)
        cursor = chunk_end + timedelta(days=1)
        time.sleep(0.3)

shares = pd.concat(new_parts, ignore_index=True) if new_parts else pd.DataFrame(columns=["date","code","shares"])
if not old.empty:
    old_shares = old[["date","code","shares"]].copy() if {"date","code","shares"}.issubset(old.columns) else pd.DataFrame()
    if not old_shares.empty:
        old_shares["code"] = old_shares["code"].astype(str).str.zfill(6)
        shares = pd.concat([old_shares, shares], ignore_index=True)

if shares.empty:
    raise RuntimeError("没有取得交易所ETF份额数据；请查看Actions日志，勿用估算数据替代。")

shares["code"] = shares["code"].astype(str).str.zfill(6)
shares["date"] = pd.to_datetime(shares["date"], errors="coerce")
shares["shares"] = pd.to_numeric(shares["shares"], errors="coerce")
shares = shares.dropna(subset=["date","code","shares"]).drop_duplicates(["date","code"], keep="last")

# 获取行情历史，保留公开行情价格。此处不以价格变化推算份额。
price_parts = []
for code in CODES:
    pstart = max(start, (shares[shares["code"] == code]["date"].min().date() if not shares[shares["code"] == code].empty else start))
    p = fetch_prices(code, pstart, today)
    if not p.empty:
        p["code"] = code
        price_parts.append(p)
    time.sleep(0.3)
prices = pd.concat(price_parts, ignore_index=True) if price_parts else pd.DataFrame(columns=["date","code","close","pct_change","amount"])
if not prices.empty:
    prices["code"] = prices["code"].astype(str).str.zfill(6)
    prices["date"] = pd.to_datetime(prices["date"], errors="coerce")
    prices = prices.drop_duplicates(["date","code"], keep="last")

result = shares.merge(prices, on=["date","code"], how="left")
# 若旧文件已有更长价格历史，保留它并与新数据合并
if not old.empty:
    old["code"] = old["code"].astype(str).str.zfill(6)
    if "date" in old:
        old["date"] = pd.to_datetime(old["date"], errors="coerce")
    cols = ["date","code","shares"] + [c for c in ["close","pct_change","amount"] if c in old.columns]
    old_use = old[cols].copy()
    result = pd.concat([old_use, result], ignore_index=True)
result = result.dropna(subset=["date","code","shares"])
result["code"] = result["code"].astype(str).str.zfill(6)
result = result.sort_values(["code","date"]).drop_duplicates(["date","code"], keep="last")
result.to_csv(OUT, index=False, encoding="utf-8-sig")
with open("data/update_status.txt", "w", encoding="utf-8") as f:
    f.write(f"updated_at={datetime.now().isoformat(timespec='seconds')}\n")
    f.write(f"rows={len(result)}\n")
    f.write(f"latest_date={result['date'].max()}\n")
print(result.groupby("code")["date"].agg(["min","max","count"]))
print("Saved", OUT, len(result), "rows")
