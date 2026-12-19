# 指数投资估值仪表盘（HTML 版）

现有 Muse space 的静态 HTML 版：前端只读同目录 `data.json`，
GitHub Actions 每天四次运行 `fetch_data.py` 抓取真实数据并提交更新：
**冬令时北京时间 05:01、12:00、17:00、22:00；美股夏令时（3 月第二个周日到
11 月第一个周日）全部提前一小时，为 04:01、11:00、16:00、21:00。**
GitHub cron 是 UTC 固定时间、无法自动夏令时，故 workflow 挂两套 cron，
运行时判断美东是否夏令时、只放行对应一套；手动触发不受限。

## 文件

| 文件 | 说明 |
|---|---|
| `index.html` | 单文件前端：黑白双主题（默认黑）、固定高度内部滚动、弹窗毛玻璃、悬停效果、回顶按钮、走势图缩放拖动 |
| `data.json` | 抓取结果，前端唯一数据源 |
| `fetch_data.py` | 抓取脚本，纯 Python 标准库，无需 pip 安装任何包 |
| `.github/workflows/update.yml` | 每天四次定时抓取并提交 data.json（夏令时自动提前一小时，两套 cron+运行时判断） |

## 本地预览

```bash
cd index-dashboard-html
python3 fetch_data.py          # 生成最新 data.json
python3 -m http.server 8000    # 然后浏览器打开 http://localhost:8000
```

注意：直接双击 `index.html`（file://）会被浏览器拦截读取 data.json，
必须通过 http 服务器或 GitHub Pages 打开。

## 部署到 GitHub Pages（尚未执行，等确认）

1. 把本目录内容放进目标仓库（例如大肥鱼网站仓库的子目录，或新建仓库）。
2. 仓库 Settings → Pages 开启发布；Settings → Actions → General →
   Workflow permissions 选 **Read and write permissions**（定时任务要提交 data.json）。
3. Actions 页手动运行一次「定时抓取仪表盘数据」验证，之后按每天四次自动跑。
4. 注意：GitHub 定时任务在仓库 60 天无活动后会被停用，手动运行一次可恢复；
   整点任务可能延迟几分钟，属正常现象。

## 数据源与口径

- 估值远期市盈率：Dollar Liquidity（须标注来源；其许可称估值序列仅站内展示，
  公开部署前请再确认授权，个人自用风险自担）
- CNN 恐慌贪婪：CNN 官方接口常被风控（418），自动兜底 WorldMonitor 转载值并标注
- 美股行情/关注标的 62 只：腾讯行情；VIX 用 Yahoo ^VIX
- 近一年走势 QQQ/SPY/DIA/VGT：Yahoo 日线周采样，起点=100
- QDII 场内溢价：腾讯场内价 ÷ 天天基金最新净值 − 1（同花顺无公开稳定接口）
- 场外申购额度：QDII额度日报归档逐只解析 + 天天基金核实纳指科技景顺份额；
  只留纯指数人民币份额，排除等权/T类投顾/美元份额；支付宝为代销口径，
  摩根代销 1 元、直销暂停按公告处理
- 新闻：金十快讯接口；**老虎新闻无公开接口，未抓取**，页面如实标注缺失
- 抓不到的数据一律标注缺失，绝不编造；失败原因写入 data.json 的 `errors` 字段

## 已知差异（相对 space）

- 场外额度只数以额度日报归档为准（实测 66 只），space 为 58 只；
  合计金额实测与 space 一致：支付宝 127 元/日、直销 695 元/日
- 恐慌贪婪兜底转载只有当前值，没有前收/一周前等历史
- 刷新按钮只重新读取 data.json，不实时抓取（抓取由定时任务完成）
