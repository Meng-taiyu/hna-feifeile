# 鹿途 · 航线查询与统计

网页交互地图「**鹿途**」（`/usr/bin/python3 build_web.py` 生成，见文末）。

商业化规划与项目工作板块见[商业化工作台](docs/commercialization/README.md)，文档索引见[docs/README.md](docs/README.md)。

查「鹿途」覆盖的 666 / 2666 / 66666 / 499 档**航线票源**（公开渠道整理，非官方工具）。
解决「查询工具只能城市到城市」的问题：**省→市、省→省、模糊别名、拼音全拼/首字母** 一条命令查全部有航线的航班，并出统计。

数据全部来自公开航线底表（**离线可查，不需要抓包、不需要登录票据**）：

- 上游：[Blackxool/HNA666-flight-map](https://github.com/Blackxool/HNA666-flight-map)（飞友候机厅Avia 整理，随航季更新，本库快照 v1221）
- 实时余票/价格接口（`app.hnair.com/ticket/lfs/ffl/airLowFareSearch`）见文末「实时查票（未接）」

## 安装

```bash
pip3 install -r requirements.txt   # pypinyin（拼音模糊匹配）/ requests（实时接口）/ pycryptodome（%hna% 加解密）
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
| `src/ffl/` | Python 应用实现；根目录同名 `.py` 文件是兼容命令入口 |
| `scripts/` | 定时和一次性自动化脚本 |
| `update_data.py` | fm.html → 解码出 `data/flights_norm.json`（6824 航班 / 10009 可售 span）＋ `data/airports_full.json`（198 机场＋省份归属） |
| `hna_geo.py` | 城市→省表（198 城手工核对）＋别名/拼音索引 |
| `fff.py` | 查询 CLI |
| `stats.py` | 统计＋快照 |
| `build_web.py` | 生成自包含交互地图 `web/index.html` |
| `live.py` | 实时余票查询 CLI（按产品档位 666/2666/… 分列） |
| `server.py` | 本机服务：网页实时查票 API（只绑 127.0.0.1） |
| `data/fm.html` | 上游原始页面（内嵌 gzip+base64 底表） |
| `snapshots/` | 日期快照（趋势对比） |

目录约定和入口兼容说明见[项目目录结构](docs/project-structure.md)。

## 实时查票（已接 · 票源底表 ≠ 当天余票）

底表回答「哪些航线哪些天有票」；**当天剩几张/价格**走官方实时接口（30 秒频控防风控），
结果**按产品档位分列**：666 / 2666 / 66666 / 499 / 普通各自独立的余票与价格。

```bash
python3 live.py --check                     # 验证取数通道（查一对，顺带打印档位识别结果）
python3 live.py 广东→云南 --date 2027-01-28 # 输出如：666 余8 ¥666 ｜ 2666 余3 ¥2666
python3 live.py 广州→bj --fare both         # plus（会员专享）+ normal（普通票价）两档都查
python3 live.py 广东→云南 --product 666,2666 --snapshot   # 只看这两档 + 快照对比
python3 server.py                           # 网页版：地图页「查余票」按钮（127.0.0.1:8000）
```

- 档位识别：PLUS 专享端点 `ffl/airLowFareSearch` 返回的 `fareFamilyName` 带「666/2666 会员专享」标识
- 取数通道：**免登录优先**——不依赖本人账号（2026-12-24 实测，666 / 2666 两档与登录态结果逐项一致）；
  匿名被拒时自动用本人登录票据补一次（保底），恢复后切回。`--ticket auto|anon|captured` 可切换
- 登录票据 `data/curl.txt` 是可选的（仅保底和下单链路用）：报「登录票据失效」时重新抓包覆盖；
  ⚠️ 含登录凭证，已在 .gitignore，切勿提交或外传
- CSV/快照分档位列：`余666 价666 余2666 价2666 …`，快照自动与上次对比新增/消失/变化
- 接口实现参考 [shrekcg/hnair-fare-hawk](https://github.com/shrekcg/hnair-fare-hawk)（MIT）

### 手机流量 / 任何网络：定时快照自动上官网

服务器每 30 分钟（systemd user timer `ffl-snapshot.timer`）自动抓取 `data/watchlist.txt` 里的航线
（每行一条，支持省/市/拼音/别名；每天查「明天」；行尾 `|666,2666` 可限定档位），
结果推送到 GitHub Pages——**手机流量直接开在线网站就能看最近一次的实时余票快照**（标注抓取时间），
无需连接服务器后端。在线网站点「查余票」连不上后端时，会展示与当前筛选匹配的定时快照（匹配不到会明确说明，不拿无关航线冒充结果）。
手动触发：`python3 scripts/live_snapshot.py`。

## 交互地图「鹿途」（推荐入口）

**在线地址（手机流量可看，含定时实时快照）**：

| 入口 | 说明 |
|---|---|
| https://meng-taiyu.github.io/hna-feifeile/ | 官方入口（GitHub Pages，自动部署） |
| https://testingcf.jsdelivr.net/gh/Meng-taiyu/hna-feifeile@master/web/index.html | 国内镜像 ① |
| https://gcore.jsdelivr.net/gh/Meng-taiyu/hna-feifeile@master/web/index.html | 国内镜像 ② |
| https://cdn.jsdelivr.net/gh/Meng-taiyu/hna-feifeile@master/web/index.html | 国内镜像 ③ |

> github.io 在部分运营商网络可达性差；打不开就按顺序换上面三个 jsDelivr 镜像
>（同一份文件，CDN 缓存会导致实时快照数据最长滞后约半天，页面有标注抓取时间）。
> 实时「按需查询」仍需 `server.py` 后端，见上文实时查票一节。

```bash
/usr/bin/python3 build_web.py      # 数据更新后重建（务必用系统 python：miniconda 的 python3 没装 pypinyin，会静默丢拼音索引）
# 打开 web/index.html —— 双击即可，全离线单文件（约 420KB，无内嵌字体）
python3 scripts/web_ui_check.py    # 前端回归自检：7 种设备 × 深/浅主题，查 JS 报错/横向溢出/字号/触控热区/拼音索引
```

- 全站使用**系统无衬线字体栈**（PingFang SC / HarmonyOS Sans SC / MiSans / Noto Sans CJK SC / Microsoft YaHei），
  不内嵌字体文件；图标为**内联 SVG**（24 视图框、统一线重，离线可用，不再依赖 emoji/符号字形）

- 深空主题全屏中国地图：省份按通航机场数着色（可点，弹出「设为出发/到达」），机场点可点、选中带脉冲光环
- 左侧悬浮玻璃面板：搜索框支持 省/市/别名/拼音全拼/拼音首字母（如 `banna`、`gd`、`潮汕`），↑↓ 键盘选择
- 档位 chips（666/2666/66666/499）、日期筛选（含 今天/明天/周六 快捷）、直飞开关
- 航线弧线按主导产品着色、粗细=可售段数；选中航线流光虚线 + 飞行小飞机；悬停/列表行联动高亮
- KPI 数字滚动（航班/可售航段/机场/可售天数），结果列表按出发城市分组，底部热门航线条形图
- URL 参数直达视图，方便收藏分享：`?q=广东>云南&date=2027-01-10&prods=666,499&direct=1`
- 滚轮/双击/按钮缩放、拖动平移、双指捏合
- 手机 / 平板 / 电脑均可浏览（手机为底部抽屉；平板与电脑共用桌面版式）；右上 ⓘ 为「关于与数据说明」（档位、可售窗口、停售日期、数据来源）
- 产品配色经过色觉障碍（CVD）全对校验，勿随手改

## 交互升级（2026-12-22）

- **多选出发/到达**：地图点省份/机场可连续加多个（再点取消），搜索框回车同样是"追加"；顶部筛选栏每个条件可单独移除
- **日期范围**：两个日期框（起~止），底表列表自动只显示窗口内的可飞段；快捷按钮（今天/明天/周六）点选当天
- **主题**：深色（默认）/ 浅色两套一键切换，记忆在浏览器，`?theme=dark|light` 可直达；产品档位色经过 CVD 全对校验。
  已下线的 6 套主题配色另有归档，供后续微调参考
- **实时余票**（需本机后端）：面板「查余票」按钮 → 按当前筛选（含多选与日期范围）逐机场对×逐天调官方订票接口
  - 后端：`python3 server.py`（127.0.0.1:8000，静态页 + `/api/live/start|status|cancel`，30s 频控、单任务 60 次上限）
  - 取数：免登录优先，不依赖本人账号；登录票据 `data/curl.txt` 仅保底用（**已在 .gitignore**），失效时页面会提示重抓
  - 结果注入：底表列表行内直接标注「日期 余票N ¥P」徽章；面板下方给完整表格与统计汇总；可勾选「保存结果」对比趋势

## 实时余票 CLI（server 之外也可单独用）

```bash
python3 live.py 广东→云南 --date 2027-01-20~2027-02-05   # 模糊搜索 + 日期范围
python3 live.py 广州→北京 --limit 10 --max-queries 30    # 控量
python3 live.py --check                                  # 验证取数通道
python3 live.py 乌鲁木齐→温州 --ticket captured          # 临时改用本人登录票据（对照 / 排障）
python3 live.py 广东→云南 --dry-run                      # 只看会查哪些对
python3 live.py 广东→云南 --snapshot --csv live.csv      # 落盘对比
```
