
import os
import time
from datetime import datetime, timedelta

import pandas as pd
import akshare as ak

os.makedirs("data", exist_ok=True)

OUT = "data/etf_history.csv"
STATUS = "data/update_status.txt"

CODES = {"512100": "SSE", "159845": "SZSE", "560010": "SSE"}
SSE_CODES = ["512100", "560010"]

def read_old():
    if not os.path.exists(OUT):
        return pd.DataFrame()
    try:
        old = pd.read_csv(OUT, dtype={"code": str})
        if old.empty:
            return pd.DataFrame()
        old["code"] = old["code"].astype(str).str.zfill(6)
        old["date"] = pd.to_datetime(old["date"], errors="coerce")
        if "shares" in old:
            old["shares"] = pd.to_numeric(old["shares"], errors="coerce")
        return old
    except Exception as e:
        raise RuntimeError(f"读取旧数据失败，未覆盖原文件：{e}")

def fetch_sse_day(day):
    ds = day.strftime("%Y%m%d")
    try:
        x = ak.fund_etf_scale_sse(date=ds)
        if x is None or x.empty:
            return pd.DataFrame(), False

        x["基金代码"] = x["基金代码"].astype(str).str.zfill(6)
        x = x[x["基金代码"].isin(SSE_CODES)].copy()
        if x.empty:
            return pd.DataFrame(), False

        x["date"] = pd.to_datetime(x["统计日期"], errors="coerce")
        x["shares"] = pd.to_numeric(x["基金份额"], errors="coerce")
        x["code"] = x["基金代码"]
        out = x[["date", "code", "shares"]].dropna()
        return out, False

    except Exception as e:
        print(f"SSE {ds} failed: {type(e).__name__}: {e}")
        return pd.DataFrame(), True

def fetch_szse_range(start, end):
    try:
        x = ak.fund_scale_daily_szse(
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            symbol="ETF",
        )
        if x is None or x.empty:
            print(f"SZSE {start:%Y%m%d}-{end:%Y%m%d}: no rows")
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
        print(f"SZSE range failed: {type(e).__name__}: {e}")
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
            print(f"Price {code}: no rows")
            return pd.DataFrame()

        x = x.rename(columns={
            "日期": "date",
            "收盘": "close",
            "涨跌幅": "pct_change",
            "成交额": "amount",
        })
        if "date" not in x.columns:
            print(f"Price {code}: date column missing")
            return pd.DataFrame()

        x["date"] = pd.to_datetime(x["date"], errors="coerce")
        for c in ["close", "pct_change", "amount"]:
            if c in x.columns:
                x[c] = pd.to_numeric(x[c], errors="coerce")

        keep = [
            c for c in ["date", "close", "pct_change", "amount"]
            if c in x.columns
        ]
        return x[keep].dropna(subset=["date"])

    except Exception as e:
        print(f"Price {code} failed: {type(e).__name__}: {e}")
        return pd.DataFrame()

def main():
    today = datetime.now().date()
    old = read_old()

    if not old.empty and {"date", "code", "shares"}.issubset(old.columns):
        old_shares = old.dropna(subset=["date", "code", "shares"])[
            ["date", "code", "shares"]
        ].copy()
        start = today - timedelta(days=14)
        print("Existing history found; refreshing recent 14 days.")
    else:
        old_shares = pd.DataFrame(columns=["date", "code", "shares"])
        start = today - timedelta(days=370)
        print("First run: attempting approximately one year of history.")

    new_parts = []

    # SSE 接口按日期查询。
    # 连续失败 5 次后停止请求该接口，避免反复连接失败。
    d = start
    consecutive_errors = 0
    sse_stopped = False

    while d <= today:
        if d.weekday() < 5:
            z, failed = fetch_sse_day(d)

            if failed:
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    print(
                        "SSE stopped after 5 consecutive request failures. "
                        "Continuing with other data sources."
                    )
                    sse_stopped = True
                    break
            else:
                consecutive_errors = 0
                if not z.empty:
                    new_parts.append(z)

            time.sleep(0.25)
        d += timedelta(days=1)

    if sse_stopped:
        print("WARNING: SSE history may be incomplete.")

    # SZSE 接口按区间查询，每段不超过约 6 个月。
    cursor = start
    while cursor <= today:
        chunk_end = min(cursor + timedelta(days=170), today)
        z = fetch_szse_range(cursor, chunk_end)
        if not z.empty:
            new_parts.append(z)
        cursor = chunk_end + timedelta(days=1)
        time.sleep(0.3)

    new_shares = (
        pd.concat(new_parts, ignore_index=True)
        if new_parts
        else pd.DataFrame(columns=["date", "code", "shares"])
    )

    shares = pd.concat(
        [old_shares, new_shares], ignore_index=True
    )
    if not shares.empty:
        shares["code"] = shares["code"].astype(str).str.zfill(6)
        shares["date"] = pd.to_datetime(shares["date"], errors="coerce")
        shares["shares"] = pd.to_numeric(shares["shares"], errors="coerce")
        shares = shares.dropna(subset=["date", "code", "shares"])
        shares = shares.drop_duplicates(
            ["date", "code"], keep="last"
        )

    if shares.empty:
        raise RuntimeError(
            "没有取得任何 ETF 份额数据。原 CSV 未覆盖；"
            "请检查公开数据接口和 Actions 日志。"
        )

    # 获取价格；价格和份额分开处理，不用价格变化推算份额。
    price_parts = []
    for code in CODES:
        code_rows = shares[shares["code"] == code]
        if not code_rows.empty:
            pstart = max(start, code_rows["date"].min().date())
        else:
            pstart = start

        p = fetch_prices(code, pstart, today)
        if not p.empty:
            p["code"] = code
            price_parts.append(p)
        time.sleep(0.3)

    prices = (
        pd.concat(price_parts, ignore_index=True)
        if price_parts
        else pd.DataFrame(
            columns=["date", "code", "close", "pct_change", "amount"]
        )
    )

    if not prices.empty:
        prices["code"] = prices["code"].astype(str).str.zfill(6)
        prices["date"] = pd.to_datetime(prices["date"], errors="coerce")
        prices = prices.drop_duplicates(["date", "code"], keep="last")

    result = shares.merge(prices, on=["date", "code"], how="left")

    # 保留旧文件里已有的价格字段，避免行情接口临时失败时丢失旧值。
    if not old.empty:
        old_cols = [
            c for c in ["date", "code", "shares", "close", "pct_change", "amount"]
            if c in old.columns
        ]
        old_use = old[old_cols].copy()

        if "close" not in old_use.columns:
            old_use["close"] = pd.NA
        if "pct_change" not in old_use.columns:
            old_use["pct_change"] = pd.NA
        if "amount" not in old_use.columns:
            old_use["amount"] = pd.NA

        result = pd.concat([old_use, result], ignore_index=True)

    result["code"] = result["code"].astype(str).str.zfill(6)
    result["date"] = pd.to_datetime(result["date"], errors="coerce")
    result["shares"] = pd.to_numeric(result["shares"], errors="coerce")
    result = result.dropna(subset=["date", "code", "shares"])
    result = result.sort_values(["code", "date"])
    result = result.drop_duplicates(["date", "code"], keep="last")

    # 仅在获得有效份额数据后写文件。
    result.to_csv(OUT, index=False, encoding="utf-8-sig")

    with open(STATUS, "w", encoding="utf-8") as f:
        f.write(f"updated_at={datetime.now().isoformat(timespec='seconds')}\n")
        f.write(f"rows={len(result)}\n")
        f.write(f"latest_date={result['date'].max()}\n")
        f.write(f"sse_stopped={sse_stopped}\n")

    print("\nData summary:")
    print(result.groupby("code")["date"].agg(["min", "max", "count"]))
    print("\nSaved", OUT, len(result), "rows")
    if sse_stopped:
        print("WARNING: SSE data may be incomplete; inspect the logs.")

if __name__ == "__main__":
    main()
