// 外网实时查票可达性 · 综合调研报告
// 编译: typst compile ffl-external-access-research-20261222.typ

#set document(
  title: "外网实时查票可达性 · 综合调研报告",
  author: "Claude Code",
)

// ---------- 页面与字体 ----------
#set page(
  paper: "a4",
  margin: (x: 1.9cm, y: 2.1cm),
  footer: context {
    set text(size: 8pt, fill: rgb("8a94a6"), font: "Noto Serif CJK SC")
    align(center)[hna-feifeile · 外网实时查票可达性调研报告 ｜ 第 #counter(page).display("1", both: true) 页]
  },
)

#set text(
  font: "Noto Serif CJK SC",
  size: 10.5pt,
  lang: "zh",
)
#show raw: set text(font: ("DejaVu Sans Mono", "Noto Serif CJK SC"), size: 8.6pt)
#show raw.where(block: true): it => block(
  fill: rgb("f4f6fa"), inset: 9pt, radius: 4pt, width: 100%, breakable: true, it
)

#set heading(numbering: "1.1 ")
#show heading.where(level: 1): it => {
  set text(size: 15pt, fill: rgb("12365e"), weight: "bold")
  v(10pt); block(fill: rgb("eef3f9"), inset: (x: 10pt, y: 7pt), radius: 3pt, width: 100%, it); v(8pt)
}
#show heading.where(level: 2): it => {
  set text(size: 12pt, fill: rgb("1c4a7c"), weight: "bold")
  v(6pt); it; v(4pt)
}
#show heading.where(level: 3): it => {
  set text(size: 10.5pt, fill: rgb("34557a"), weight: "bold")
  v(4pt); it; v(2pt)
}

#let note(body) = block(
  fill: rgb("fff8e6"), stroke: (left: 2.5pt + rgb("d9a520")),
  inset: 9pt, radius: 3pt, width: 100%, text(size: 9.3pt, body)
)
#let good(body) = block(
  fill: rgb("eef7ef"), stroke: (left: 2.5pt + rgb("3d8b57")),
  inset: 9pt, radius: 3pt, width: 100%, text(size: 9.3pt, body)
)
#let bad(body) = block(
  fill: rgb("fdeeec"), stroke: (left: 2.5pt + rgb("b5453c")),
  inset: 9pt, radius: 3pt, width: 100%, text(size: 9.3pt, body)
)

#let src(n) = text(size: 8pt, fill: rgb("7b8494"), baseline: 30%)[[#n]]

// ---------- 封面 ----------
#page(fill: rgb("0b1220"), margin: 0pt, footer: none, numbering: none)[
  #set text(font: "Noto Serif CJK SC")
  #align(center + horizon)[
    #text(size: 11pt, fill: rgb("7fa8d0"), tracking: 0.35em)[HNA-FEIFEILE ｜ 技术调研]
    #v(0.5cm)
    #line(length: 30%, stroke: 1pt + rgb("3d6ea5"))
    #v(0.9cm)
    #text(size: 26pt, fill: rgb("f2f6fb"), weight: "bold")[外网实时查票可达性]
    #text(size: 26pt, fill: rgb("f2f6fb"), weight: "bold")[综合调研报告]
    #v(0.7cm)
    #text(size: 11.5pt, fill: rgb("9db4cc"))[从「手机流量查不到实时余票」到公网入口的 11 类方案全景评估]
    #v(2.2cm)
    #grid(
      columns: (auto, auto),
      column-gutter: 1.2em,
      row-gutter: 0.55em,
      align(right, text(fill: rgb("6d85a0"), size: 10pt)[报告版本]),
      text(fill: rgb("d7e2ee"), size: 10pt)[v1.0（2026-12-22）],
      align(right, text(fill: rgb("6d85a0"), size: 10pt)[调研对象]),
      text(fill: rgb("d7e2ee"), size: 10pt)[shannon ／ 移动家宽 NAT 后的自建查票服务],
      align(right, text(fill: rgb("6d85a0"), size: 10pt)[交付物]),
      text(fill: rgb("d7e2ee"), size: 10pt)[本报告 PDF ＋ 方案落地路线图],
      align(right, text(fill: rgb("6d85a0"), size: 10pt)[调研整理]),
      text(fill: rgb("d7e2ee"), size: 10pt)[Claude Code（一手实测 + 双线网络调研）],
    )
  ]
]

#set page(
  paper: "a4",
  margin: (x: 1.9cm, y: 2.1cm),
  header: context {
    if counter(page).get().first() > 1 {
      set text(size: 8pt, fill: rgb("9aa3b2"), font: "Noto Serif CJK SC")
      align(right)[外网实时查票可达性 · 综合调研报告 · 2026-12-22]
      line(length: 100%, stroke: 0.5pt + rgb("dfe4ec"))
      v(2pt)
    }
  },
  footer: context {
    set text(size: 8pt, fill: rgb("8a94a6"), font: "Noto Serif CJK SC")
    align(center)[hna-feifeile · 外网实时查票可达性调研报告 ｜ 第 #counter(page).display("1", both: true) 页]
  },
)

// ---------- 摘要 ----------
= 摘要

本报告回答一个问题：*人在外网（手机流量）时，为什么查不了实时余票，以及怎么用最小的成本、最合规的方式解决*。结论先行：

+ *问题不在前端，也不在协议。* 前端已支持自定义后端地址（`?api=` 参数 / 面板填入 + `X-FFL-Key` 密钥头），后端已内置共享密钥鉴权、CORS 白名单、30 秒频控与单任务上限——前后端已「隧道就绪」，唯一缺口是*一个公网可达的 HTTPS 入口*。

+ *两条主路线*：*frp 自建 + 轻量 VPS*（国内秒杀价 38–99 元/首年，时延 10–50 ms，可控性最好；怕备案巡检就选香港档约 300–400 元/年）与 *Cloudflare 命名隧道*（零服务器成本，只需一个约 20 元/年的域名，移动网络实测走香港边缘 30–60 ms，但路由不可控、可能被调至美西 130–190 ms）。两者都能让查询流量*继续从家宽出口出去*，海航接口风控画像不变。

+ *明确不推荐*：后端直接搬国内云服务器（未备案 Web 全端口巡检/拦截风险，且票据上云增大风控面）、Serverless（腾讯云 SCF 免费额度 2022 年已取消，成本倒挂）、商用穿透免费档（花生壳 1 Mbps/月流量 1 GB、樱花 frp 5 GiB/月，对实时查询不够用）。

+ *零成本同步补强*（与主线并行）：快照定时器 30 分钟 → 10 分钟；推送后主动 purge jsDelivr 缓存（目前最长滞后约半天）；用飞书机器人把每轮快照摘要推到群里。

#note[
  *现状暴露面提醒（建议今天就改）*：当前 `server.py` 以 `--host 0.0.0.0` 且无 `--key` 运行（shannon，PID 见 §1.1），意味着同一局域网内任何人都可以调实时查询接口、消耗频控与票据。无论是否上隧道，建议立即以 `--key <强随机串>` 重启（用法已在代码内实现，见 §7 阶段 0）。
]

#pagebreak()

// ---------- 目录 ----------
#outline(title: text(size: 14pt, fill: rgb("12365e"), weight: "bold")[目录], depth: 2)
#pagebreak()

= 问题定义

== 系统现状架构

#align(center)[
  #block(fill: rgb("f4f6fa"), inset: 10pt, radius: 4pt)[
    ```
        外网手机 · 流量访问
              │
              │  ✗ 按需实时查询不通
              │    （前端只探测 127.0.0.1 / localhost）
              ▼
        GitHub Pages + jsDelivr   ←── 目前唯一外网入口
        （静态地图 + 30min 定时快照兜底）
              ▲
              │  git push · 每 30 分钟
              │  （ffl-snapshot.timer → watchlist 3 条航线）
              │
        shannon（移动家宽 · NAT 后）
        server.py :8000 · 实时查询 API
              │
              │  ✓ 查询出口 = 家宽 IP（风控最友好）
              ▼
        app.hnair.com 官方接口
        （30s 频控 · 票据 data/curl.txt 服务端保管）
    ```
  ]
]

实时查询的*算力、票据（`data/curl.txt`）与频控策略*全部留在 shannon 内网；外网唯一的入口是 GitHub Pages 静态站与其上的 30 分钟一轮的定时快照（`ffl-snapshot.timer` → `scripts/live_snapshot.py`，当前 watchlist 仅 3 条航线：广东→云南、广州→北京、沈阳→海口）。

== 问题的本质

「实时查票」是*按需的、交互式的*：用户在地图上选出发/到达/日期，前端逐机场对 × 逐天调后端 API，任务耗时 30 秒到几分钟。这种交互模式要求浏览器与内网后端之间存在*一条可直达的实时链路*。静态托管（Pages）无论怎么提高快照频率，都只能逼近、无法替代这条链路。

== 现有兜底方案的量化缺陷

- *快照滞后*：30 分钟一轮；jsDelivr 国内镜像对 `@master` 的缓存最长滞后约半天（README 已标注）。
- *覆盖面窄*：只查 watchlist 3 条航线的「明天」，用户想查别的航线/日期/档位无从下手。
- *静态站本身也不快*：见 §2 实测，github.io 整页拉取约 12 s，testingcf 镜像 TCP 握手就要 2.8 s。
- *手动兜底路径太重*：SSH 隧道 `ssh -L 8000:…` 只适合电脑端技术用户，手机流量场景不可用。

== 需求与约束

#table(
  columns: (0.24fr, 0.76fr),
  inset: 7pt,
  table.header(table.cell(fill: rgb("dfe9f3"))[*维度*], table.cell(fill: rgb("dfe9f3"))[*要求*]),
  [实时性], [按需查询（点「查实时余票」即查），非定时快照],
  [接入端], [手机浏览器零安装（排除必须装 App 的方案作为「主路线」）],
  [安全], [票据不出服务端；公网暴露必须 HTTPS + 密钥鉴权 + 频控],
  [风控], [查询出口尽量保持家宽 IP（与票据同源，画像最安全，见 §5）],
  [成本], [个人项目：一次性 ≤ 100 元、年运行成本 ≤ 500 元优先],
  [合规], [大陆环境：备案/家宽政策/内容合规均在约束范围内],
  [维护], [无人值守：断线自愈、开机自启、日志可查],
)

#pagebreak()

= 一手实测数据（2026-12-22，shannon 出口）

实测方法：`curl -w` 计时（DNS/TCP/TLS/首字节/总耗时），目标为现状三入口 + 海航接口 + 快速隧道开通测试。

#table(
  columns: (1.7fr, 0.75fr, 0.75fr, 0.6fr, 0.5fr),
  inset: 6pt,
  table.header(
    table.cell(fill: rgb("dfe9f3"))[*目标*],
    table.cell(fill: rgb("dfe9f3"))[*TCP 连接*],
    table.cell(fill: rgb("dfe9f3"))[*TLS 握手*],
    table.cell(fill: rgb("dfe9f3"))[*总耗时*],
    table.cell(fill: rgb("dfe9f3"))[*HTTP*],
  ),
  [`meng-taiyu.github.io/hna-feifeile/`], [1.07 s], [1.52 s], [~12.0 s], [200],
  [`testingcf.jsdelivr.net`（国内镜像）], [2.79 s], [3.26 s], [~10.1 s], [200],
  [`app.hnair.com/`（海航接口域）], [1.47 s], [1.58 s], [1.65 s], [404#super[①]],
  [trycloudflare.com 快速隧道开通 ×2], [—], [—], [—], [429#super[②]],
)
#text(size: 8.5pt, fill: rgb("7b8494"))[① 根路径 404 为预期行为，仅证明域名可达且 TLS 正常。② 两次间隔约 1 分钟申请 trycloudflare 快速隧道均被 Cloudflare 限流（provisioning failed with status 429），无法完成开通。]

*三条结论：*

- 海航接口直连约 1.6 s 往返，链路健康；瓶颈完全在「外网 → 内网后端」这一跳。
- github.io 与 jsDelivr 在移动家宽侧的连接开销均超过 1 s，静态兜底体验差是*可量化的*。
- trycloudflare 快速隧道连开通都被限流，*作为正式方案不可依赖*（命名隧道不经此通道，不受此限）。

#pagebreak()

= 候选方案全景

方案分三大类：*A 打洞*（穿透，让外网找到内网）、*B 搬家*（把服务放上云）、*C 换形态*（数据找人，推送替代查询）。

== A 类：内网穿透 / 公网暴露

=== A1 · Cloudflare 命名隧道（cloudflared，免费）

`cloudflared` 从内网主动外连 Cloudflare 边缘建立出站隧道，外网访问 `https://自选子域.自有域名` 即达内网服务。免费计划即可用（配额：1000 条隧道/账户）。*无需公网 IP、无需 VPS、无需备案*，仅需一个接入 CF DNS 的自有域名（约 ¥10–60/年）。

- *大陆路由现状*：CF 免费版在大陆无落地节点，Anycast 按运营商调度——*移动常被调至香港（实测 30–60 ms）*，电信联通常被甩美西（130–190 ms）；路由不可控、存在波动。CF 中国网络（大陆落地、低延迟）仅企业版 × 京东云合作提供，并强制 ICP 备案，个人不可及。
- *契合度*：`server.py` 的 CORS 白名单已内置 `https://meng-taiyu.github.io` 与 `*.后缀` 参数支持，正是为此方案预留。
- *风险*：免费版无 SLA；本机实测快速隧道通道被 429 限流（命名隧道走不同端点，不受此限，但印证了免费通道的拥挤）。

=== A2 · frp 自建 + 轻量 VPS（推荐主路线）

frp（fatedier/frp，最新 v0.72.1，2026-12 发布）架构：`frps` 跑在有公网 IP 的 VPS 上，`frpc` 跑在 shannon，把内网 8000 端口映射为 VPS 上的一个 TCP 端口；内置 TLS 加密与 token 鉴权。

- *国内轻量 VPS 价格*：阿里云轻量 2C2G 秒杀 38 元/年（直购 68）；腾讯云轻量 2C2G3M 秒杀 38 元/年、82–99 元/年常规促销。时延 10–50 ms，链路全程境内。
- *备案问题*：用「裸 IP + 非标端口」名义上不需备案；但腾讯云自 2024-10 起被实测对*未备案 Web 全端口拦截*（非标端口也提示未备案），云厂商对非标端口的巡检 2025 年起趋于严格。→ *应对：优先选香港/境外轻量档（免备案、无巡检），或国内档被拦后再迁移（frpc 改一行地址即可）。*
- *香港档参考*：腾讯云轻量香港约 ¥24–34/月，移动走 CMI 回国线路时延约 30–60 ms。
- *风险*：VPS 被墙/线路波动会中断（香港档基本无此忧）；带宽与流量受 VPS 限制（实时查询是纯 API 小包，2C2G 的 3–4 M 带宽绰绰有余）。

=== A3 · SSH 反向隧道（ssh -R + autossh）

任意有 sshd 的 VPS，`autossh -R 17400:127.0.0.1:8000 vps` + Caddy 在 VPS 侧做 HTTPS。零额外软件，10 分钟搭完。frp v0.71+ 甚至内置了 SSH 隧道网关，说明该形态被官方认可。*适合已有 VPS 时的最小验证*；长期驻守建议升级 frp（有 dashboard、健康检查、多协议）。

=== A4 · Tailscale / ZeroTier（组网 VPN）

把手机与 shannon 拉进同一虚拟局域网，浏览器直接访问内网地址。官方 DERP 中继*无大陆节点*（28 区域，最近香港/新加坡/东京），打洞失败时走境外中继 150–300 ms；自建 headscale + DERP 可压到 30–80 ms 但维护量中等。控制面 `login.tailscale.com` 大陆多数可达，偶有 TLS RST 个案。

*关键短板：每台设备必须装 App*（iOS/Android 无浏览器直达），分享给朋友不可行——只适合「纯自用 + 设备可控」场景，本报告列为补充而非主路线。

=== A5 · 商用穿透服务（花生壳 / natapp / 樱花 frp）

#table(
  columns: (0.9fr, 1.1fr, 1fr),
  inset: 6pt,
  table.header(table.cell(fill: rgb("dfe9f3"))[*服务*], table.cell(fill: rgb("dfe9f3"))[*免费档限制*], table.cell(fill: rgb("dfe9f3"))[*付费档*]),
  [花生壳（Oray）], [1 Mbps／月流量 1 GB／2 条映射／10 并发，强制实名，HTTP 映射另收 6 元认证], [398–1988 元/年（另有 198 元/年 5 设备口径）],
  [natapp], [1 M 带宽＋2 GB/月，随机域名不定期强制更换], [VIP₁ 9 元/月起；HK 型 12–15 元/月免备案],
  [樱花 frp（SakuraFrp）], [2 条隧道／限速 10 MiB/s／5 GiB/月＋签到扩展，强制实名，远程端口须 >10000], [按流量/节点计费],
)

免费档带宽/流量对实时查询偏紧（一次 60 查询任务约几 MB，流量尚可，但 1 Mbps 下多并发进度轮询会卡）；付费共享节点质量参差。*仅作临时调试用*。

=== A6 · 路由器端口映射 + DDNS（不借助第三方）

移动家宽默认 CGNAT（100.64 段），申请动态公网 IPv4 各省差异大，普遍需坚持致电 10086 甚至经 12300 投诉后才给。工信部要求家宽默认封*80/443/8080*，22/3389 及非标端口一般可用。shannon 出口 IP 为 223.93.188.70，*是否真公网待验证*（验证法见 §8）。

*政策红线*：明令禁止个人家宽对外提供 Web 服务与用 DDNS 解析家宽 IP 对外服务，存在封停风险。→ *不推荐作为正式方案*，仅适合个人低姿态临时用。

=== A7 · IPv6 直连 + DDNS（零成本·远期备选）

家宽 IPv6 默认开启且*入站端口普遍不封*；移动手机流量 IPv6 占比 70.85%（2026 官方口径），两侧条件已成熟。点对点直连、无中转、延迟最低、零成本。

*现状障碍*：shannon 目前*只有链路本地地址*（`fe80::/64`），无全球单播地址——需在光猫/路由器开启 IPv6 前缀分配（PD）并放通 LAN 侧。改造成本一次性，改完配 DDNS（如 `ddns-go`）即可。

*风险*：访客侧网络若无 IPv6 则不可达（部分 Wi-Fi/老运营商区域）；家宽对外服务同 A6 的政策灰区。→ *与 frp 并存做双通道最稳*。

== B 类：服务上云

=== B1 · 国内轻量云直接跑 server.py

38–99 元/年拿下 2C2G，把 `server.py` + 数据搬上去，天然公网可达。但三个硬伤：

- *备案巡检*：大陆服务器 IP 直连同属应备案范畴，腾讯云已实测全端口拦截未备案 Web（§A2）。
- *风控面变大*：查询出口从家宽变成数据中心 IP，配合固定 token 高频查询，更易触发海航风控（§5）。
- *票据上云*：`data/curl.txt` 需复制上云，泄露面扩大。

=== B2 · 香港/境外轻量云直接跑

免备案、无巡检，约 ¥288–408/年；时延 30–60 ms。风控与票据问题同 B1 仍在。*若走此路线，等价于用 frp 的钱做了一件风控更差的事*——因此 B2 整体劣于 A2。

=== B3 · Serverless（阿里云 FC / 腾讯云 SCF）

单次任务要连续发 60 个出网请求、总耗时 5–10 分钟：腾讯云 SCF 事件函数上限 900 s 勉强贴线，且*免费额度 2022-06 已取消*，改为每月固定 12.8 元套餐；阿里云 FC 单次最长可配 24 h、可行，但 2025-12 计费规则升级后成本反超小 ECS。*性价比全线劣于轻量服务器，不推荐*。

=== B4 · GitHub Actions 定时查询 + Pages（快照增强版）

用 Actions schedule（最短 5 分钟）替代 shannon 跑快照：*仍然不是实时*，且三个坑——调度是 best-effort（高峰丢 run、延迟无上限）、仓库 60 天无活动自动停用定时器且无通知、托管 runner 出口是 Azure 数据中心 IP（风控高风险类别，§5）。Secrets 方面：fork PR 默认拿不到 secrets，但 workflow 日志泄密是真实风险。→ *只适合作为 shannon 宕机时的快照备援，不是主路线*。

== C 类：推送替代查询（形态互补）

- *C1 飞书机器人推送*：快照轮结束后把摘要（各航线余票/价格/变化）以卡片推到飞书群——数据找人，零暴露、零延迟焦虑。飞书自定义机器人 webhook 支持 text/post/image/interactive 卡片（限流 100 次/分钟），*不能发文件*；发文件必须走开放平台应用 `im/v1/files` 上传。本报告的交付正采用「webhook 推卡片 + PDF 放 Pages」的组合。
- *C2 Bark / ntfy*：Bark（iOS）官方服务器走 APNs 大陆可用、零配置；ntfy.sh 安卓默认走 FCM 大陆不可用，需自建。作为「票出了就提醒」的轻量补充。

#pagebreak()

= 对比矩阵

#{
  set text(size: 8.6pt)
  table(
  columns: (1.35fr, 0.95fr, 0.95fr, 0.55fr, 1.5fr, 1.1fr),
  inset: 5.5pt,
  table.header(
    table.cell(fill: rgb("dfe9f3"))[*方案*],
    table.cell(fill: rgb("dfe9f3"))[*外网时延*],
    table.cell(fill: rgb("dfe9f3"))[*年成本*],
    table.cell(fill: rgb("dfe9f3"))[*门槛*],
    table.cell(fill: rgb("dfe9f3"))[*主要风险 / 短板*],
    table.cell(fill: rgb("dfe9f3"))[*定位*],
  ),
  [A2 frp + 国内轻量 VPS], [10–50 ms], [38–99（首年）], [低], [未备案 Web 全端口巡检/拦截（腾讯云实测）], [*主路线①*：性价比与可控性最优],
  [A2′ frp + 香港 VPS], [30–60 ms], [288–408], [低], [线路波动；贵于国内档], [*主路线①的免备案变体*],
  [A1 CF 命名隧道], [30–60 ms（移动走港）/ 130–190 ms（被调美西）], [仅域名 10–60], [低], [路由不可控、免费版无 SLA], [*主路线②*：零服务器成本先跑通],
  [A3 ssh -R + autossh], [随 VPS], [0（已有 VPS）], [极低], [无 dashboard/健康检查], [A2 的最小验证步骤],
  [A4 Tailscale], [150–300 ms（官方 DERP）], [0], [中], [每台设备必须装 App；无大陆节点], [纯自用补充],
  [A5 商用穿透], [50–200 ms], [0–200], [极低], [免费档 1 Mbps/5 GiB 偏紧；实名], [临时调试],
  [A6 端口映射+DDNS], [最低（直连）], [0], [中], [移动 CGNAT 难申请；封 80/443；*家宽对外服务违规风险*], [不推荐],
  [A7 IPv6 直连+DDNS], [最低（直连）], [0], [中], [shannon 尚无 v6（需路由器开启）；访客侧需 v6], [远期双通道],
  [B1 国内轻量直跑], [10–50 ms], [38–99], [低], [备案巡检；票据上云；风控面变大], [不推荐],
  [B2 境外轻量直跑], [30–60 ms], [288–408], [低], [同上（除备案）], [劣于 A2′],
  [B3 Serverless], [—], [≥153（SCF 固定）], [高], [SCF 免费额度已取消；长任务贴线], [不推荐],
  [B4 GH Actions 快照], [静态站现状], [0], [中], [非实时；丢 run；Azure IP 风控], [宕机备援],
  [C1 飞书推送], [推送即时], [0], [极低], [非交互、不能发文件], [形态互补·建议做],
  [C2 Bark / ntfy], [推送即时], [0], [低], [iOS 限定（Bark）/需自建（ntfy）], [提醒补充],
  )
}

#good[
  *矩阵读法*：主路线① A2（frp）赢在时延、可控性与风控友好；主路线② A1（CF 隧道）赢在零服务器成本与极低门槛，适合先用半天时间验证体验再决定是否加购 VPS。两类都满足「查询出口保持家宽」的风控约束；B 类全部因「票据+数据中心 IP」组合被降级；C 类与主线并行、互不冲突。
]

#pagebreak()

= 安全与风控专项

== 票据与暴露面

- *票据保管*：`data/curl.txt`（海航登录凭证）只在服务端、已入 `.gitignore`，隧道方案不改变这一点——浏览器只拿到查询结果，票据永不下发。
- *鉴权*：`server.py --key` 已实现共享密钥（`X-FFL-Key` 头 / `?key=`），公网暴露时*必须启用*；密钥走随机 32 位以上，不与 Pages 域名同处暴露。
- *传输加密*：CF 隧道天然 TLS；frp 裸 IP + TCP 端口时，票据在 frp 内建 TLS 通道中，浏览器侧为 HTTP——若需端到端 HTTPS，可在 VPS 侧用 Caddy 挂证书或给 frp 加 `https2http` 插件。
- *CORS*：白名单已含 Pages 域与 `null`（file://），支持 `--allow-origin` 追加隧道域后缀；无需改代码。
- *频控与限额*：30 s 自适应退避 + 单任务 60 次上限已内置，天然限制了被滥用时的放大效应。

== 海航接口风控（决定「打洞」优于「搬家」）

- *公开资料只有 429 频控*：参考项目 hnair-fare-hawk 的实战配置为实时查价 ≥30 s、429 自动退避、全量扫描 60 s 且拒绝低于 10 s 的配置；*未见「换 IP 即封号/token」的实证*。
- *但出口 IP 类别影响风控画像*：数据中心 IP（Azure/GH runner/云主机）是风控系统典型的高危类别；`scripts/live_snapshot.py` 的注释自己就写明「查询走服务器本机出口（与 curl.txt 同源 IP，风控最友好）」。
- *推论*：A 类打洞让查询继续从家宽出口出去，*风控画像与现状完全一致*；B 类搬家把出口换成数据中心 IP，等于主动增加一个风控变量。这是本报告把 A 类排在 B 类之前的核心理由。

== 合规边界

- 国内 VPS + 域名 + 80/443 = 需要 ICP 备案；裸 IP + 非标端口名义免备案但存在巡检拦截（§A2）。本工具属「个人自用、加鉴权、不对公众开放」的低姿态服务，被主动处罚的概率低，但不为零——香港档可完全规避。
- 家宽（A6/A7）对外提供 Web 服务属政策违规，有封停风险——即使技术上可行，也应保持低流量、带鉴权、非标端口，并知悉风险。
- 票据代理本身是灰色地带：工具只查不刷、频控保守、凭证来自本人账号，风险自担即可；*切勿把带票据的查询能力无鉴权公开*。

#pagebreak()

= 推荐方案与决策树

== 决策树

```
是否已有任何带公网 IP 的 VPS？
├─ 有 ──► 先 ssh -R + autossh 10 分钟验证（A3），稳定后升级 frp（A2）
└─ 没有
   ├─ 愿意花 38–99 元/首年买台轻量 VPS？
   │    ├─ 愿意 ──► frp + 国内秒杀档（A2）          ← 性价比最优
   │    │           被备案巡检拦截 → frpc 改指香港档（A2′）
   │    └─ 不愿意 ──► 有没有约 20 元/年的域名？
   │         ├─ 有/愿买 ──► Cloudflare 命名隧道（A1） ← 零服务器成本
   │         └─ 都不愿意 ──► Tailscale（A4，接受装 App）
   │                          + 快照兜底强化（§7 阶段 3）
   └─ 只想自己用、手机可装 App ──► Tailscale（A4）
```

*本机最终建议*：A1 与 A2 *先做 A1*（半小时出结果、零服务器成本、移动侧延迟预期良好），体验一周后按实际延迟决定是否加购 VPS 升级 A2；同时执行阶段 0 的暴露面加固与阶段 3 的快照强化，三条线互不阻塞。

== 方案落地后的使用形态

手机流量打开在线地图 → 面板填一次后端地址与密钥（或直接打开带 `?api=` 的分享链接）→「查实时余票」按钮直连内网后端，进度条、分档余票、快照对比全部可用——与现在坐在 shannon 前的体验一致。

#pagebreak()

= 落地路线图

== 阶段 0 · 暴露面加固（今天，0 元）

```bash
# 1. 生成强密钥
openssl rand -hex 24            # 例如 a3f9…（存密码管理器）

# 2. 以密钥重启后端（杀掉当前裸奔进程后）
nohup python3 server.py --host 0.0.0.0 --port 8000 \
  --key <生成的密钥> >> /tmp/fff-server.log 2>&1 &

# 3. 验证：无密钥应 401
curl -s http://127.0.0.1:8000/api/live/status            # → 401
curl -s -H "X-FFL-Key: <密钥>" http://127.0.0.1:8000/api/live/status  # → 200
```

== 阶段 1A · Cloudflare 命名隧道（半天，仅域名钱）

前置：一个域名（任何注册商），把 NS 托管到 Cloudflare（免费计划）。

```bash
# shannon 上：
~/bin/cloudflared tunnel login                       # 浏览器授权一次
~/bin/cloudflared tunnel create ffl                  # 生成凭证 ~/.cloudflared/
~/bin/cloudflared tunnel route dns ffl ffl.你的域名.top

cat > ~/.cloudflared/config.yml <<'EOF'
tunnel: ffl
credentials-file: /home/mengtaiyu1023/.cloudflared/<tunnel-id>.json
ingress:
  - hostname: ffl.你的域名.top
    service: http://127.0.0.1:8000
    originRequest:
      connectTimeout: 10s
  - service: http_status:404
EOF

# 常驻（systemd user 服务，开机自启）
systemctl --user enable --now cloudflared-tunnel 2>/dev/null || \
  systemctl --user enable --now cloudflared@ffl 2>/dev/null || \
  (mkdir -p ~/.config/systemd/user && cat > ~/.config/systemd/user/ffl-tunnel.service <<'EOF'
[Unit]
Description=cloudflared tunnel for ffl
After=network-online.target

[Service]
ExecStart=%h/bin/cloudflared tunnel run ffl
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
EOF
   systemctl --user daemon-reload && systemctl --user enable --now ffl-tunnel)
```

后端追加 CORS（隧道域）并重启：

```bash
python3 server.py --host 127.0.0.1 --port 8000 --key <密钥> \
  --allow-origin https://ffl.你的域名.top
```

手机验收：打开 `https://meng-taiyu.github.io/hna-feifeile/?api=https://ffl.你的域名.top` → 面板填一次密钥 → 点「查实时余票」。

== 阶段 1B · frp + 轻量 VPS（半天，38 元起）

VPS 侧（frps）：

```toml
# /etc/frp/frps.toml
bind_port = 7500
auth.token = "<强随机token>"
allow_ports = "17400-17410"
```

shannon 侧（frpc）：

```toml
# ~/.config/frp/frpc.toml
serverAddr = "VPS公网IP"
serverPort = 7500
auth.token = "<同一token>"

[[proxies]]
name = "ffl-api"
type = "tcp"
localIP = "127.0.0.1"
localPort = 8000
remotePort = 17400
```

```bash
# shannon 常驻（systemd user）
cat > ~/.config/systemd/user/frpc.service <<'EOF'
[Unit]
Description=frpc tunnel for ffl
After=network-online.target

[Service]
ExecStart=%h/bin/frpc -c %h/.config/frp/frpc.toml
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload && systemctl --user enable --now frpc
```

手机端：在线页面面板填 `http://VPS公网IP:17400` + 密钥（或分享 `?api=http://VPS公网IP:17400` 链接）。*如需端到端 HTTPS*：VPS 上加 Caddy 反代 `17400 → 自动 HTTPS`（需域名），frpc `remotePort` 改 17401 走 `https2http` 插件亦可。

== 阶段 2 · 快照兜底强化（0 元，与主线并行）

```bash
# 1. 快照频率 30min → 10min（watchlist 仅 3 条，每轮 6-12 次查询，余量充足）
sed -i 's/OnUnitActiveSec=.*/OnUnitActiveSec=10min/' \
  ~/.config/systemd/user/ffl-snapshot.timer && systemctl --user daemon-reload

# 2. 快照推送后主动 purge jsDelivr（消除最长半天的镜像滞后）
#    注意：purge 接口用 GET 即可（2026-12-22 实测返回 status: finished）
curl "https://purge.jsdelivr.net/gh/Meng-taiyu/hna-feifeile@master/web/live-snapshot.json"
#    → 并入 scripts/live_snapshot.py 末尾执行
```

== 阶段 3 · 飞书推送与验收

- 快照轮结束 → 飞书机器人卡片推摘要（「广东→云南：666 余8 ¥666 …」，含抓取时间与 Pages 链接）；发现新票时 `@所有人` 级别的关键词高亮由卡片样式承担。
- *验收清单*：① 手机流量（关 Wi-Fi）打开 Pages，实时查询走通；② 错误密钥返回 401；③ 海航接口无新增 429（观察一天）；④ `systemctl --user status` 三服务 active；⑤ shannon 重启后隧道自愈（`Restart=always`）。

#pagebreak()

= 风险与开放问题

#table(
  columns: (1.1fr, 1.9fr),
  inset: 7pt,
  table.header(table.cell(fill: rgb("dfe9f3"))[*风险/问题*], table.cell(fill: rgb("dfe9f3"))[*说明与缓解*]),
  [CF 免费版路由波动], [移动侧多数走港（30–60 ms）但可能被调美西（130–190 ms）；观察一周，不达标再上 frp],
  [国内 VPS 巡检拦截], [若选国内档且被拦：立即迁香港档（frpc 改一行），数据零迁移],
  [票据人工续期], [票据几天会过期，需重新抓包覆盖 `data/curl.txt`——隧道方案不改变该人工环节],
  [shannon 宕机 = 全链路宕], [快照兜底（GitHub 侧）仍在；可选 B4 作为备援快照源],
  [223.93.188.70 是否真公网], [未验证。若在路由器做端口映射后手机流量可达，则 A6/A7 的直连路线可行性 +1],
  [快照提频的风控余量], [30→10 分钟后每轮仅 6–12 次查询（5 s 间隔），远低于 30 s/次的保守线；观察一周 429],
  [合规灰区], [个人自用+鉴权+低流量已把风险压到最低；不对外公开宣传该服务],
)

#pagebreak()

= 附录

== 附录 A · 现有资产盘点（前后端就绪度）

#table(
  columns: (0.9fr, 1.6fr, 0.5fr),
  inset: 6pt,
  table.header(table.cell(fill: rgb("dfe9f3"))[*组件*], table.cell(fill: rgb("dfe9f3"))[*现状*], table.cell(fill: rgb("dfe9f3"))[*隧道就绪*]),
  [`server.py` 鉴权], [`--key` 共享密钥（X-FFL-Key / ?key=），server.py:388], [已就绪],
  [CORS], [白名单含 meng-taiyu.github.io、localhost、null；`--allow-origin` 支持后缀匹配，server.py:287–298], [已就绪],
  [频控], [30 s 自适应退避 + 单任务 60 次上限 + 线程死锁兜底], [已就绪],
  [前端后端地址], [`?api=` 参数 / 面板填入 / localStorage 记忆，探测顺序：自定义 → 同源 → 127.0.0.1 → localhost（build_web.py:2225–2245）], [已就绪],
  [前端密钥], [localStorage `ffl-key`，随请求带 `X-FFL-Key` 头], [已就绪],
  [快照管线], [systemd user timer 30 min → `scripts/live_snapshot.py` → `web/live-snapshot.json` → git push → Pages], [已就绪（提频见阶段 2）],
  [公网入口], [*不存在*——本报告要解决的问题本身], [缺口],
  [密钥启用], [当前进程 0.0.0.0 裸奔无 `--key`], [待办（阶段 0）],
)

== 附录 B · 调研来源

#text(size: 8.3pt)[
#table(
  columns: (0.4fr, 3fr),
  inset: 4.5pt,
  table.header(table.cell(fill: rgb("e8eef5"))[*编号*], table.cell(fill: rgb("e8eef5"))[*来源*]),
  [S1], [#link("https://developers.cloudflare.com/china-network/")[developers.cloudflare.com/china-network]（CF 中国网络企业版门槛）],
  [S2], [#link("https://developers.cloudflare.com/cloudflare-one/account-limits/")[developers.cloudflare.com/cloudflare-one/account-limits]（隧道配额）],
  [S3], [#link("https://post.m.smzdm.com/p/am97m52k")[post.m.smzdm.com/p/am97m52k]（移动→港 30–60 ms 实测）],
  [S4], [#link("https://linux.do/t/topic/808995")[linux.do/t/topic/808995]（CF Tunnel 大陆长期使用讨论）],
  [S5], [#link("https://github.com/fatedier/frp/releases")[github.com/fatedier/frp/releases]（frp v0.72.1）],
  [S6], [#link("https://vps55.com/archives/3474")[vps55.com/archives/3474]（腾讯云轻量 38 元/年）],
  [S7], [#link("https://cloud.tencent.com/developer/article/2657565")[cloud.tencent.com/developer/article/2657565]（腾讯云轻量 82/99 元档）],
  [S8], [#link("https://developer.aliyun.com/article/1691048")[developer.aliyun.com/article/1691048]（阿里云轻量 38/68/99 元档）],
  [S9], [#link("https://www.v2ex.com/t/1082505")[v2ex.com/t/1082505]（腾讯云未备案 Web 全端口拦截实测）],
  [S10], [#link("https://login.tailscale.com/derpmap/default")[login.tailscale.com/derpmap/default]（DERP 官方地图，无大陆节点）],
  [S11], [#link("https://mcetf.cn/index.php/archives/326")[mcetf.cn/index.php/archives/326]（DERP 300→30 ms 自建实测）],
  [S12], [#link("https://www.51cto.com/article/860497.html")[51cto.com/article/860497.html]（商用穿透四类横评）],
  [S13], [#link("https://natapp.cn/")[natapp.cn]（natapp 免费与 VIP 档）],
  [S14], [#link("https://www.natfrp.com")[natfrp.com]（樱花 frp 免费额度）],
  [S15], [#link("https://post.m.smzdm.com/p/axklrdw4")[post.m.smzdm.com/p/axklrdw4]（花生壳限制逐条核对）],
  [S16], [#link("https://www.cac.gov.cn/2026-07/21/c_1786380790538547.htm")[cac.gov.cn]（移动网络 IPv6 流量占比 70.85%）],
  [S17], [#link("https://www.secrss.com/articles/87808")[secrss.com/articles/87808]（APNIC 中国 IPv6 支持率 54.3%）],
  [S18], [#link("https://www.v2ex.com/t/1225326")[v2ex.com/t/1225326]（无公网 IP + IPv6 直连实践）],
  [S19], [#link("https://cloud.tencent.com/document/product/583/17299")[cloud.tencent.com/document/product/583/17299]（SCF 计费）],
  [S20], [#link("https://www.zhihu.com/question/533580659")[zhihu.com/question/533580659]（SCF 免费额度取消）],
  [S21], [#link("https://developer.aliyun.com/article/1749244")[developer.aliyun.com/article/1749244]（FC 单次 24 h 上限）],
  [S22], [#link("https://docs.github.com/orgs/community/discussions/156282")[docs.github.com…156282]（Actions 调度延迟官方说明）],
  [S23], [#link("https://github.com/orgs/community/discussions/207346")[github.com/orgs/community/discussions/207346]（schedule runs 被丢弃）],
  [S24], [#link("https://githubdocs.cn/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions")[githubdocs.cn（Secrets 加固官方指南）]],
  [S25], [#link("https://github.com/shrekcg/hnair-fare-hawk/blob/main/PROJECT_NOTES.md")[github.com/shrekcg/hnair-fare-hawk（PROJECT_NOTES，429 频控与节流策略）]],
  [S26], [#link("https://open.feishu.cn/document/server-docs/im-v1/faq?lang=zh-CN")[open.feishu.cn/document/server-docs/im-v1/faq]（飞书 webhook 不能发文件）],
  [S27], [#link("https://docs.ntfy.sh/subscribe/phone")[docs.ntfy.sh/subscribe/phone]（ntfy 安卓 FCM 与自建 instant delivery）],
  [S28], [#link("https://day.app/2021/06/barkfaq")[day.app/2021/06/barkfaq]（Bark 官方服务器与自建）],
)
]

== 附录 C · 术语速查

#table(
  columns: (0.7fr, 2.9fr),
  inset: 6pt,
  table.header(table.cell(fill: rgb("e8eef5"))[*术语*], table.cell(fill: rgb("e8eef5"))[*释义*]),
  [CGNAT], [运营商级 NAT：多个家宽用户共享公网 IP，入站无法直达，移动家宽默认状态],
  [反向隧道], [内网机器主动外连公网服务器并「借」其端口对外服务，frp / ssh -R 均属此类],
  [命名隧道], [Cloudflare Tunnel 中绑定自有域名的正式隧道（区别于随机的 trycloudflare 快速隧道）],
  [DERP], [Tailscale 的中继服务器网络；打洞失败时流量经它转发，大陆无官方节点],
  [ICP 备案], [大陆服务器对外提供 Web 服务的法定登记；绑域名走 80/443 必查，裸 IP 非标端口名义可绕但存在巡检],
  [频控 / 429], [服务端限流策略；海航接口表现为 HTTP 429，社区保守线为 ≥30 s/次],
  [CMI], [中国移动国际互联线路；移动访问香港节点的常用回国路径，延迟较低],
  [jsDelivr purge], [主动清除 jsDelivr CDN 对仓库文件 `@master` 引用的缓存，消除镜像滞后],
)
