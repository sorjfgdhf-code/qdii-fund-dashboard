#!/usr/bin/env python3
"""指数投资估值仪表盘数据抓取（纯标准库，GitHub Actions 可直接运行）。

数据源（尽量沿用 space 已验证口径，抓不到如实标注、绝不编造）：
- 估值远期市盈率: Dollar Liquidity valuation 页
- CNN 恐慌贪婪: CNN dataviz 接口，失败时标注缺失
- 美股行情/关注标的: 腾讯行情 qt.gtimg.cn，VIX 用新浪 znb_VIX（Yahoo 兜底，Actions 出口 IP 上 Yahoo 易 429）
- 近一年走势: 腾讯 usfqkline 日线周采样（Yahoo 兜底）
- QDII 场内溢价: 腾讯f78 IOPV参考净值为主源（东财push2在Actions上全线502，作补抓）；勿用公布净值
- 场外申购额度: QDII额度日报归档页（anxinletech）逐只解析，过滤等权/T类/美元份额
- 新闻: 金十快讯接口；老虎无公开接口，如实标注缺失；基金公告取额度日报变动
输出: 同目录 data.json
"""
import html as _html, json, re, sys, time, urllib.parse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}

import threading
_GTIMG_SEM = threading.Semaphore(3)  # 腾讯接口并发过高会被拖慢，限 3 路
def get(url, headers=None, timeout=20, encoding="utf-8"):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    sem = _GTIMG_SEM if "gtimg.cn" in url else None
    if sem: sem.acquire()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode(encoding, "ignore")
    finally:
        if sem: sem.release()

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
    chunks = [symbols]  # 一次请求全部标的，比分片快数倍
    def _chunk(chunk):
        return get("https://qt.gtimg.cn/q=" + ",".join("us" + s for s in chunk), encoding="gbk")
    with ThreadPoolExecutor(len(chunks)) as ex:
        texts = list(ex.map(_chunk, chunks))
    for txt in texts:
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

def sina_vix():
    """新浪全球指数 VIX: 名称,现价,涨跌额,涨跌幅,,,日期,时间,昨收,..."""
    txt = get("https://hq.sinajs.cn/list=znb_VIX",
              headers={"Referer": "https://finance.sina.com.cn/"}, encoding="gbk")
    m = re.search(r'="([^"]+)"', txt)
    f = m.group(1).split(",")
    price, chg = float(f[1]), float(f[3])
    if price <= 0:
        raise ValueError("VIX 现价无效")
    return price, chg, f[6]

def fetch_watchlist(errors):
    codes = [c for _, _, c in WATCHLIST if c != "VIX"]
    quotes = safe(lambda: tencent_us(codes), "腾讯行情", errors) or {}
    # VIX: 新浪优先（Yahoo 在 GitHub Actions 出口 IP 上 429），Yahoo 兜底
    vix = safe(sina_vix, "新浪VIX", errors)
    if not vix:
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

TREND_SUFFIX = {"QQQ": ".OQ", "SPY": ".AM", "DIA": ".AM", "VGT": ".AM"}

def tencent_kline(code):
    """腾讯美股日线（前复权），周采样约 55 点（每 5 个交易日取一点，末点为最近收盘）。"""
    param = f"us{code}{TREND_SUFFIX[code]},day,,,400,qfq"
    d = json.loads(get(f"https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get?param={param}",
                       headers={"Referer": "https://gu.qq.com/"}))
    node = next(iter(d["data"].values()))
    rows = node.get("qfqday") or node.get("day") or []
    pts = [(r[0], float(r[2])) for r in rows if len(r) > 2 and float(r[2]) > 0]
    if len(pts) < 60:
        raise ValueError(f"腾讯日线仅 {len(pts)} 点")
    sampled = pts[-261::5]  # 约 52 周、53 点，基期约一年前
    if sampled[-1] != pts[-1]:
        sampled.append(pts[-1])
    return sampled[-54:]

def fetch_trend(errors):
    series = {}
    def _one(code):
        # 腾讯优先（Yahoo 在 GitHub Actions 出口 IP 上 429），Yahoo 兜底
        pts = safe(lambda c=code: tencent_kline(c), f"腾讯走势{code}", errors)
        if not pts:
            def _f(c=code):
                p, _ = yahoo_chart(c, "2y", "1wk")
                return p[-55:]
            pts = safe(_f, f"Yahoo走势{code}", errors)
        if pts:
            base = pts[0][1]
            return code, [{"date": d, "value": round(v / base * 100, 2), "close": round(v, 2)}
                          for d, v in pts]
        return code, None
    with ThreadPoolExecutor(4) as ex:
        for code, pts in ex.map(_one, ["QQQ", "SPY", "DIA", "VGT"]):
            if pts: series[code] = pts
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
        m = re.search(r"(?:" + pat + r")" + r"[^0-9]{0,40}?(\d+\.\d+)\s*×\s*([+\u2212-]?\s*\d+\.\d+)\s*(\d+\.\d+)\s*%\s*(\d+\.\d+)\s*×\s*(\d+)\s*%", text)
        if m:
            rows[name] = {"pe": float(m.group(1)),
                          "change": float(m.group(2).replace("\u2212", "-").replace(" ", "")),
                          "earnings_yield": float(m.group(3)),
                          "median": float(m.group(4)), "percentile": int(m.group(5))}
    m = re.search(r"(20\d\d-\d\d-\d\d)", text)
    return {"date": m.group(1) if m else None, "items": rows,
            "source": "Dollar Liquidity"}

def fetch_fear_greed(errors):
    def _cnn():
        d = json.loads(get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata",
                           headers={"Referer": "https://www.cnn.com/markets/fear-and-greed",
                                    "Origin": "https://www.cnn.com", "Accept": "application/json"}))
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
                "week_ago": round(fg["previous_1_week"]) if fg.get("previous_1_week") else ago(7),
                "month_ago": round(fg["previous_1_month"]) if fg.get("previous_1_month") else ago(30),
                "year_ago": round(fg["previous_1_year"]) if fg.get("previous_1_year") else ago(365),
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
 ("纳指","纳指100华泰柏瑞","513110","sh",False),("纳指","纳指100汇添富","159660","sz",False),
 ("纳指","纳指100富国","513870","sh",False),("纳指","纳指100招商","159659","sz",False),
 ("标普","标普500博时","513500","sh",False),("标普","标普500国泰","159612","sz",False),("标普","标普500华夏","159655","sz",False),
 ("标普","标普500南方","513650","sh",False),
 ("美国50","美国50易方达","513850","sh",True),("美国50","美国50汇添富","159577","sz",False),
 ("道指","道琼斯ETF鹏华","513400","sh",False),
 ("纳科","纳指科技景顺","159509","sz",False),
]

def fund_nav(code):
    txt = get(f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={code}&pageIndex=1&pageSize=1",
              headers={"Referer": "https://fundf10.eastmoney.com/"})
    d = json.loads(txt)["Data"]["LSJZList"][0]
    return float(d["DWJZ"]), d["FSRQ"]

def fetch_premium(errors):
    # 溢价口径与同花顺/东财一致: 场内价 / IOPV参考净值 - 1
    # 东财批量 ulist: f2现价(千分位) f3涨跌幅(百分位) f441 IOPV(四位小数) f402折价率
    # 82/91/99.push2 三节点竞速取最快完整结果; push2主域常502勿用
    # 逐只请求会被东财断连(2026-12-21 19:32 11只502), 只作批量失败后的补抓
    # 切勿用公布净值(QDII晚披露, 会系统性低估溢价)
    seen, funds = set(), []
    for f in PREMIUM_FUNDS:
        if f[2] not in seen:
            seen.add(f[2]); funds.append(f)
    by_code = {f[2]: f for f in funds}
    secids = ",".join(("1." if mk == "sh" else "0.") + c for _, _, c, mk, _ in funds)
    def batch(host):
        txt = get(f"https://{host}.eastmoney.com/api/qt/ulist.np/get?secids={secids}&fields=f2,f3,f12,f14,f441,f402",
                  headers={"Referer": "https://quote.eastmoney.com/"}, timeout=12)
        diff = json.loads(txt)["data"]["diff"]
        out = {}
        for d in diff:
            code = str(d.get("f12", ""))
            if code not in by_code: continue
            price, iopv = (d.get("f2") or 0) / 1000, float(d.get("f441") or 0)
            if price > 0 and iopv > 0:
                cat, name, _, mk, hold = by_code[code]
                out[code] = {"category": cat, "name": name, "code": code, "hold": hold,
                             "price": price, "change_pct": (d.get("f3") or 0) / 100,
                             "nav": iopv, "nav_date": None,
                             "premium": round((price / iopv - 1) * 100, 2)}
        return out
    got = {}
    # 腾讯为主源(f78=IOPV参考净值, 与东财口径一致): 东财 push2 在 Actions 出口 IP 上
    # 全线 502/断连(2026-12-24 实测 20/20 失败), 腾讯 qt.gtimg 批量一次拿全且稳定
    def tencent_batch():
        codes = ",".join(mk + c for _, _, c, mk, _ in funds)
        txt = get("https://qt.gtimg.cn/q=" + codes, encoding="gbk", timeout=30)
        out = {}
        for m in re.finditer(r'v_(?:sh|sz)(\d+)="([^"]*)"', txt):
            code = m.group(1)
            if code not in by_code: continue
            f = m.group(2).split("~")
            try:
                price, chg, iopv = float(f[3]), float(f[32]), float(f[78])
            except (ValueError, IndexError):
                continue
            if price > 0 and iopv > 0:
                cat, name, _, mk, hold = by_code[code]
                out[code] = {"category": cat, "name": name, "code": code, "hold": hold,
                             "price": price, "change_pct": chg, "nav": iopv, "nav_date": None,
                             "premium": round((price / iopv - 1) * 100, 2)}
        return out
    r = safe(tencent_batch, "腾讯溢价批量", errors)
    if r: got.update(r)
    if len(got) < len(funds):
        with ThreadPoolExecutor(max_workers=3) as ex:
            futs = [ex.submit(safe, lambda h=h: batch(h), f"东财批量{h}", errors) for h in ("82.push2", "91.push2", "99.push2")]
            for fut in futs:
                r = fut.result()
                if r:
                    for k, v in r.items(): got.setdefault(k, v)
                if len(got) == len(funds): break
    # 缺的逐只补抓(东财单只 f131 IOPV千分位)
    def em_one(f):
        cat, name, code, mk, hold = f
        secid = ("1." if mk == "sh" else "0.") + code
        last = None
        for host in ("82.push2", "91.push2", "99.push2"):
            try:
                txt = get(f"https://{host}.eastmoney.com/api/qt/stock/get?secid={secid}&fields=f43,f57,f59,f131,f170",
                          headers={"Referer": "https://quote.eastmoney.com/"}, timeout=12)
                d = json.loads(txt)["data"]
                price, iopv = d["f43"] / 1000, d["f131"] / 1000
                if price > 0 and iopv > 0:
                    return {"category": cat, "name": name, "code": code, "hold": hold,
                            "price": price, "change_pct": d["f170"] / 100,
                            "nav": iopv, "nav_date": None,
                            "premium": round((price / iopv - 1) * 100, 2)}
            except Exception as e:
                last = e
        raise last or ValueError("东财无IOPV")
    missing = [f for f in funds if f[2] not in got]
    if missing:
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(safe, lambda f=f: em_one(f), f"东财溢价{f[2]}", errors): f[2] for f in missing}
            for fut, code in futs.items():
                r = fut.result()
                if r: got[code] = r
    # 腾讯兜底(f78=IOPV), 只补仍缺的
    missing = [f for f in funds if f[2] not in got]
    if missing:
        codes = ",".join(mk + c for _, _, c, mk, _ in missing)
        prices = {}
        def _prices():
            txt = get("https://qt.gtimg.cn/q=" + codes, encoding="gbk", timeout=30)
            for m in re.finditer(r'v_(?:sh|sz)(\d+)=\"([^\"]*)\"', txt):
                f = m.group(2).split("~")
                try: prices[m.group(1)] = (float(f[3]), float(f[32]), float(f[78]))
                except (ValueError, IndexError): pass
        safe(_prices, "腾讯场内价兜底", errors)
        for cat, name, code, mk, hold in missing:
            p = prices.get(code)
            if p and p[2] > 0:
                got[code] = {"category": cat, "name": name, "code": code, "hold": hold,
                             "price": p[0], "change_pct": p[1], "nav": p[2], "nav_date": None,
                             "premium": round((p[0] / p[2] - 1) * 100, 2)}
    # 全部源都失败的标的沿用上一版 data.json 旧值并标 stale, 不整段变空
    if len(got) < len(funds):
        try:
            prev = {i["code"]: i for i in json.load(open("data.json"))["premium"]}
        except Exception:
            prev = {}
        for cat, name, code, mk, hold in funds:
            if code not in got and prev.get(code, {}).get("premium") is not None:
                got[code] = {**prev[code], "stale": True}
    return [got.get(code) or {"category": cat, "name": name, "code": code, "hold": hold,
            "price": None, "change_pct": None, "nav": None, "nav_date": None, "premium": None}
            for cat, name, code, mk, hold in funds]

# ---------- 场外申购额度（QDII额度日报归档） ----------
def fetch_limits(errors):
    today = datetime.now(CST).date()
    html, used_date = None, None
    for back in [1, 0, 2, 3, 4, 5, 6]:  # 日报通常为昨日，先试昨天省一次404等待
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
        if code.startswith(("159", "513")): continue  # 场内ETF不算场外申购额度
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
    def _js(sc):
        share, code = sc
        try:
            txt = get(f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={code}&pageIndex=1&pageSize=1",
                      headers={"Referer": "https://fundf10.eastmoney.com/"})
            st = json.loads(txt)["Data"]["LSJZList"][0].get("SGZT","")
            paused = "暂停" in st
            return {"category":"纳科","name":f"纳指科技景顺{share}","code":code,
                    "agency":0 if paused else None,"direct":0 if paused else None,
                    "paused":paused,"note":f"天天基金申购状态：{st}"}
        except Exception as e:
            errors.append(f"纳科{code}: {e}")
            return None
    with ThreadPoolExecutor(3) as ex:
        items.extend(x for x in ex.map(_js, [("A","017091"),("C","017093"),("E","019118")]) if x)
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
                              "ts": it.get("time", ""), "title": content[:300],
                              "url": f"https://flash.jin10.com/detail/{it.get('id','')}"})

    def _tiger():
        # 老虎无公开列表接口：Google News 搜索聚合 itiger.com，标注搜索日期
        q = urllib.parse.quote("site:itiger.com 美股盘前")
        txt = None
        for attempt in range(3):
            try:
                txt = get(f"https://news.google.com/rss/search?q={q}&hl=zh-CN&gl=CN&ceid=CN:zh-Hans")
                break
            except Exception:
                if attempt == 2: raise
                time.sleep(1 + attempt)
        today = datetime.now(CST).strftime("%m-%d")
        seen = set()
        for it in re.findall(r"<item>(.*?)</item>", txt, re.S):
            tm = re.search(r"<title>(.*?)</title>", it, re.S)
            lm = re.search(r"<link>(.*?)</link>", it, re.S)
            dm = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
            ts = ""
            if dm:
                try:
                    from email.utils import parsedate_to_datetime
                    ts = parsedate_to_datetime(dm.group(1)).astimezone(CST).strftime("%Y-%m-%d %H:%M")
                except Exception:
                    pass
            if not tm: continue
            title = _html.unescape(re.sub(r"<[^>]+>", "", tm.group(1))).strip()
            title = re.sub(r"\s*-\s*(老虎证券\s*-\s*)?Tiger Brokers$", "", title)
            if title in seen or len(title) < 6: continue
            seen.add(title)
            items.append({"source": "老虎", "time": f"搜索于 {today}", "ts": ts, "title": title,
                          "url": _html.unescape(lm.group(1)) if lm else "https://www.itiger.com/hans/news"})
            if len(seen) >= 8: break
        if not seen: raise ValueError("搜索聚合无条目")

    def _announcements():
        # 天天基金公告接口：代表性 QDII 基金最新申购限额相关公告
        codes = ["019172", "017641", "000834", "539001", "021000", "021778", "270042", "160213"]
        found, seen = [], set()
        def _code(code):
            try:
                d = json.loads(get(f"https://api.fund.eastmoney.com/f10/JJGG?fundcode={code}&pageIndex=1&pageSize=20&type=0",
                                   headers={"Referer": "https://fundf10.eastmoney.com/"}))
                out = []
                cutoff = (datetime.now(CST) - timedelta(days=45)).strftime("%Y-%m-%d")
                for a in d.get("Data") or []:
                    title = a.get("TITLE", "")
                    date = a.get("PUBLISHDATEDesc", "")
                    if date < cutoff:  # 只留近期公告
                        continue
                    if any(k in title for k in ["费率优惠", "网上交易", "APP", "温馨提示", "认购费", "节假日"]):
                        continue
                    if not any(k in title for k in ["申购", "定投", "转换转入"]):
                        continue
                    if not any(k in title for k in ["限额", "限制", "大额", "暂停申购", "恢复申购", "金额"]):
                        continue
                    out.append({"source": "基金公告", "time": date[5:], "ts": date,
                                "title": title,
                                "url": f"https://fundf10.eastmoney.com/jjgg_{code}.html"})
                return out
            except Exception as e:
                errors.append(f"基金公告{code}: {e}")
            return None
        with ThreadPoolExecutor(len(codes)) as ex:
            for lst in ex.map(_code, codes):
                for item in lst or []:
                    if item["title"] not in seen:
                        seen.add(item["title"]); found.append(item)
        found.sort(key=lambda x: x["ts"], reverse=True)
        items.extend(found[:8])
        if not found: raise ValueError("公告接口无条目")
    with ThreadPoolExecutor(3) as ex:
        list(ex.map(lambda f: safe(f[0], f[1], errors),
                    [(_jin10, "金十快讯"), (_tiger, "老虎新闻搜索聚合"), (_announcements, "基金公告")]))
    items.sort(key=lambda x: x.get("ts", ""), reverse=True)  # 时间倒序，越新鲜越靠前
    return items

def main():
    errors = []
    now = datetime.now(CST)
    with ThreadPoolExecutor(7) as ex:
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
