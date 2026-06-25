# 金开新能提醒监听

这是只提醒、不交易的 A 股监听脚本，默认监听金开新能 `sh600821`。

## 启动

```bash
python3 stock_watch.py
```

单次检查：

```bash
python3 stock_watch.py --once
```

## Vite 网页监控面板

安装前端依赖：

```bash
npm install
```

统一访问端口为 `11008`。推荐先构建前端，再让 Python 同时托管页面和 API：

```bash
npm run build
npm run serve:dist
```

访问：

```text
http://127.0.0.1:11008/
```

如果需要 Vite 热更新调试，前后端不能同时占用同一个端口。可以临时把后端开到其他端口，再用 `VITE_API_PROXY_TARGET` 指向它：

```bash
python3 stock_watch.py --web-only --host 127.0.0.1 --port 11009
```

另一个终端启动 Vite，默认监听 `0.0.0.0:11008`：

```bash
VITE_API_PROXY_TARGET=http://127.0.0.1:11009 npm run dev
```

Vite 默认把 `/api` 和 `/healthz` 代理到 `http://127.0.0.1:11009`，页面策略仍由 `stock_watch.py` 生成。需要换后端地址时设置 `VITE_API_PROXY_TARGET`。

局域网其他设备访问时，把 `127.0.0.1` 换成这台机器的内网 IP。

网页里包含“分时正反T B/S”：

- `S`：所选日期分时冲高触达的先卖区，优先要求分钟量能放大。
- `B`：先卖后回落触达的买回区，优先要求没有放量下杀。
- `B2`：继续回落触达的补买区，只在缩量止跌时观察。
- 下方量能区：每分钟成交量柱，虚线为近 20 分钟均量，红点为分钟放量。
- 分时图右侧可以选择最近一周交易日；历史回放不自动刷新，切回最新交易日后按 `09:20` 规则刷新。
- 分时图只画“所选日期正反T回放策略”，不会套用收盘后生成的次日计划。
- `hybrid` 模式下，分时回放会先判断 B/S 谁先触达；当前配置为保留 13000 股底仓不动，剩余约 11100 股作为 T 仓。
- `target_closing_cash` 是收盘现金保留目标，默认 5000；现金正 T 只会使用超过目标的余量，反 T 买回也会按目标现金自动控制股数。
- 每天会生成独立策略文件：`strategies/YYYY-MM-DD.json`，文件里同时保存今日反T策略和次日计划。
- 页面顶部摘要显示所选日期反T卖出/买回总股数，并逐笔列出每次成交股数、成交价和时间。

## 默认提醒规则

- 涨跌幅触达 `-5%`、`-3%`、`-2%`、`2%`、`3%`、`5%` 时提醒。
- 相邻两次采样价格变动达到 `0.8%` 时提醒。
- 技术信号：价格上穿/下穿 MA5、MA10、MA20 时提示技术买点/卖点。
- 均线信号：MA5 上穿/下穿 MA10 时提示均线买点/卖点。
- 成交量信号：当前成交量达到近 5 日均量 `1.5` 倍时提示放量。
- 每 5 分钟输出一次行情快照。
- 行情快照包含现价、涨跌幅、换手率、均线、成交量、量比、昨收、行情时间和数据源。
- 同一类提醒 5 分钟内只提醒一次，避免刷屏。
- 技术信号只是规则化提醒，不构成投资建议，也不会自动买卖。

## 修改提醒线

编辑 `stock_watch_config.json`：

```json
"rules": {
  "price_above": 6.2,
  "price_below": 5.5,
  "change_percent_levels": [-5, -3, -2, 2, 3, 5],
  "tick_move_percent": 0.8
}
```

`price_above` 和 `price_below` 设为 `null` 表示关闭对应价格提醒。

## 修改持仓和做 T 参数

编辑 `stock_watch_config.json`：

```json
"position": {
  "cost_price": 8.395,
  "shares": 24100,
  "t_trade": {
    "mode": "hybrid",
    "available_cash": 7000,
    "target_closing_cash": 5000,
    "core_shares": 13000,
    "weak_ratio": 0.15,
    "normal_ratio": 0.25,
    "max_position_ratio": 0.461,
    "max_shares": 11100,
    "downtrend_defense": true,
    "downtrend_disable_cash_buy": true,
    "downtrend_buyback_ratio": 0.5,
    "lot_size": 100
  }
}
```

- `cost_price`：持仓成本价。
- `shares`：当前持股数。
- `mode`：`hybrid` 表示按分时先后切换正反 T；`sell_first` 表示无现金时先卖后买；`buy_first` 表示有现金时先低吸后卖出。
- `available_cash`：账户可用现金。
- `target_closing_cash`：收盘现金目标，现金 T 只使用超过这个目标的余量；反 T 买回时也会尽量保留这个现金目标。
- `core_shares`：不参与做 T 的核心底仓，当前为 13000 股。
- `weak_ratio`：日线弱势时参与做 T 的仓位比例。
- `normal_ratio`：日线结构正常时参与做 T 的仓位比例。
- `max_position_ratio`：未配置核心底仓时使用的动态上限比例；配置 `core_shares` 后主要由 `shares - core_shares` 决定可 T 股数。
- `max_shares`：单次 T 仓绝对上限，当前 11100 股。
- `downtrend_defense`：日线单边下跌防守开关；价格低于 MA5/MA10、短中均线同步下行且当日下跌时触发。
- `downtrend_disable_cash_buy`：触发单边下跌防守时，禁止现金先买正 T。
- `downtrend_buyback_ratio`：触发单边下跌防守且已先卖后，第一轮最多买回的比例，`0.5` 表示最多买回一半。

## 修改技术信号

编辑 `stock_watch_config.json`：

```json
"technical": {
  "enabled": true,
  "history_days": 80,
  "ma_periods": [5, 10, 20],
  "price_cross_ma_periods": [5, 10, 20],
  "ma_cross_pairs": [[5, 10]],
  "volume_avg_period": 5,
  "volume_ratio_alert": 1.5
}
```

- `ma_periods`：快照里显示的均线周期。
- `price_cross_ma_periods`：监控价格上穿/下穿哪些均线。
- `ma_cross_pairs`：监控均线交叉，例如 `[[5, 10], [10, 20]]`。
- `volume_avg_period`：成交量均量周期。
- `volume_ratio_alert`：当前成交量达到近均量多少倍时提醒。

## Webhook

需要转发到企业微信、钉钉或自建服务时，填入：

```json
"notify": {
  "console": true,
  "webhook_url": "https://example.com/webhook",
  "webhook_headers": {}
}
```

脚本会 POST JSON，不会执行买卖，也不会读取或保存证券账户信息。

## Bark 推送

在 iPhone 上安装 Bark 后，打开 App，复制测试 URL。通常格式类似：

```text
https://api.day.app/你的device_key/测试消息
```

把 `你的device_key` 填到 `stock_watch_config.json`：

```json
"notify": {
  "console": true,
  "webhook_url": "",
  "webhook_headers": {},
  "bark": {
    "enabled": true,
    "server_url": "https://api.day.app",
    "device_key": "你的device_key",
    "group": "stock-watch",
    "level": "active",
    "sound": "",
    "icon": "",
    "url": ""
  }
}
```

测试一次推送：

```bash
python3 stock_watch.py --once
```

如果你用自建 Bark Server，把 `server_url` 改成自己的服务地址即可。`level` 可填 `active`、`timeSensitive`、`passive` 或 `critical`。

分时 B/S 信号会使用 Bark 路径模板发送：

```text
https://api.day.app/你的device_key/推送标题/推送内容
```
