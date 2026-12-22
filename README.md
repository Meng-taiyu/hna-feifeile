# hna-feifeile · 海航飞飞乐票源查询与统计

查海航「飞飞乐 / 随心飞」（666 / 2666 / 66666 / 长龙499）的**航线票源**。
解决「查询工具只能城市到城市」的问题：**省→市、省→省、模糊别名、拼音全拼/首字母** 一条命令查全部有航线的航班，并出统计。

数据全部来自公开航线底表（**离线可查，不需要抓包、不需要登录票据**）：

- 上游：[Blackxool/HNA666-flight-map](https://github.com/Blackxool/HNA666-flight-map)（飞友候机厅Avia 整理，随航季更新，本库快照 v1221）
- 实时余票/价格接口（`app.hnair.com/ticket/lfs/ffl/airLowFareSearch`）见文末「实时查票（未接）」

## 安装

```bash
pip3 install pypinyin   # 唯一依赖，拼音模糊匹配用
```

## 更新数据（航季换季或上游更新后）

```bash
python3 update_data.py --fetch    # 从 GitHub 拉（内置 ghfast/gh-proxy 镜像回退）
# 或手动下载 fm.html 放进 data/ 后：python3 update_data.py
```

## 查询

```bash
python3 fff.py 广东→北京             # 省→市：省内所有通航城市 × 该市
python3 fff.py 广州→云南             # 市→省
python3 fff.py 广东→云南             # 省→省
python3 fff.py 潮汕→北京             # 机场别名（潮汕=揭阳）
python3 fff.py banna→北京            # 拼音全拼/首字母（ban'na → 西双版纳）
python3 fff.py gd→bj                 # 省拼音首字母也行
python3 fff.py 广东→北京 --date 2027-01-10     # 只要这天可飞的
python3 fff.py 广东→北京 --product 666 --direct
python3 fff.py 广东→北京 --csv out.csv         # 导出 Excel 可开的 CSV
```

说明：

- 航线底表口径是**可售 span**：经停航班 A→B→C 会拆成 A→B、B→C，以及（若可售）A→C 全程段，类型列标注「直飞/经停/段1-2」。
- `班期` 列＝该 span 在可售窗口内每周几可飞；666/2666 已自动扣除春运等黑出日期（当前黑出：2027-01-22 ~ 03-02，所以 1/22 后只有 66666/499 可飞）。
- 可售窗口＝上游底表当前覆盖范围（滚动约 70 天，本快照 2026-12-22 ~ 2027-03-01）。

## 统计

```bash
python3 stats.py                # 全国概览：每省通航城市数 / 航线段数
python3 stats.py 广东           # 省详情：每城市出港/进港航线 + 主要目的地
python3 stats.py 广州           # 市详情：全部目的地 + 出港航班明细
python3 stats.py --top          # 全国 Top30 航线（按航班数）
python3 stats.py --snapshot     # 写 snapshots/快照并与上次对比（新增/消失/变化航线）
```

做趋势统计：定期（如每天/每周）跑一次 `--snapshot`，快照按日期落盘，自动输出与上一次的新增/停飞航线对比。

## 文件

| 文件 | 作用 |
|---|---|
| `update_data.py` | fm.html → 解码出 `data/flights_norm.json`（6824 航班 / 10009 可售 span）＋ `data/airports_full.json`（198 机场＋省份归属） |
| `hna_geo.py` | 城市→省表（198 城手工核对）＋别名/拼音索引 |
| `fff.py` | 查询 CLI |
| `stats.py` | 统计＋快照 |
| `data/fm.html` | 上游原始页面（内嵌 gzip+base64 底表） |
| `snapshots/` | 日期快照（趋势对比） |

## 实时查票（未接，票源底表 ≠ 当天余票）

底表回答「**哪些航线哪些天有票**」；某天**剩几张**/价格要打官方实时接口
`POST https://app.hnair.com/ticket/lfs/ffl/airLowFareSearch`，需登录态票据（token/cookie，抓包获取）。

要接的话：手机/电脑浏览器开 `m.hnair.com` 查一次飞飞乐航线 → F12 → 该请求右键 Copy as cURL → 存成 `data/curl.txt`，
我可以照 [shrekcg/hnair-fare-hawk](https://github.com/shrekcg/hnair-fare-hawk) 的 fetcher（30 秒频控防风控）加一个 `live.py` 批量查余票。

## 交互地图（推荐入口）

```bash
python3 build_web.py      # 数据更新后重建
# 打开 web/index.html —— 双击即可，全离线单文件（约 330KB）
```

- 深色主题中国地图，省份可点（弹出「设为出发/到达」），机场点可点
- 左侧搜索框支持 省/市/别名/拼音全拼/拼音首字母（如 `banna`、`gd`、`潮汕`）
- 产品开关（666/2666/66666/499，按品牌配色）、日期筛选、直飞筛选
- 航线弧线按产品着色，悬停看班次数，点击按该航线筛选
- 结果列表按出发城市分组，悬停行 → 地图高亮对应弧线
- 底部统计条：命中段数/城市对数 + Top5 城市对柱状
- 滚轮缩放、拖动平移；手机浏览器可用（面板可折叠）
