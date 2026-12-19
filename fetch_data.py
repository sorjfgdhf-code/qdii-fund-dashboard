#!/usr/bin/env python3
"""指数投资估值仪表盘数据抓取（纯标准库，GitHub Actions 可直接运行）。

数据源（尽量沿用 space 已验证口径，抓不到如实标注、绝不编造）：
- 估值远期市盈率: Dollar Liquidity valuation 页
- CNN 恐慌贪婪: CNN dataviz 接口，失败时标注缺失
- 美股行情/关注标的: 腾讯行情 qt.gtimg.cn，VIX 用 Yahoo ^VIX 兜底
- 近一年走势: Yahoo chart 日线周采样
- QDII 场内溢价: 腾讯场内价 + 天天基金净值（同花顺无公开稳定接口，口径一致：价/净值-1）
- 场外申购额度: QDII额度日报归档页（anxinletech）逐只解析，过滤等权/T类/美元份额
- 新闻: 金十快讯接口；老虎无公开接口，如实标注缺失；基金公告取额度日报变动
输出: 同目录 data.json
"""
import json, re, sys, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}

def get(url, headers=None, timeout=20, encoding="utf-8"):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(encoding, "ignore")

def safe(fn, label, errors):
    try:
        return fn()
    except Exception as e:
        errors.append(f"{label}: {type(e).__name__} {e}")
        return None

# ---------- 关注标的 62 只（中文名上、代码下） ----------
WATCHLIST = [
 ("ETF","纳指100ETF","QQQ"),("ETF","标普500ETF","SPY"),("ETF","道琼斯ETF","DIA"),
 ("ETF","半导体ETF","SMH"),("ETF","内存ETF","DRAM"),("ETF","信息科技ETF","VGT"),
 ("ETF","软件ETF","IGV"),("ETF","原油ETF","USO"),("ETF","波动率指数","VIX"),
 ("ETF","黄金ETF","GLD"),("ETF","比特币ETF","IBIT"),("ETF","红利ETF","SCHD"),
 ("ETF","小盘股ETF","IWM"),("ETF","生物科技ETF","XBI"),
 ("个股","苹果","AAPL"),("个股","英伟达","NVDA"),("个股","微软","MSFT"),
 ("个股","谷歌","GOOG"),("个股","Anthropic","ANT"),("个股","SpaceX","SPCX"),
 ("个股","特斯拉","TSLA"),("个股","美光","MU"),("个股","亚马逊","AMZN"),
 ("个股","Meta","META"),("个股","AMD","AMD"),("个股","博通","AVGO"),
 ("个股","英特尔","INTC"),("个股","台积电","TSM"),("个股","高通","QCOM"),
 ("个股","闪迪","SNDK"),("个股","SK海力士","SKHY"),("个股","甲骨文","ORCL"),
 ("个股","阿斯麦","ASML"),("个股","Arm","ARM"),("个股","Palantir","PLTR"),
 ("个股","Bloom Energy","BE"),("个股","CoreWeave","CRWV"),("个股","Salesforce","CRM"),
 ("个股","奈飞","NFLX"),("个股","Spotify","SPOT"),("个股","联合健康","UNH"),
 ("个股","礼来","LLY"),("个股","诺和诺德","NVO"),("个股","安进","AMGN"),
 ("个股","再生元","REGN"),("个股","赛诺菲","SNY"),("个股","Moderna","MRNA"),
 ("个股","IQVIA","IQV"),("个股","高盛","GS"),("个股","摩根大通","JPM"),
 ("个股","Circle","CRCL"),("个股","可口可乐","KO"),("个股","麦当劳","MCD"),
 ("个股","好市多","COST"),("个股","沃尔玛","WMT"),("个股","拼多多","PDD"),
 ("个股","阿里巴巴","BABA"),("个股","理想汽车","LI"),("个股","小鹏汽车","XPEV"),
 ("个股","法拉利","RACE"),("个股","丰田","TM"),("个股","皇家加勒比","RCL"),
]

def tencent_us(symbols):
    """腾讯美股行情，返回 {code:(price, change_pct, date)}"""
    out = {}
    for i in range(0, len(symbols), 25):
        chunk = symbols[i:i+25]
        txt = get("https://qt.gtimg.cn/q=" + ",".join("us" + s for s in chunk), encoding="gbk")
        for m in re.finditer(r'v_us([A-Z.]+)="([^"]*)"', txt):
            f = m.group(2).split("~")
            try:
                price, chg = float(f[3]), float(f[32])
                date = f[30][:10] if len(f) > 30 else ""
                if price > 0:
                    out[m.group(1)] = (price, chg, date)
            except (ValueError, IndexError):
                pass
    return out

def yahoo_chart(symbol, range_="1y", interval="1wk"):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={range_}&interval={interval}"
    d = json.loads(get(url))
    r = d["chart"]["result"][0]
    ts, closes = r["timestamp"], r["indicators"]["quote"][0]["close"]
    pts = [(datetime.fromtimestamp(t, CST).strftime("%Y-%m-%d"), c)
           for t, c in zip(ts, closes) if c]
    meta = r.get("meta", {})
    return pts, meta

def fetch_watchlist(errors):
    codes = [c for _, _, c in WATCHLIST if c != "VIX"]
    quotes = safe(lambda: tencent_us(codes), "腾讯行情", errors) or {}
    # VIX: Yahoo ^VIX
    vix = None
    def _vix():
        pts, meta = yahoo_chart("%5EVIX", "5d", "1d")
        price = meta.get("regularMarketPrice") or pts[-1][1]
        prev = pts[-2][1] if len(pts) > 1 else price
        return price, (price / prev - 1) * 100, pts[-1][0]
    vix = safe(_vix, "Yahoo VIX", errors)
    items = []
    for group, name, code in WATCHLIST:
        q = vix if code == "VIX" else quotes.get(code)
        items.append({"group": group, "name": name, "code": code,
                      "price": round(q[0], 2) if q else None,
                      "change_pct": round(q[1], 2) if q else None,
                      "date": q[2] if q else None})
    return items

def fetch_trend(errors):
    series = {}
    for code in ["QQQ", "SPY", "DIA", "VGT"]:
        def _f(c=code):
            pts, _ = yahoo_chart(c, "2y", "1wk")
            return pts[-55:]
        pts = safe(_f, f"Yahoo走势{code}", errors)
        if pts:
            base = pts[0][1]
            series[code] = [{"date": d, "value": round(v / base * 100, 2), "close": round(v, 2)}
                            for d, v in pts]
    return series

def fetch_valuation(errors):
    html = get("https://dollarliquidity.com/en/valuation")
    # 表格行: Index | Forward P/E | Change | Earnings yield | 5y median | 5y percentile
    rows = {}
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    pats = {"纳指100": r"Nasdaq-100", "标普500": r"S(?:&amp;|&)P 500",
            "半导体": r"Semiconductors?", "信息科技": r"Info Tech|Information Technology"}
    for name, pat in pats.items():
        m = re.search(r"(?:" + pat + r")" + r"[^0-9]{0,40}?(\d+\.\d+)\s*×\s*[+−-]?\s*\d+\.\d+\s*\d+\.\d+\s*%\s*(\d+\.\d+)\s*×\s*(\d+)\s*%", text)
        if m:
            rows[name] = {"pe": float(m.group(1)), "median": float(m.group(2)),
                          "percentile": int(m.group(3))}
    m = re.search(r"(20\d\d-\d\d-\d\d)", text)
    return {"date": m.group(1) if m else None, "items": rows,
            "source": "Dollar Liquidity"}

def fetch_fear_greed(errors):
    def _cnn():
        d = json.loads(get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata",
                           headers={"Referer": "https://www.cnn.com/markets/fear-and-greed"}))
        fg = d["fear_and_greed"]
        hist = d.get("fear_and_greed_historical", {}).get("data", [])
        def ago(days):
            if not hist: return None
            target = hist[-1]["x"] - days * 86400_000
            best = min(hist, key=lambda p: abs(p["x"] - target))
            return round(best["y"])
        return {"value": round(fg["score"]), "rating": fg.get("rating", ""),
                "date": fg.get("timestamp", "")[:10],
                "previous_close": round(fg["previous_close"]) if fg.get("previous_close") else None,
                "week_ago": ago(7), "month_ago": ago(30), "year_ago": ago(365),
                "source": "CNN"}
    r = safe(_cnn, "CNN恐慌贪婪", errors)
    if r: return r
    def _fallback():
        html = get("https://www.worldmonitor.app/tools/fear-and-greed-index/")
        text = re.sub(r"<[^>]+>", " ", html)
        m = re.search(r"CNN.s Fear & Greed Index reads ([\d.]+)", text)
        d = re.search(r"As of ([A-Z][a-z]{2} \d+, 20\d\d)", text)
        if not m: raise ValueError("转载页未解析到数值")
        return {"value": round(float(m.group(1))), "rating": "", "date": d.group(1) if d else "",
                "previous_close": None, "week_ago": None, "month_ago": None, "year_ago": None,
                "source": "CNN经WorldMonitor转载"}
    return safe(_fallback, "恐慌贪婪转载兜底", errors)

# ---------- QDII 场内溢价 ----------
PREMIUM_FUNDS = [  # (分类, 显示名, 代码, 市场前缀, 是否持有)
 ("纳指","纳指100博时","513390","sh",True),("纳指","纳指100大成","159513","sz",False),
 ("纳指","纳指100华夏","513300","sh",False),("纳指","纳指100华安","159632","sz",False),
 ("纳指","纳指100易方达","159696","sz",False),("纳指","纳指100国泰","513100","sh",False),
 ("纳指","纳指100广发","159941","sz",False),("纳指","纳指100嘉实","159501","sz",False),
 ("标普","标普500博时","513500","sh",False),("标普","标普500华夏","159612","sz",False),
 ("标普","标普500南方","513650","sh",False),
 ("美国50","美国50易方达","513850","sh",True),
 ("道指","道指鹏华","513400","sh",False),
 ("纳科","纳指科技景顺","159509","sz",False),("纳科","纳指科技华安","159509","sz",False),
]

def fund_nav(code):
    txt = get(f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={code}&pageIndex=1&pageSize=1",
              headers={"Referer": "https://fundf10.eastmoney.com/"})
    d = json.loads(txt)["Data"]["LSJZList"][0]
    return float(d["DWJZ"]), d["FSRQ"]

def fetch_premium(errors):
    # 去重（同代码只保留首个）
    seen, funds = set(), []
    for f in PREMIUM_FUNDS:
        if f[2] not in seen:
            seen.add(f[2]); funds.append(f)
    codes = ",".join(mk + c for _, _, c, mk, _ in funds)
    prices = {}
    def _prices():
        txt = get("https://qt.gtimg.cn/q=" + codes, encoding="gbk")
        for m in re.finditer(r'v_(?:sh|sz)(\d+)="([^"]*)"', txt):
            f = m.group(2).split("~")
            try: prices[m.group(1)] = (float(f[3]), float(f[32]))
            except (ValueError, IndexError): pass
    safe(_prices, "腾讯场内价", errors)
    items = []
    def one(f):
        cat, name, code, mk, hold = f
        nav = safe(lambda: fund_nav(code), f"净值{code}", errors)
        p = prices.get(code)
        premium = round((p[0] / nav[0] - 1) * 100, 2) if p and nav else None
        return {"category": cat, "name": name, "code": code, "hold": hold,
                "price": p[0] if p else None, "change_pct": p[1] if p else None,
                "nav": nav[0] if nav else None, "nav_date": nav[1] if nav else None,
                "premium": premium}
    with ThreadPoolExecutor(8) as ex:
        items = list(ex.map(one, funds))
    return items

# ---------- 场外申购额度（QDII额度日报归档） ----------
def fetch_limits(errors):
    today = datetime.now(CST).date()
    html, used_date = None, None
    for back in range(0, 7):
        d = today - timedelta(days=back)
        try:
            html = get(f"https://anxinletech.com/qdii/{d.isoformat()}.html", timeout=15)
            used_date = d.isoformat(); break
        except Exception:
            continue
    if not html:
        errors.append("QDII额度日报: 近7天归档页均抓不到")
        return {"date": None, "items": []}
    items = []
    # 表格行解析：基金名（代码）| 状态 | 限额 | 渠道说明
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S)
    for row in rows:
        cells = [re.sub(r"<[^>]+>", " ", c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
        cells = [re.sub(r"\s+", " ", c).strip() for c in cells]
        if len(cells) < 3: continue
        m = re.search(r"(.+?)（(\d{6})）", cells[0])
        if not m: continue
        fullname, code = m.group(1).strip(), m.group(2)
        # 只留纯指数人民币份额：纳指100/标普500/纳斯达克科技，排除等权/T类/美元
        if any(x in fullname for x in ["等权", "美元", "T（", ")T", "T人民币"]): continue
        if re.search(r"[（(]QDII[^）)]*[）)]\s*T\b", fullname): continue
        if "纳斯达克100" in fullname or "纳指100" in fullname: cat, idx = "纳指", "纳指100"
        elif "标普500" in fullname: cat, idx = "标普", "标普500"
        elif "纳斯达克科技" in fullname or "纳指科技" in fullname: cat, idx = "纳科", "纳指科技"
        else: continue
        limit_txt = " ".join(cells[1:4])
        paused = "暂停" in cells[1]
        agency = direct = None
        ma = re.search(r"代销\s*([\d,]+)\s*元", limit_txt)
        md = re.search(r"直销\s*([\d,]+)\s*元", limit_txt)
        if ma: agency = int(ma.group(1).replace(",", ""))
        if md: direct = int(md.group(1).replace(",", ""))
        if agency is None and direct is None and not paused:
            m1 = re.search(r"([\d,]+)\s*元", limit_txt)
            if m1: agency = direct = int(m1.group(1).replace(",", ""))  # 公告未区分渠道按同额
        if paused: agency = direct = 0
        if code in ("017641", "019172"): direct = 0  # 摩根公告：代销1元、直销暂停
        # 显示名：指数+公司+A/C/I/F
        company = re.sub(r"(纳斯达克100|纳指100|标普500|纳斯达克科技|纳指科技).*", "", fullname)
        company = re.sub(r"(指数|ETF|联接|发起式|发起|\(QDII.*|（QDII.*)", "", company).strip()
        share = ""
        ms = re.search(r"([ACIF])\s*(人民币)?\s*$", fullname)
        if ms: share = ms.group(1)
        items.append({"category": cat, "name": f"{idx}{company}{share}", "code": code,
                      "agency": agency, "direct": direct, "paused": paused,
                      "note": cells[3] if len(cells) > 3 else ""})
    for share, code in [("A","017091"),("C","017093"),("E","019118")]:
        try:
            txt = get(f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={code}&pageIndex=1&pageSize=1",
                      headers={"Referer": "https://fundf10.eastmoney.com/"})
            st = json.loads(txt)["Data"]["LSJZList"][0].get("SGZT","")
            paused = "暂停" in st
            items.append({"category":"纳科","name":f"纳指科技景顺{share}","code":code,
                          "agency":0 if paused else None,"direct":0 if paused else None,
                          "paused":paused,"note":f"天天基金申购状态：{st}"})
        except Exception as e:
            errors.append(f"纳科{code}: {e}")
    # 去重
    seen, uniq = set(), []
    for it in items:
        if it["code"] not in seen:
            seen.add(it["code"]); uniq.append(it)
    return {"date": used_date, "items": uniq}

def fetch_news(errors):
    items = []
    def _jin10():
        txt = get("https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1",
                  headers={"x-app-id": "bVBF4FyRTn5NJF5n", "x-version": "1.0.0"})
        d = json.loads(txt)
        for it in d.get("data", [])[:15]:
            content = re.sub(r"<[^>]+>", "", it.get("data", {}).get("content", "")).strip()
            if content:
                items.append({"source": "金十", "time": it.get("time", "")[5:16],
                              "title": content[:200], "url": "https://www.jin10.com/"})
    safe(_jin10, "金十快讯", errors)
    errors.append("老虎新闻: 无公开接口，未抓取（如实标注）")
    return items

def main():
    errors = []
    now = datetime.now(CST)
    with ThreadPoolExecutor(6) as ex:
        futs = {
            "valuation": ex.submit(safe, lambda: fetch_valuation(errors), "估值", errors),
            "fear_greed": ex.submit(fetch_fear_greed, errors),
            "watchlist": ex.submit(fetch_watchlist, errors),
            "trend": ex.submit(fetch_trend, errors),
            "premium": ex.submit(fetch_premium, errors),
            "limits": ex.submit(fetch_limits, errors),
            "news": ex.submit(fetch_news, errors),
        }
        data = {k: f.result() for k, f in futs.items()}
    limits = data.get("limits") or {"items": []}
    totals = {"agency": sum(i["agency"] or 0 for i in limits["items"]),
              "direct": sum(i["direct"] or 0 for i in limits["items"])}
    out = {"updated_at": now.strftime("%Y-%m-%d %H:%M"), "errors": errors,
           "limits_totals": totals, **data}
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"data.json 已生成 {out['updated_at']}")
    print(f"关注 {sum(1 for i in data['watchlist'] if i['price'])}/62 有数据；"
          f"溢价 {sum(1 for i in data['premium'] if i['premium'] is not None)}/{len(data['premium'])}；"
          f"额度 {len(limits['items'])} 只 合计支付宝{totals['agency']}/直销{totals['direct']}；"
          f"新闻 {len(data['news'])} 条；走势 {list(data['trend'])}")
    for e in errors: print("缺失/警告:", e)

if __name__ == "__main__":
    main()
