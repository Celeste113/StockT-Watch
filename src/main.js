import "./styles.css";

const REFRESH_MS = 1000;
const els = {
  stockTitle: document.getElementById("stockTitle"),
  stockMeta: document.getElementById("stockMeta"),
  status: document.getElementById("status"),
  refreshBtn: document.getElementById("refreshBtn"),
  summarySellTrades: document.getElementById("summarySellTrades"),
  summarySellDetail: document.getElementById("summarySellDetail"),
  summaryBuyTrades: document.getElementById("summaryBuyTrades"),
  summaryBuyDetail: document.getElementById("summaryBuyDetail"),
  summaryTShares: document.getElementById("summaryTShares"),
  summaryCash: document.getElementById("summaryCash"),
  summaryTProfit: document.getElementById("summaryTProfit"),
  summaryTProfitDetail: document.getElementById("summaryTProfitDetail"),
  summaryStockChange: document.getElementById("summaryStockChange"),
  summaryStockChangeDetail: document.getElementById("summaryStockChangeDetail"),
  summaryPositionChange: document.getElementById("summaryPositionChange"),
  summaryPositionDetail: document.getElementById("summaryPositionDetail"),
  price: document.getElementById("price"),
  change: document.getElementById("change"),
  openPrice: document.getElementById("openPrice"),
  highPrice: document.getElementById("highPrice"),
  lowPrice: document.getElementById("lowPrice"),
  prevClose: document.getElementById("prevClose"),
  turnover: document.getElementById("turnover"),
  volume: document.getElementById("volume"),
  volumeRatio: document.getElementById("volumeRatio"),
  source: document.getElementById("source"),
  phaseTag: document.getElementById("phaseTag"),
  postureTag: document.getElementById("postureTag"),
  decisionTitle: document.getElementById("decisionTitle"),
  decisionText: document.getElementById("decisionText"),
  defenseLine: document.getElementById("defenseLine"),
  takeProfitLine: document.getElementById("takeProfitLine"),
  intradayChart: document.getElementById("intradayChart"),
  chartViewButtons: Array.from(document.querySelectorAll("[data-chart-view]")),
  tradeDaySelect: document.getElementById("tradeDaySelect"),
  chartLegend: document.getElementById("chartLegend"),
  chartHint: document.getElementById("chartHint"),
  manualTradeForm: document.getElementById("manualTradeForm"),
  manualSide: document.getElementById("manualSide"),
  manualSideButtons: Array.from(document.querySelectorAll("[data-manual-side]")),
  manualTime: document.getElementById("manualTime"),
  manualPrice: document.getElementById("manualPrice"),
  manualShares: document.getElementById("manualShares"),
  manualNote: document.getElementById("manualNote"),
  manualTradeStatus: document.getElementById("manualTradeStatus"),
  manualSummaryGrid: document.getElementById("manualSummaryGrid"),
  manualTradeList: document.getElementById("manualTradeList"),
  positionGrid: document.getElementById("positionGrid"),
  tPlanGrid: document.getElementById("tPlanGrid"),
  supportList: document.getElementById("supportList"),
  resistanceList: document.getElementById("resistanceList"),
  maGrid: document.getElementById("maGrid"),
  flagList: document.getElementById("flagList"),
  errorBox: document.getElementById("errorBox")
};
let latestPayload = null;
let selectedTradeDay = "";
let chartHoverIndex = null;
let chartHoverSignal = null;
let latestChartLayout = null;
let activeChartView = "intraday";
let refreshIntervalId = null;
let refreshTimeoutId = null;
let lastDefaultManualPrice = "";
let lastDefaultManualTime = "";

function numberValue(value) {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function text(value, suffix) {
  if (value === null || value === undefined || value === "") {
    return "--";
  }
  return `${value}${suffix || ""}`;
}

function signedText(value, suffix) {
  const number = numberValue(value);
  if (number === null) {
    return "--";
  }
  const sign = number > 0 ? "+" : "";
  return `${sign}${value}${suffix || ""}`;
}

function priceClass(changePercent) {
  const value = numberValue(changePercent);
  if (value === null || value === 0) {
    return "flat";
  }
  return value > 0 ? "up" : "down";
}

function setTone(element, tone) {
  element.classList.remove("up", "down", "flat", "red", "green", "amber");
  if (tone) {
    element.classList.add(tone);
  }
}

function formatVolume(value) {
  const number = numberValue(value);
  if (number === null) {
    return "--";
  }
  if (number >= 100000000) {
    return `${(number / 100000000).toFixed(2)}亿手`;
  }
  if (number >= 10000) {
    return `${(number / 10000).toFixed(2)}万手`;
  }
  return `${Math.round(number)}手`;
}

const TRADE_OPEN_MINUTE = 9 * 60 + 30;
const TRADE_MORNING_CLOSE_MINUTE = 11 * 60 + 30;
const TRADE_AFTERNOON_OPEN_MINUTE = 13 * 60;
const TRADE_DAY_MINUTES = 240;

function clockMinute(value) {
  if (!value || value.length < 16) {
    return null;
  }
  const clock = value.slice(11, 16);
  if (clock[2] !== ":") {
    return null;
  }
  const hour = Number(clock.slice(0, 2));
  const minute = Number(clock.slice(3, 5));
  if (!Number.isFinite(hour) || !Number.isFinite(minute)) {
    return null;
  }
  return hour * 60 + minute;
}

function tradingMinuteIndex(value) {
  const minute = clockMinute(value);
  if (minute === null) {
    return null;
  }
  if (minute <= TRADE_MORNING_CLOSE_MINUTE) {
    return Math.max(0, Math.min(120, minute - TRADE_OPEN_MINUTE));
  }
  if (minute < TRADE_AFTERNOON_OPEN_MINUTE) {
    return 120;
  }
  return Math.max(120, Math.min(TRADE_DAY_MINUTES, 120 + minute - TRADE_AFTERNOON_OPEN_MINUTE));
}

function nearestIndexByX(xPositions, mouseX) {
  if (!xPositions.length) {
    return 0;
  }
  let nearest = 0;
  let nearestDistance = Infinity;
  xPositions.forEach((position, index) => {
    const distance = Math.abs(position - mouseX);
    if (distance < nearestDistance) {
      nearest = index;
      nearestDistance = distance;
    }
  });
  return nearest;
}

function intradaySymmetricPriceRange(prices, previousClose) {
  const validPrices = prices.filter((price) => Number.isFinite(price) && price > 0);
  const reference = numberValue(previousClose) || validPrices[0] || 1;
  if (!Number.isFinite(reference) || reference <= 0) {
    const minPrice = Math.min(...validPrices, 0);
    const maxPrice = Math.max(...validPrices, 1);
    const padding = Math.max((maxPrice - minPrice) * 0.1, 0.03);
    return {
      min: minPrice - padding,
      max: maxPrice + padding,
      previousClose: null
    };
  }
  const maxDelta = Math.max(
    ...validPrices.map((price) => Math.abs(price - reference)),
    reference * 0.005,
    0.03
  );
  const paddedDelta = maxDelta * 1.06;
  return {
    min: reference - paddedDelta,
    max: reference + paddedDelta,
    previousClose: reference
  };
}

function intradayAxisLabels(plotWidth) {
  return [
    { minute: 0, label: "09:30" },
    { minute: 60, label: "10:30" },
    { minute: 120, label: plotWidth > 420 ? "11:30/13:00" : "11:30" },
    { minute: 180, label: "14:00" },
    { minute: 240, label: "15:00" }
  ];
}

function setupChartCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(320, Math.floor(rect.width));
  const height = Math.max(280, Math.floor(rect.height));
  const dpr = window.devicePixelRatio || 1;
  if (canvas.width !== Math.floor(width * dpr) || canvas.height !== Math.floor(height * dpr)) {
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return { ctx, width, height };
}

function zoneNumbers(zone) {
  if (!zone) {
    return null;
  }
  const low = numberValue(zone.low);
  const high = numberValue(zone.high);
  if (low === null || high === null) {
    return null;
  }
  return { low: Math.min(low, high), high: Math.max(low, high) };
}

function drawCenteredText(ctx, label, x, y, fill, font) {
  ctx.font = font || "12px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
  ctx.fillStyle = fill;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(label, x, y);
}

function minuteVolumeRatio(points, index, window) {
  if (index <= 0) {
    return null;
  }
  const start = Math.max(0, index - window);
  const values = points.slice(start, index).map((point) => numberValue(point.volume)).filter((value) => value !== null && value > 0);
  if (!values.length) {
    return null;
  }
  const averageVolume = values.reduce((sum, value) => sum + value, 0) / values.length;
  const currentVolume = numberValue(points[index].volume);
  if (!averageVolume || currentVolume === null) {
    return null;
  }
  return currentVolume / averageVolume;
}

function signalKey(signal) {
  if (!signal) {
    return "";
  }
  return `${signal.label || ""}|${signal.time || ""}|${signal.price || ""}`;
}

function signalAction(signal) {
  if (!signal) {
    return "--";
  }
  if (signal.manual) {
    return signal.type === "sell" ? "实际卖出" : "实际买入";
  }
  return signal.action || (signal.type === "sell" ? "卖出" : "买回");
}

function signalTooltipRows(signal) {
  if (!signal) {
    return [];
  }
  if (signal.manual) {
    return [
      `${signal.label || "--"} ${signalAction(signal)}`,
      `时间 ${text(signal.time).slice(0, 16)}  价格 ${text(signal.price)}`,
      `股数 ${text(signal.trade_shares)} 股  金额 ${text(signal.trade_amount)}`,
      signal.note ? `备注 ${signal.note}` : ""
    ].filter(Boolean);
  }
  const ratio = signal.volume_ratio ? `${signal.volume_ratio}x` : "--";
  return [
    `${signal.label || "--"} ${signalAction(signal)} ${signal.status || "--"}`,
    `时间 ${text(signal.time).slice(0, 16)}  价格 ${text(signal.trade_price || signal.price)}`,
    `股数 ${text(signal.trade_shares)} 股  金额 ${text(signal.trade_amount)}`,
    `区间 ${text(signal.low)} - ${text(signal.high)}`,
    `量能 ${text(signal.volume_state)}  量比 ${ratio}`,
    `分钟量 ${formatVolume(signal.volume)}  均量 ${formatVolume(signal.volume_average)}`,
    signal.volume_confirmed === false ? "确认 仅价格触达，量能未确认" : "确认 量价确认",
    signal.description || ""
  ].filter((row) => row && row !== "--");
}

function manualTradeMarkers(chart) {
  const trades = chart && Array.isArray(chart.manual_trades) ? chart.manual_trades : [];
  return trades
    .map((trade) => {
      const price = numberValue(trade.price);
      if (price === null || !trade.time) {
        return null;
      }
      const isSell = trade.side === "sell";
      return {
        type: isSell ? "sell" : "buy",
        label: isSell ? "实S" : "实B",
        time: trade.time,
        price: trade.price,
        active: true,
        touched: true,
        manual: true,
        status: "实际成交",
        action: isSell ? "实际卖出" : "实际买入",
        trade_shares: trade.shares,
        trade_price: trade.price,
        trade_amount: trade.amount,
        note: trade.note || ""
      };
    })
    .filter(Boolean);
}

function wrapTooltipRows(ctx, rows, maxWidth) {
  const wrapped = [];
  rows.forEach((row) => {
    const textRow = String(row || "");
    if (!textRow) {
      return;
    }
    let current = "";
    Array.from(textRow).forEach((char) => {
      const next = `${current}${char}`;
      if (current && ctx.measureText(next).width > maxWidth) {
        wrapped.push(current);
        current = char;
      } else {
        current = next;
      }
    });
    if (current) {
      wrapped.push(current);
    }
  });
  return wrapped;
}

function drawHoverTooltip(ctx, layout, hoverIndex, hoverSignal) {
  const { points, x, y, volumeY, pricePlot, volumePlot, width } = layout;
  const point = points[hoverIndex];
  if (!point) {
    return;
  }
  const close = numberValue(point.close);
  const volume = numberValue(point.volume) || 0;
  const xx = x(hoverIndex);
  const priceY = close === null ? pricePlot.top : y(close);
  const volY = volumeY(volume);
  const ratio = minuteVolumeRatio(points, hoverIndex, 20);
  const rows = [
    point.time.slice(0, 16),
    `价 ${text(point.close)}  均 ${text(point.average_price)}`,
    `高 ${text(point.high)}  低 ${text(point.low)}`,
    `量 ${formatVolume(point.volume)}${ratio === null ? "" : `  量比 ${ratio.toFixed(2)}x`}`,
  ];
  const signalRows = signalTooltipRows(hoverSignal);
  const allRows = signalRows.length
    ? [...signalRows, `分钟 ${point.time.slice(11, 16)} 价 ${text(point.close)} 均 ${text(point.average_price)}`]
    : rows;

  ctx.save();
  ctx.strokeStyle = "rgba(24, 34, 48, 0.42)";
  ctx.lineWidth = 1;
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(xx, pricePlot.top);
  ctx.lineTo(xx, volumePlot.bottom);
  ctx.moveTo(pricePlot.left, priceY);
  ctx.lineTo(width - pricePlot.right, priceY);
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.beginPath();
  ctx.arc(xx, priceY, 4, 0, Math.PI * 2);
  ctx.fillStyle = "#175cd3";
  ctx.fill();
  ctx.beginPath();
  ctx.arc(xx, volY, 3, 0, Math.PI * 2);
  ctx.fillStyle = "#b42318";
  ctx.fill();

  ctx.font = "12px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
  const maxTooltipWidth = Math.min(390, width - 24);
  const wrappedRows = wrapTooltipRows(ctx, allRows, maxTooltipWidth - 18);
  const tooltipWidth = Math.min(maxTooltipWidth, Math.max(...wrappedRows.map((row) => ctx.measureText(row).width), 120) + 18);
  const tooltipHeight = wrappedRows.length * 18 + 12;
  const tooltipX = xx + tooltipWidth + 14 > width ? xx - tooltipWidth - 14 : xx + 14;
  const tooltipY = Math.max(pricePlot.top + 4, Math.min(priceY - tooltipHeight / 2, volumePlot.bottom - tooltipHeight - 4));

  ctx.fillStyle = "rgba(255, 255, 255, 0.96)";
  ctx.strokeStyle = "#d9e0e8";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.roundRect(tooltipX, tooltipY, tooltipWidth, tooltipHeight, 8);
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = "#182230";
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  wrappedRows.forEach((row, rowIndex) => {
    ctx.fillText(row, tooltipX + 9, tooltipY + 8 + rowIndex * 18);
  });
  ctx.restore();
}

function renderIntradayChart(chart) {
  const canvas = els.intradayChart;
  const { ctx, width, height } = setupChartCanvas(canvas);
  const points = chart && Array.isArray(chart.points) ? chart.points : [];
  if (!points.length) {
    drawCenteredText(ctx, "暂无分时数据", width / 2, height / 2, "#667085", "14px sans-serif");
    els.chartLegend.textContent = "暂无分时数据";
    els.chartHint.textContent = chart && chart.hint ? chart.hint : "";
    latestChartLayout = null;
    return;
  }

  const plot = { left: 54, top: 18, right: 54, bottom: 34 };
  const gap = 20;
  const volumeHeight = Math.max(96, Math.floor((height - plot.top - plot.bottom) * 0.28));
  const priceHeight = height - plot.top - plot.bottom - volumeHeight - gap;
  const pricePlot = { left: plot.left, top: plot.top, right: plot.right, bottom: plot.top + priceHeight };
  const volumePlot = {
    left: plot.left,
    top: pricePlot.bottom + gap,
    right: plot.right,
    bottom: pricePlot.bottom + gap + volumeHeight
  };
  const plotWidth = width - plot.left - plot.right;
  const zones = chart.zones || [];
  const signals = [...(chart.signals || []), ...manualTradeMarkers(chart)];
  const volumeMonitor = chart.volume_monitor || {};
  const dailyAverageLine = intradayDailyAverageLine();
  const prices = [];

  points.forEach((point) => {
    ["close", "high", "low", "average_price"].forEach((field) => {
      const value = numberValue(point[field]);
      if (value !== null) {
        prices.push(value);
      }
    });
  });
  signals.forEach((signal) => {
    const value = numberValue(signal.trade_price || signal.price);
    if (value !== null) {
      prices.push(value);
    }
  });
  const previousClose = latestPayload && latestPayload.quote ? latestPayload.quote.previous_close : null;
  const priceRange = intradaySymmetricPriceRange(prices, previousClose);
  const minPrice = priceRange.min;
  const maxPrice = priceRange.max;

  const y = (price) => pricePlot.top + ((maxPrice - price) / (maxPrice - minPrice)) * priceHeight;
  const timeIndexes = points.map((point, index) => {
    const parsed = tradingMinuteIndex(point.time);
    return parsed === null ? index : parsed;
  });
  const timeRange = {
    min: 0,
    max: TRADE_DAY_MINUTES
  };
  const xForMinute = (minuteIndex) => plot.left + ((minuteIndex - timeRange.min) / (timeRange.max - timeRange.min)) * plotWidth;
  const x = (index) => xForMinute(timeIndexes[index] === undefined ? timeRange.max : timeIndexes[index]);
  const xForTime = (time) => {
    const parsed = tradingMinuteIndex(time);
    return xForMinute(parsed === null ? timeRange.max : parsed);
  };
  const xPositions = points.map((_point, index) => x(index));
  const pointGaps = xPositions
    .slice(1)
    .map((position, index) => position - xPositions[index])
    .filter((gapValue) => Number.isFinite(gapValue) && gapValue > 0);
  const pointGap = pointGaps.length ? Math.min(...pointGaps) : plotWidth;
  const maxVolume = Math.max(...points.map((point) => numberValue(point.volume) || 0), numberValue(volumeMonitor.average_volume) || 0, 1);
  const volumeY = (volume) => volumePlot.bottom - (volume / maxVolume) * (volumePlot.bottom - volumePlot.top);
  latestChartLayout = { points, signals, x, xForTime, xPositions, y, volumeY, pricePlot, volumePlot, width, timeRange };

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, width, height);
  ctx.strokeStyle = "#e6ebf1";
  ctx.lineWidth = 1;
  ctx.font = "12px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
  ctx.textBaseline = "middle";
  for (let i = 0; i <= 4; i += 1) {
    const price = minPrice + ((maxPrice - minPrice) * i) / 4;
    const yy = y(price);
    ctx.beginPath();
    ctx.moveTo(plot.left, yy);
    ctx.lineTo(width - plot.right, yy);
    ctx.strokeStyle = i === 2 && priceRange.previousClose !== null ? "#cfd6e0" : "#e6ebf1";
    ctx.stroke();
    const percent = priceRange.previousClose
      ? ((price - priceRange.previousClose) / priceRange.previousClose) * 100
      : null;
    const axisTone = percent === null || Math.abs(percent) < 0.005 ? "#667085" : percent > 0 ? "#c81e1e" : "#087443";
    ctx.fillStyle = axisTone;
    ctx.textAlign = "right";
    ctx.fillText(price.toFixed(2), plot.left - 7, yy);
    if (percent !== null) {
      ctx.textAlign = "left";
      ctx.fillText(`${percent > 0 ? "+" : ""}${percent.toFixed(2)}%`, width - plot.right + 7, yy);
    }
  }

  zones.forEach((zone) => {
    const parsed = zoneNumbers(zone);
    if (!parsed) {
      return;
    }
    const top = y(parsed.high);
    const bottom = y(parsed.low);
    ctx.fillStyle = zone.type === "sell" ? "rgba(200, 30, 30, 0.08)" : "rgba(8, 116, 67, 0.08)";
    ctx.fillRect(pricePlot.left, top, plotWidth, Math.max(2, bottom - top));
    ctx.fillStyle = zone.type === "sell" ? "#c81e1e" : "#087443";
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText(`${zone.label} ${zone.low}-${zone.high}`, pricePlot.left + 8, top + 3);
  });

  if (dailyAverageLine) {
    const yy = y(dailyAverageLine.value);
    ctx.save();
    ctx.setLineDash([6, 4]);
    ctx.strokeStyle = "#7a5af8";
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(pricePlot.left, yy);
    ctx.lineTo(width - pricePlot.right, yy);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#6941c6";
    ctx.textAlign = "left";
    ctx.textBaseline = "bottom";
    ctx.fillText(`${dailyAverageLine.label} ${dailyAverageLine.raw}`, pricePlot.left + 8, yy - 3);
    ctx.restore();
  }

  function drawLine(field, color, widthPx) {
    ctx.beginPath();
    let started = false;
    points.forEach((point, index) => {
      const value = numberValue(point[field]);
      if (value === null) {
        return;
      }
      const xx = x(index);
      const yy = y(value);
      if (!started) {
        ctx.moveTo(xx, yy);
        started = true;
      } else {
        ctx.lineTo(xx, yy);
      }
    });
    if (started) {
      ctx.strokeStyle = color;
      ctx.lineWidth = widthPx;
      ctx.stroke();
    }
  }

  drawLine("average_price", "#b45309", 1.4);
  drawLine("close", "#175cd3", 2);

  ctx.strokeStyle = "#d9e0e8";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(volumePlot.left, volumePlot.top);
  ctx.lineTo(width - volumePlot.right, volumePlot.top);
  ctx.stroke();
  ctx.fillStyle = "#667085";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  ctx.fillText(formatVolume(maxVolume), volumePlot.left - 7, volumePlot.top + 4);
  ctx.fillText("0", volumePlot.left - 7, volumePlot.bottom);

  const alertTimes = new Set((volumeMonitor.alerts || []).map((alert) => alert.time));
  const barWidth = Math.max(1, Math.min(6, pointGap * 0.62));
  points.forEach((point, index) => {
    const volume = numberValue(point.volume) || 0;
    const xx = x(index);
    const top = volumeY(volume);
    const previous = index > 0 ? numberValue(points[index - 1].close) : null;
    const current = numberValue(point.close);
    const rising = previous === null || current === null ? true : current >= previous;
    ctx.fillStyle = alertTimes.has(point.time) ? "#b42318" : rising ? "rgba(200, 30, 30, 0.42)" : "rgba(8, 116, 67, 0.42)";
    ctx.fillRect(xx - barWidth / 2, top, barWidth, Math.max(1, volumePlot.bottom - top));
  });

  const averageVolume = numberValue(volumeMonitor.average_volume);
  if (averageVolume !== null) {
    const yy = volumeY(averageVolume);
    ctx.setLineDash([5, 4]);
    ctx.strokeStyle = "#b45309";
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(volumePlot.left, yy);
    ctx.lineTo(width - volumePlot.right, yy);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#b45309";
    ctx.textAlign = "left";
    ctx.textBaseline = "bottom";
    ctx.fillText(`${volumeMonitor.window || 20}分均量 ${formatVolume(averageVolume)}`, volumePlot.left + 8, yy - 3);
  }

  (volumeMonitor.alerts || []).forEach((alert) => {
    const index = points.findIndex((point) => point.time === alert.time);
    if (index < 0) {
      return;
    }
    const point = points[index];
    const volume = numberValue(point.volume) || 0;
    const xx = x(index);
    const yy = volumeY(volume);
    ctx.beginPath();
    ctx.arc(xx, yy - 6, 4, 0, Math.PI * 2);
    ctx.fillStyle = "#b42318";
    ctx.fill();
  });

  signals.forEach((signal) => {
    const price = numberValue(signal.trade_price || signal.price);
    if (price === null) {
      return;
    }
    let index = points.findIndex((point) => point.time === signal.time);
    if (index < 0) {
      index = points.length - 1;
    }
    const xx = signal.manual ? xForTime(signal.time) : x(index);
    const yy = y(price);
    const isSell = signal.type === "sell";
    const color = isSell ? "#c81e1e" : "#087443";
    const hovered = signalKey(signal) === signalKey(chartHoverSignal);
    ctx.beginPath();
    ctx.arc(xx, yy, hovered ? 16 : signal.manual ? 14 : signal.active ? 13 : 11, 0, Math.PI * 2);
    ctx.fillStyle = signal.active || signal.manual ? color : "#ffffff";
    ctx.fill();
    ctx.lineWidth = hovered ? 4 : signal.active || signal.touched || signal.manual ? 3 : 2;
    ctx.strokeStyle = color;
    ctx.stroke();
    drawCenteredText(ctx, signal.label, xx, yy + 0.5, signal.active || signal.manual ? "#ffffff" : color, "bold 11px sans-serif");
  });

  ctx.fillStyle = "#667085";
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  intradayAxisLabels(plotWidth).forEach((tick) => {
    ctx.fillText(tick.label, xForMinute(tick.minute), height - plot.bottom + 12);
  });

  if (chartHoverIndex !== null) {
    const hoverIndex = Math.max(0, Math.min(points.length - 1, chartHoverIndex));
    drawHoverTooltip(ctx, latestChartLayout, hoverIndex, chartHoverSignal);
  }

  const touchedSignals = signals
    .filter((signal) => !signal.manual && (signal.active || signal.touched))
    .map((signal) => `${signal.label} ${signal.status}${signal.volume_state ? `/${signal.volume_state}` : ""}`);
  const manualSignals = signals
    .filter((signal) => signal.manual)
    .map((signal) => `${signal.label} ${shortTime(signal.time)} ${text(signal.trade_shares)}股@${text(signal.price)}`);
  const signalText = [...manualSignals, ...touchedSignals];
  const latestRatio = numberValue(volumeMonitor.latest_ratio);
  const volumeText = latestRatio !== null
    ? `当前分钟量比 ${volumeMonitor.latest_ratio}x，最近 ${volumeMonitor.window || 20} 分钟均量 ${formatVolume(volumeMonitor.average_volume)}`
    : "量能柱显示每分钟成交量";
  const dailyLineText = dailyAverageLine ? `紫色虚线为${dailyAverageLine.label}` : "暂无日均线";
  els.chartLegend.textContent = signalText.length
    ? `${signalText.join("，")}；${dailyLineText}；${volumeText}`
    : `蓝线为分时价，棕线为分时均价，${dailyLineText}；下方为分钟量能，红点为放量；${volumeText}`;
  els.chartHint.textContent = chart.hint || "";
}

function intradayDailyAverageLine() {
  const ma = latestPayload && latestPayload.technical && latestPayload.technical.ma;
  if (!ma) {
    return null;
  }
  const periods = Object.keys(ma).sort((a, b) => Number(a) - Number(b));
  const period = periods[0];
  const value = period ? numberValue(ma[period]) : null;
  if (value === null) {
    return null;
  }
  return {
    period,
    value,
    raw: ma[period],
    label: `日均线 MA${period}`
  };
}

const DAILY_MA_COLORS = {
  5: "#175cd3",
  10: "#b45309",
  20: "#7a5af8",
  30: "#087443",
  60: "#475467"
};

function dailyMaColor(period) {
  return DAILY_MA_COLORS[period] || "#667085";
}

function drawDailyHoverTooltip(ctx, layout, hoverIndex) {
  const { points, x, y, volumeY, pricePlot, volumePlot, width } = layout;
  const point = points[hoverIndex];
  if (!point) {
    return;
  }
  const close = numberValue(point.close);
  const volume = numberValue(point.volume) || 0;
  const xx = x(hoverIndex);
  const priceY = close === null ? pricePlot.top : y(close);
  const volY = volumeY(volume);
  const maRows = Object.keys(point.ma || {})
    .sort((a, b) => Number(a) - Number(b))
    .map((period) => `MA${period} ${text(point.ma[period])}`);
  const rows = [
    point.day || "--",
    `收 ${text(point.close)}  涨跌 ${signedText(point.change)} / ${signedText(point.change_percent, "%")}`,
    `开 ${text(point.open)}  高 ${text(point.high)}  低 ${text(point.low)}`,
    `量 ${formatVolume(point.volume)}`,
    maRows.join("  ")
  ].filter(Boolean);

  ctx.save();
  ctx.strokeStyle = "rgba(24, 34, 48, 0.42)";
  ctx.lineWidth = 1;
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(xx, pricePlot.top);
  ctx.lineTo(xx, volumePlot.bottom);
  ctx.moveTo(pricePlot.left, priceY);
  ctx.lineTo(width - pricePlot.right, priceY);
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.beginPath();
  ctx.arc(xx, priceY, 4, 0, Math.PI * 2);
  ctx.fillStyle = "#175cd3";
  ctx.fill();
  ctx.beginPath();
  ctx.arc(xx, volY, 3, 0, Math.PI * 2);
  ctx.fillStyle = "#b45309";
  ctx.fill();

  ctx.font = "12px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
  const maxTooltipWidth = Math.min(390, width - 24);
  const wrappedRows = wrapTooltipRows(ctx, rows, maxTooltipWidth - 18);
  const tooltipWidth = Math.min(maxTooltipWidth, Math.max(...wrappedRows.map((row) => ctx.measureText(row).width), 120) + 18);
  const tooltipHeight = wrappedRows.length * 18 + 12;
  const tooltipX = xx + tooltipWidth + 14 > width ? xx - tooltipWidth - 14 : xx + 14;
  const tooltipY = Math.max(pricePlot.top + 4, Math.min(priceY - tooltipHeight / 2, volumePlot.bottom - tooltipHeight - 4));

  ctx.fillStyle = "rgba(255, 255, 255, 0.96)";
  ctx.strokeStyle = "#d9e0e8";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.roundRect(tooltipX, tooltipY, tooltipWidth, tooltipHeight, 8);
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = "#182230";
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  wrappedRows.forEach((row, rowIndex) => {
    ctx.fillText(row, tooltipX + 9, tooltipY + 8 + rowIndex * 18);
  });
  ctx.restore();
}

function renderDailyChart(chart) {
  const canvas = els.intradayChart;
  const { ctx, width, height } = setupChartCanvas(canvas);
  const points = chart && Array.isArray(chart.points) ? chart.points : [];
  if (!points.length) {
    drawCenteredText(ctx, "暂无日线数据", width / 2, height / 2, "#667085", "14px sans-serif");
    els.chartLegend.textContent = "暂无日线数据";
    els.chartHint.textContent = chart && chart.hint ? chart.hint : "";
    latestChartLayout = null;
    return;
  }

  const plot = { left: 54, top: 18, right: 18, bottom: 34 };
  const gap = 20;
  const volumeHeight = Math.max(96, Math.floor((height - plot.top - plot.bottom) * 0.24));
  const priceHeight = height - plot.top - plot.bottom - volumeHeight - gap;
  const pricePlot = { left: plot.left, top: plot.top, right: plot.right, bottom: plot.top + priceHeight };
  const volumePlot = {
    left: plot.left,
    top: pricePlot.bottom + gap,
    right: plot.right,
    bottom: pricePlot.bottom + gap + volumeHeight
  };
  const plotWidth = width - plot.left - plot.right;
  const maPeriods = Array.isArray(chart.ma_periods) ? chart.ma_periods : [];
  const levels = Array.isArray(chart.levels) ? chart.levels : [];
  const prices = [];

  points.forEach((point) => {
    ["open", "close", "high", "low"].forEach((field) => {
      const value = numberValue(point[field]);
      if (value !== null) {
        prices.push(value);
      }
    });
    Object.values(point.ma || {}).forEach((value) => {
      const parsed = numberValue(value);
      if (parsed !== null) {
        prices.push(parsed);
      }
    });
  });
  levels.forEach((level) => {
    const value = numberValue(level.price);
    if (value !== null) {
      prices.push(value);
    }
  });

  let minPrice = Math.min(...prices);
  let maxPrice = Math.max(...prices);
  if (!Number.isFinite(minPrice) || !Number.isFinite(maxPrice) || minPrice === maxPrice) {
    minPrice = 0;
    maxPrice = 1;
  }
  const padding = Math.max((maxPrice - minPrice) * 0.08, 0.03);
  minPrice -= padding;
  maxPrice += padding;

  const y = (price) => pricePlot.top + ((maxPrice - price) / (maxPrice - minPrice)) * priceHeight;
  const slot = points.length > 0 ? plotWidth / points.length : plotWidth;
  const x = (index) => plot.left + slot * (index + 0.5);
  const maxVolume = Math.max(...points.map((point) => numberValue(point.volume) || 0), 1);
  const volumeY = (volume) => volumePlot.bottom - (volume / maxVolume) * (volumePlot.bottom - volumePlot.top);
  latestChartLayout = { type: "daily", points, x, y, volumeY, pricePlot, volumePlot, width, step: slot };

  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, width, height);
  ctx.strokeStyle = "#e6ebf1";
  ctx.lineWidth = 1;
  ctx.font = "12px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  ctx.fillStyle = "#667085";
  for (let i = 0; i <= 4; i += 1) {
    const price = minPrice + ((maxPrice - minPrice) * i) / 4;
    const yy = y(price);
    ctx.beginPath();
    ctx.moveTo(plot.left, yy);
    ctx.lineTo(width - plot.right, yy);
    ctx.stroke();
    ctx.fillText(price.toFixed(2), plot.left - 7, yy);
  }

  levels.forEach((level) => {
    const price = numberValue(level.price);
    if (price === null || price < minPrice || price > maxPrice) {
      return;
    }
    const yy = y(price);
    const isSupport = level.type === "support";
    ctx.save();
    ctx.setLineDash([6, 5]);
    ctx.strokeStyle = isSupport ? "rgba(8, 116, 67, 0.72)" : "rgba(200, 30, 30, 0.72)";
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(pricePlot.left, yy);
    ctx.lineTo(width - pricePlot.right, yy);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = isSupport ? "#087443" : "#c81e1e";
    ctx.textAlign = "left";
    ctx.textBaseline = "bottom";
    ctx.fillText(`${isSupport ? "承接" : "压力"} ${text(level.price)}`, pricePlot.left + 8, yy - 3);
    ctx.restore();
  });

  const candleWidth = Math.max(4, Math.min(12, slot * 0.56));
  const volumeWidth = Math.max(2, Math.min(10, slot * 0.58));
  points.forEach((point, index) => {
    const open = numberValue(point.open);
    const close = numberValue(point.close);
    const high = numberValue(point.high);
    const low = numberValue(point.low);
    if (open === null || close === null || high === null || low === null) {
      return;
    }
    const xx = x(index);
    const rising = close >= open;
    const color = rising ? "#c81e1e" : "#087443";
    const top = y(Math.max(open, close));
    const bottom = y(Math.min(open, close));
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(xx, y(high));
    ctx.lineTo(xx, y(low));
    ctx.stroke();
    ctx.fillStyle = rising ? "rgba(200, 30, 30, 0.18)" : "rgba(8, 116, 67, 0.22)";
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.rect(xx - candleWidth / 2, top, candleWidth, Math.max(2, bottom - top));
    ctx.fill();
    ctx.stroke();

    const volume = numberValue(point.volume) || 0;
    const volumeTop = volumeY(volume);
    ctx.fillStyle = rising ? "rgba(200, 30, 30, 0.36)" : "rgba(8, 116, 67, 0.36)";
    ctx.fillRect(xx - volumeWidth / 2, volumeTop, volumeWidth, Math.max(1, volumePlot.bottom - volumeTop));
  });

  maPeriods.forEach((period) => {
    ctx.beginPath();
    let started = false;
    points.forEach((point, index) => {
      const value = numberValue(point.ma && point.ma[period]);
      if (value === null) {
        return;
      }
      const xx = x(index);
      const yy = y(value);
      if (!started) {
        ctx.moveTo(xx, yy);
        started = true;
      } else {
        ctx.lineTo(xx, yy);
      }
    });
    if (started) {
      ctx.strokeStyle = dailyMaColor(Number(period));
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
  });

  const selectedIndex = points.findIndex((point) => point.day === chart.selected_day);
  if (selectedIndex >= 0) {
    const xx = x(selectedIndex);
    ctx.strokeStyle = "rgba(23, 92, 211, 0.55)";
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(xx, pricePlot.top);
    ctx.lineTo(xx, volumePlot.bottom);
    ctx.stroke();
    ctx.setLineDash([]);
  }

  ctx.strokeStyle = "#d9e0e8";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(volumePlot.left, volumePlot.top);
  ctx.lineTo(width - volumePlot.right, volumePlot.top);
  ctx.stroke();
  ctx.fillStyle = "#667085";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  ctx.fillText(formatVolume(maxVolume), volumePlot.left - 7, volumePlot.top + 4);
  ctx.fillText("0", volumePlot.left - 7, volumePlot.bottom);

  ctx.fillStyle = "#667085";
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  const labelIndexes = [0, Math.floor(points.length / 2), points.length - 1];
  labelIndexes.forEach((index) => {
    const point = points[index];
    if (point) {
      ctx.fillText(point.day.slice(5), x(index), height - plot.bottom + 12);
    }
  });

  if (chartHoverIndex !== null) {
    const hoverIndex = Math.max(0, Math.min(points.length - 1, chartHoverIndex));
    drawDailyHoverTooltip(ctx, latestChartLayout, hoverIndex);
  }

  const latest = points[points.length - 1] || {};
  const maLegend = maPeriods
    .map((period) => `MA${period} ${text(latest.ma && latest.ma[period])}`)
    .join("，");
  els.chartLegend.textContent = `日线 ${text(chart.selected_day)}；${maLegend || "暂无均线"}；红涨绿跌，虚线为承接/压力`;
  els.chartHint.textContent = chart.hint || "";
}

function renderActiveChart() {
  if (activeChartView === "daily") {
    renderDailyChart(latestPayload && latestPayload.daily_chart);
    return;
  }
  renderIntradayChart(latestPayload && latestPayload.intraday_chart);
}

function setChartView(view) {
  activeChartView = view === "daily" ? "daily" : "intraday";
  chartHoverIndex = null;
  chartHoverSignal = null;
  els.chartViewButtons.forEach((button) => {
    const active = button.dataset.chartView === activeChartView;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  renderActiveChart();
}

function addPlanCard(container, labelText, valueText, detailText, tone, extraClass) {
  const card = document.createElement("div");
  card.className = `plan-card ${extraClass || ""}`.trim();

  const label = document.createElement("div");
  label.className = "label";
  label.textContent = labelText;

  const value = document.createElement("div");
  value.className = "value";
  value.textContent = valueText;
  if (tone) {
    value.classList.add(tone);
  }

  card.append(label, value);
  if (detailText) {
    const detail = document.createElement("div");
    detail.className = "plan-text";
    detail.textContent = detailText;
    card.appendChild(detail);
  }
  container.appendChild(card);
}

function renderPosition(position) {
  els.positionGrid.textContent = "";
  if (!position) {
    addPlanCard(els.positionGrid, "持仓", "--", "未配置成本价和持股数", "", "full");
    return;
  }

  const pnlTone = valueTone(position.actual_pnl !== undefined ? position.actual_pnl : position.pnl);
  addPlanCard(
    els.positionGrid,
    "实际股数",
    `${text(position.actual_shares !== undefined ? position.actual_shares : position.shares)} 股`,
    `基础 ${text(position.shares)} 股，日期 ${text(position.trade_day)}`,
    ""
  );
  addPlanCard(
    els.positionGrid,
    "实际市值",
    text(position.actual_market_value || position.market_value),
    `当前价 ${text(latestPayload && latestPayload.quote && latestPayload.quote.price)}，基础市值 ${text(position.market_value)}`,
    ""
  );
  addPlanCard(
    els.positionGrid,
    "实际成本",
    text(position.actual_cost_price || position.cost_price),
    `成本额 ${text(position.actual_cost_value || position.cost_value)}`,
    ""
  );
  addPlanCard(
    els.positionGrid,
    "实际盈亏",
    signedText(position.actual_pnl !== undefined ? position.actual_pnl : position.pnl),
    signedText(position.actual_pnl_percent !== undefined ? position.actual_pnl_percent : position.pnl_percent, "%"),
    pnlTone
  );
  addPlanCard(
    els.positionGrid,
    "可用现金",
    text(position.actual_cash),
    `初始 ${text(position.available_cash)}，当日净现金 ${signedText(position.cash_change)}`,
    valueTone(position.cash_change)
  );
  addPlanCard(
    els.positionGrid,
    "股票+现金",
    text(position.total_assets),
    `实际市值 ${text(position.actual_market_value || position.market_value)} + 现金 ${text(position.actual_cash)}`,
    ""
  );
}

function shortTime(value) {
  if (!value) {
    return "--";
  }
  const raw = String(value);
  return raw.length >= 16 ? raw.slice(11, 16) : raw;
}

function valueTone(value) {
  const number = numberValue(value);
  if (number === null || number === 0) {
    return "flat";
  }
  return number > 0 ? "up" : "down";
}

function tradeDetails(data, side) {
  const trades = Array.isArray(data.trades) ? data.trades.filter((trade) => trade.side === side) : [];
  if (!trades.length) {
    if (side === "sell" && data.sell_price) {
      return `S ${text(data.sell_shares)}股 @ ${text(data.sell_price)} · ${shortTime(data.sell_time)}`;
    }
    if (side === "buy" && data.buy_price) {
      return `B1 ${text(data.buy_shares)}股 @ ${text(data.buy_price)} · ${shortTime(data.buy_time)}`;
    }
    return side === "sell" ? "未触达先卖价" : "未形成买回价";
  }
  return trades
    .map((trade) => `${trade.label || (side === "sell" ? "S" : "B")} ${text(trade.shares)}股 @ ${text(trade.price)} · ${shortTime(trade.time)}`)
    .join("；");
}

function manualExecutionSummary(payload) {
  const trades = Array.isArray(payload.manual_trades) ? payload.manual_trades : [];
  if (!trades.length) {
    return null;
  }
  const summary = payload.manual_trade_summary || {};
  const quote = payload.quote || {};
  return {
    trades: trades.map((trade) => ({
      side: trade.side,
      label: trade.side === "sell" ? "实卖" : "实买",
      shares: trade.shares,
      price: trade.price,
      time: trade.time,
      amount: trade.amount
    })),
    sell_shares: summary.sell_shares || 0,
    buy_shares: summary.buy_shares || 0,
    t_shares: summary.matched_t_shares || 0,
    cash_label: "实际现金",
    projected_closing_cash: summary.actual_cash || (payload.position && payload.position.actual_cash),
    cash_target: payload.today_strategy && payload.today_strategy.cash_target,
    net_cash_flow: summary.net_cash_flow,
    t_profit: summary.realized_t_profit,
    t_profit_status: summary.matched_t_shares ? "实际成交已配对" : "实际成交未配对",
    stock_change: quote.change,
    stock_change_percent: quote.change_percent,
    position_today_change: summary.day_actual_profit,
    current_position_value: summary.actual_market_value,
    previous_close_position_value: summary.previous_close_position_value,
    today_sell_cash: summary.sell_cash,
    today_buy_cash: summary.buy_cash,
    ending_shares: summary.actual_holding_shares,
    holding_shares: summary.holding_shares
  };
}

function renderExecutionSummary(summary) {
  const data = summary || {};
  const sellShares = data.sell_shares !== undefined ? data.sell_shares : data.sell_trades ? data.t_shares : 0;
  const buyShares = data.buy_shares !== undefined ? data.buy_shares : data.buy_trades ? data.t_shares : 0;
  els.summarySellTrades.textContent = `${text(sellShares)} 股`;
  els.summarySellDetail.textContent = tradeDetails(data, "sell");

  els.summaryBuyTrades.textContent = `${text(buyShares)} 股`;
  els.summaryBuyDetail.textContent = tradeDetails(data, "buy");

  els.summaryTShares.textContent = `${text(data.t_shares)} 股`;
  els.summaryCash.textContent = data.projected_closing_cash
    ? `${data.cash_label || "预计现金"} ${text(data.projected_closing_cash)} · 目标 ${text(data.cash_target)} · 净现金 ${signedText(data.net_cash_flow)}`
    : `释放 ${text(data.cash_released)} · 买入 ${text(data.cash_used)} · 净现金 ${signedText(data.net_cash_flow)}`;

  els.summaryTProfit.textContent = signedText(data.t_profit);
  setTone(els.summaryTProfit, valueTone(data.t_profit));
  if (data.sell_price && data.buy_price) {
    els.summaryTProfitDetail.textContent = data.trade_sequence === "buy_first"
      ? `B ${text(data.buy_price)} -> S ${text(data.sell_price)} · ${text(data.t_profit_status)}`
      : `S ${text(data.sell_price)} -> B ${text(data.buy_price)} · ${text(data.t_profit_status)}`;
  } else if (data.floating_t_profit_basis === "buy_to_current" && data.buy_price) {
    els.summaryTProfitDetail.textContent = `B ${text(data.buy_price)} -> 当前 ${text(data.floating_reference_price)} · ${text(data.t_profit_status)}`;
  } else if (data.floating_t_profit_basis === "sell_to_current" && data.sell_price) {
    els.summaryTProfitDetail.textContent = `S ${text(data.sell_price)} -> 当前 ${text(data.floating_reference_price)} · ${text(data.t_profit_status)}`;
  } else {
    els.summaryTProfitDetail.textContent = text(data.t_profit_status);
  }

  els.summaryStockChange.textContent = `${signedText(data.stock_change)} / ${signedText(data.stock_change_percent, "%")}`;
  setTone(els.summaryStockChange, valueTone(data.stock_change));
  els.summaryStockChangeDetail.textContent = "所选日单股涨跌，来自行情源";

  els.summaryPositionChange.textContent = signedText(data.position_today_change);
  setTone(els.summaryPositionChange, valueTone(data.position_today_change));
  els.summaryPositionDetail.textContent = data.ending_shares !== undefined
    ? `当前市值 ${text(data.current_position_value)} - 昨收市值 ${text(data.previous_close_position_value)} + 卖出 ${text(data.today_sell_cash)} - 买入 ${text(data.today_buy_cash)}`
    : `${text(data.holding_shares)} 股按所选日涨跌估算`;
}

function signedShareText(value) {
  const number = numberValue(value);
  if (number === null) {
    return "--";
  }
  const sign = number > 0 ? "+" : "";
  return `${sign}${Math.round(number)} 股`;
}

function sideText(side) {
  return side === "sell" ? "卖出" : "买入";
}

function sideTone(side) {
  return side === "sell" ? "up" : "down";
}

function pad2(value) {
  return String(value).padStart(2, "0");
}

function defaultManualTradeTime() {
  const parts = shanghaiTimeParts();
  const nowSeconds = parts.hour * 3600 + parts.minute * 60 + parts.second;
  const openSeconds = 9 * 3600 + 30 * 60;
  const closeSeconds = 15 * 3600;
  if (nowSeconds < openSeconds || nowSeconds >= closeSeconds) {
    return "09:30";
  }
  return `${pad2(parts.hour)}:${pad2(parts.minute)}`;
}

function syncManualTradeDefaults(payload) {
  const quote = payload.quote || {};
  const nextPrice = quote.price ? String(quote.price) : "";
  if (nextPrice && (!els.manualPrice.value || els.manualPrice.value === lastDefaultManualPrice)) {
    els.manualPrice.value = nextPrice;
    lastDefaultManualPrice = nextPrice;
  }

  const nextTime = defaultManualTradeTime();
  if (!els.manualTime.value || els.manualTime.value === lastDefaultManualTime) {
    els.manualTime.value = nextTime;
    lastDefaultManualTime = nextTime;
  }
}

function setManualSide(side) {
  const nextSide = side === "sell" ? "sell" : "buy";
  els.manualSide.value = nextSide;
  els.manualSideButtons.forEach((button) => {
    const active = button.dataset.manualSide === nextSide;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
}

function renderManualTrades(payload) {
  const summary = payload.manual_trade_summary || {};
  const trades = Array.isArray(payload.manual_trades) ? payload.manual_trades : [];
  const chart = payload.intraday_chart || {};
  const tradeDay = chart.trade_day || selectedTradeDay || "--";

  els.manualTradeStatus.textContent = `${tradeDay} 已录入 ${trades.length} 笔实际成交`;
  syncManualTradeDefaults(payload);

  els.manualSummaryGrid.textContent = "";
  addPlanCard(
    els.manualSummaryGrid,
    "实际股数",
    `${text(summary.actual_holding_shares !== undefined ? summary.actual_holding_shares : summary.holding_shares)} 股`,
    `原始 ${text(summary.holding_shares)} 股，净变动 ${signedShareText(summary.net_share_change)}，市值 ${text(summary.actual_market_value)}`,
    ""
  );
  addPlanCard(
    els.manualSummaryGrid,
    "实际当日盈亏",
    signedText(summary.day_actual_profit),
    `当前市值 ${text(summary.actual_market_value)} - 昨收市值 ${text(summary.previous_close_position_value)} + 卖出 ${text(summary.sell_cash)} - 买入 ${text(summary.buy_cash)}`,
    valueTone(summary.day_actual_profit)
  );
  addPlanCard(
    els.manualSummaryGrid,
    "手动做T盈亏",
    signedText(summary.realized_t_profit),
    `价差 ${signedText(summary.gross_t_profit)}，费用 ${text(summary.t_fees)}；卖出均价 ${text(summary.average_sell_price)}，买入均价 ${text(summary.average_buy_price)}`,
    valueTone(summary.realized_t_profit)
  );
  addPlanCard(
    els.manualSummaryGrid,
    "实际成本",
    text(summary.actual_cost_price),
    `净投入 ${text(summary.actual_cost_value)}`,
    ""
  );
  addPlanCard(
    els.manualSummaryGrid,
    "实际盈亏",
    signedText(summary.actual_pnl),
    signedText(summary.actual_pnl_percent, "%"),
    valueTone(summary.actual_pnl)
  );
  addPlanCard(
    els.manualSummaryGrid,
    "成交现金",
    signedText(summary.net_cash_flow),
    `卖出 ${text(summary.sell_cash)}，买入 ${text(summary.buy_cash)}`,
    valueTone(summary.net_cash_flow)
  );
  addPlanCard(
    els.manualSummaryGrid,
    "未配对",
    `${text(summary.unmatched_sell_shares)} / ${text(summary.unmatched_buy_shares)} 股`,
    "左侧为已卖未买回，右侧为已买未配对",
    ""
  );

  els.manualTradeList.textContent = "";
  if (!trades.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "暂无手动成交。录入实际买卖后，这里会统计真实仓位和实际做T收益。";
    els.manualTradeList.appendChild(empty);
    return;
  }

  trades.forEach((trade) => {
    const row = document.createElement("div");
    row.className = "manual-trade-row";

    const side = document.createElement("div");
    side.className = `value ${sideTone(trade.side)}`;
    side.textContent = sideText(trade.side);

    const info = document.createElement("div");
    info.className = "execution-detail";
    info.textContent = `${shortTime(trade.time)} · 金额 ${text(trade.amount)}${trade.note ? ` · ${trade.note}` : ""}`;

    const priceInput = document.createElement("input");
    priceInput.className = "manual-row-input";
    priceInput.type = "number";
    priceInput.min = "0";
    priceInput.step = "0.01";
    priceInput.value = trade.price || "";
    priceInput.placeholder = "价格";
    priceInput.setAttribute("aria-label", `${sideText(trade.side)}成交价格`);

    const sharesInput = document.createElement("input");
    sharesInput.className = "manual-row-input";
    sharesInput.type = "number";
    sharesInput.min = "100";
    sharesInput.step = "100";
    sharesInput.value = trade.shares || "";
    sharesInput.placeholder = "股数";
    sharesInput.setAttribute("aria-label", `${sideText(trade.side)}成交股数`);

    const saveButton = document.createElement("button");
    saveButton.className = "small-button";
    saveButton.type = "button";
    saveButton.textContent = "保存";
    saveButton.addEventListener("click", () => updateManualTrade(trade.id, priceInput.value, sharesInput.value));

    [priceInput, sharesInput].forEach((input) => {
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          updateManualTrade(trade.id, priceInput.value, sharesInput.value);
        }
      });
    });

    const deleteButton = document.createElement("button");
    deleteButton.className = "small-button danger";
    deleteButton.type = "button";
    deleteButton.textContent = "删除";
    deleteButton.addEventListener("click", () => deleteManualTrade(trade.id));

    const actions = document.createElement("div");
    actions.className = "manual-trade-actions";
    actions.append(saveButton, deleteButton);

    row.append(side, info, priceInput, sharesInput, actions);
    els.manualTradeList.appendChild(row);
  });
}

function renderTradeDayOptions(days, currentDay) {
  const items = Array.isArray(days) ? days : [];
  const nextValue = currentDay || selectedTradeDay || "";
  els.tradeDaySelect.textContent = "";
  items.forEach((item) => {
    const option = document.createElement("option");
    option.value = item.date;
    option.textContent = `${item.label || item.date}${item.has_points ? "" : " 无分钟线"}`;
    option.disabled = !item.has_points;
    option.selected = item.date === nextValue;
    els.tradeDaySelect.appendChild(option);
  });
  if (nextValue && !items.some((item) => item.date === nextValue)) {
    const option = document.createElement("option");
    option.value = nextValue;
    option.textContent = nextValue;
    option.selected = true;
    els.tradeDaySelect.appendChild(option);
  }
  selectedTradeDay = nextValue || selectedTradeDay;
}

function strategyRange(zone) {
  return `${text(zone && zone.low)} - ${text(zone && zone.high)}`;
}

function signalSummary(strategy) {
  const signals = strategy && Array.isArray(strategy.signals) ? strategy.signals : [];
  if (!signals.length) {
    return "今日暂无完整触达信号";
  }
  return signals
    .map((signal) => `${signal.label} ${text(signal.time).slice(11, 16)} ${text(signal.price)} ${text(signal.volume_state)}`)
    .join("，");
}

function signalForLabel(strategy, label) {
  const signals = strategy && Array.isArray(strategy.signals) ? strategy.signals : [];
  return signals.find((signal) => signal.label === label);
}

function todayZoneLabel(base, strategy, label) {
  const signal = signalForLabel(strategy, label);
  if (!signal || !signal.touched) {
    return `${base}（计划/未触达）`;
  }
  return `${base}（已触达）`;
}

function todayZoneDetail(strategy, label, fallback) {
  const signal = signalForLabel(strategy, label);
  if (!signal || !signal.touched) {
    return `计划区间，当前未触达。${fallback || ""}`;
  }
  return `${text(signal.time).slice(11, 16)} 已触达 ${text(signal.price)}。${fallback || ""}`;
}

function renderTPlan(todayStrategy, plan) {
  els.tPlanGrid.textContent = "";
  if (!todayStrategy && !plan) {
    addPlanCard(els.tPlanGrid, "做 T 计划", "--", "未配置持仓，无法生成 T 仓测算", "", "full");
    return;
  }

  if (todayStrategy) {
    const todayEstimated = todayStrategy.estimated_after_t || {};
    const todaySummary = todayStrategy.execution_summary || {};
    const todayHybrid = todayStrategy.mode === "hybrid";
    const todayDowntrend = Boolean(todayStrategy.downtrend_defense);
    addPlanCard(
      els.tPlanGrid,
      `${todayDowntrend ? "分时防守T" : todayHybrid ? "分时正反T" : "分时反T"} ${text(todayStrategy.strategy_date)}`,
      todayStrategy.style || "--",
      todayStrategy.daily_bias || "",
      "",
      "full"
    );
    addPlanCard(
      els.tPlanGrid,
      "今日T仓",
      `成本 ${text(todayEstimated.estimated_cost_price)}`,
      todayHybrid
        ? `底仓 ${text(todayStrategy.core_shares)} 股，可T ${text(todayStrategy.tradeable_shares)} 股；卖出 ${text(todayStrategy.reverse_t_shares)} 股，买回 ${text(todayStrategy.reverse_buyback_shares)} 股；预计现金 ${text(todayStrategy.projected_closing_cash)}`
        : `${text(todayStrategy.t_ratio_percent, "%")}，${text(todayStrategy.funding_label)}约 ${text(todayStrategy.funding_value)}`,
      ""
    );
    addPlanCard(els.tPlanGrid, todayZoneLabel(todayHybrid ? "先涨卖区 S" : "先卖区 S", todayStrategy, "S"), strategyRange(todayStrategy.sell_zone), todayZoneDetail(todayStrategy, "S", todayStrategy.sell_trigger), "up", "wide");
    addPlanCard(els.tPlanGrid, todayZoneLabel(todayHybrid ? todayDowntrend ? "卖后买回观察 B" : "先跌现金买区 B" : "买回区 B", todayStrategy, "B"), strategyRange(todayStrategy.buy_zone), todayZoneDetail(todayStrategy, "B", todayStrategy.buy_trigger), "green");
    addPlanCard(els.tPlanGrid, todayZoneLabel(todayHybrid ? todayDowntrend ? "防守二买观察 B2" : "卖后买回区 B2" : "补买区 B2", todayStrategy, "B2"), strategyRange(todayStrategy.second_buy_zone), todayZoneDetail(todayStrategy, "B2", todayStrategy.second_buy_trigger), "green", "wide");
    addPlanCard(els.tPlanGrid, "触达与量能", signalSummary(todayStrategy), todayStrategy.failure_rule || "", "", "full");
    addPlanCard(
      els.tPlanGrid,
      todayDowntrend ? "防守T测算" : todayHybrid ? "正反T测算" : "反T测算",
      `成本约 ${text(todayEstimated.estimated_cost_price)}`,
      `价差 ${text(todayStrategy.spread_percent, "%")}；做T收益 ${text(todaySummary.t_profit || todayEstimated.gross_profit)}；净股数 ${signedShareText(todaySummary.net_share_change)}；现金差额 ${signedText(todayStrategy.cash_target_gap)}；每股降 ${text(todayEstimated.cost_reduction_per_share)}。${todayEstimated.assumption || ""}`,
      "",
      "full"
    );
  }

  if (!plan) {
    return;
  }

  const buyRange = strategyRange(plan.buy_zone);
  const secondBuyRange = strategyRange(plan.second_buy_zone);
  const sellRange = strategyRange(plan.sell_zone);
  const strongSellRange = strategyRange(plan.strong_sell_zone);
  const estimated = plan.estimated_after_t || {};
  const hybrid = plan.mode === "hybrid";
  const sellFirst = plan.mode === "sell_first" || hybrid;
  const downtrend = Boolean(plan.downtrend_defense);
  const hybridScaleDetail = hybrid
    ? `底仓 ${text(plan.core_shares)} 股不动，可T ${text(plan.tradeable_shares)} 股；现金可买 ${text(plan.cash_buy_shares)} 股；反T买回 ${text(plan.reverse_buyback_shares)} 股`
    : `${text(plan.t_ratio_percent, "%")}，${text(plan.funding_label)}约 ${text(plan.funding_value)}`;

  addPlanCard(
    els.tPlanGrid,
    `次日计划 ${text(plan.strategy_date)}`,
    plan.style || "--",
    plan.daily_bias || "",
    "",
    "wide"
  );
  addPlanCard(
    els.tPlanGrid,
    "次日T仓规模",
    hybrid ? `${text(plan.reverse_t_shares)} / ${text(plan.aggressive_t_shares)} 股` : `${text(plan.t_shares)} 股`,
    hybridScaleDetail,
    ""
  );
  if (hybrid) {
    addPlanCard(
      els.tPlanGrid,
      downtrend ? "现金T防守" : "现金T额度",
      `${text(plan.cash_buy_shares)} 股`,
      `现金 ${text(plan.available_cash)}，保留目标 ${text(plan.cash_target)}，可动用余量 ${text(plan.cash_excess)}；买入约 ${text(plan.cash_buy_cost)}，若卖出回款约 ${text(plan.cash_sell_value)}，预计剩余现金 ${text(plan.projected_cash_after_cash_t)}`,
      "green",
      "wide"
    );
    addPlanCard(
      els.tPlanGrid,
      "底仓倒T额度",
      `${text(plan.reverse_t_shares)} 股`,
      `底仓 ${text(plan.core_shares)} 股不动，可T上限 ${text(plan.max_t_shares)} 股，计划买回 ${text(plan.reverse_buyback_shares)} 股；预计收盘现金 ${text(plan.projected_cash_after_reverse_t)}，收益 ${text(plan.reverse_t_profit)}`,
      "up"
    );
    addPlanCard(els.tPlanGrid, "先涨倒T卖区", sellRange, plan.sell_trigger || "", "up", "wide");
    addPlanCard(els.tPlanGrid, downtrend ? "卖后买回观察区" : "先跌现金买区", buyRange, plan.buy_trigger || "", "green");
  } else if (sellFirst) {
    addPlanCard(els.tPlanGrid, "次日先卖区", sellRange, plan.sell_trigger || "", "up", "wide");
    addPlanCard(els.tPlanGrid, downtrend ? "次日防守买回区" : "次日买回区", buyRange, plan.buy_trigger || "", "green");
  } else {
    addPlanCard(els.tPlanGrid, "次日第一低吸区", buyRange, plan.buy_trigger || "", "green", "wide");
    addPlanCard(els.tPlanGrid, "次日T出区", sellRange, plan.sell_trigger || "", "up");
  }
  addPlanCard(els.tPlanGrid, downtrend ? "防守二买观察区" : hybrid ? "卖后买回区 B2" : sellFirst ? "次日补买区" : "次日第二低吸区", secondBuyRange, plan.second_buy_trigger || "", "green", "wide");
  addPlanCard(els.tPlanGrid, hybrid ? "强压力上限" : sellFirst ? "次日卖飞风险线" : "次日强反抽卖区", strongSellRange, plan.strong_sell_trigger || "", sellFirst ? "down" : "up");
  addPlanCard(els.tPlanGrid, downtrend ? "防守T纪律" : hybrid ? "正反T纪律" : sellFirst ? "次日倒T纪律" : "次日失败线", text(plan.stop_line), plan.failure_rule || "", "down", "wide");
  addPlanCard(
    els.tPlanGrid,
    downtrend ? "次日防守T测算" : hybrid ? "次日倒T测算" : "次日单次T测算",
    `成本约 ${text(estimated.estimated_cost_price)}`,
    `价差 ${text(plan.spread_percent, "%")}；毛收益 ${text(estimated.gross_profit)}；每股降 ${text(estimated.cost_reduction_per_share)}。${estimated.assumption || ""}`,
    "",
    "full"
  );
}

function renderLevels(container, levels, emptyText) {
  container.textContent = "";
  if (!levels || levels.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = emptyText;
    container.appendChild(empty);
    return;
  }

  levels.forEach((level) => {
    const row = document.createElement("div");
    row.className = "level";

    const name = document.createElement("div");
    name.className = "level-name";
    name.textContent = level.label || "--";

    const price = document.createElement("div");
    price.className = "level-price";
    price.textContent = text(level.price);

    const distance = document.createElement("div");
    distance.className = "level-distance";
    distance.textContent = `距离 ${text(level.distance_percent, "%")}`;

    row.append(name, price, distance);
    container.appendChild(row);
  });
}

function renderMa(technical) {
  els.maGrid.textContent = "";
  if (!technical || !technical.ma) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = "暂无均线数据";
    els.maGrid.appendChild(empty);
    return;
  }

  Object.keys(technical.ma).sort((a, b) => Number(a) - Number(b)).forEach((period) => {
    const item = document.createElement("div");
    item.className = "ma-item";

    const label = document.createElement("div");
    label.className = "label";
    label.textContent = `MA${period}`;

    const value = document.createElement("div");
    value.className = "value";
    value.textContent = text(technical.ma[period]);

    const direction = document.createElement("div");
    direction.className = "subline";
    direction.textContent = technical.ma_direction && technical.ma_direction[period] ? technical.ma_direction[period] : "--";

    item.append(label, value, direction);
    els.maGrid.appendChild(item);
  });
}

function renderFlags(analysis) {
  els.flagList.textContent = "";
  const rows = [];
  (analysis.risk_flags || []).forEach((item) => rows.push({ text: item, tone: "red" }));
  (analysis.strength_flags || []).forEach((item) => rows.push({ text: item, tone: "green" }));
  if (rows.length === 0) {
    rows.push({ text: "暂无明显风险或强势信号", tone: "" });
  }

  rows.forEach((row) => {
    const item = document.createElement("div");
    item.className = `flag-item ${row.tone || ""}`;
    item.textContent = row.text;
    els.flagList.appendChild(item);
  });
}

function renderErrors(payload) {
  const messages = [];
  if (payload.errors && payload.errors.length) {
    messages.push(...payload.errors);
  }
  if (payload.status === "error" && payload.message) {
    messages.push(payload.message);
  }
  els.errorBox.hidden = messages.length === 0;
  els.errorBox.textContent = messages.join("；");
}

function render(payload) {
  latestPayload = payload;
  const quote = payload.quote || {};
  const analysis = payload.analysis || {};
  const technical = payload.technical || null;
  const tone = priceClass(quote.change_percent);

  document.title = `${quote.symbol || "600821"} 收盘监控`;
  els.stockTitle.textContent = `${quote.name || "金开新能"} ${quote.symbol || "sh600821"}`;
  els.stockMeta.textContent = `行情时间 ${text(quote.quote_time)} · 更新 ${text(payload.generated_at)}`;

  els.price.textContent = text(quote.price);
  setTone(els.price, tone);
  els.change.textContent = `${text(quote.change)} / ${text(quote.change_percent, "%")}`;
  setTone(els.change, tone);

  els.openPrice.textContent = text(quote.open_price);
  els.highPrice.textContent = text(quote.high);
  els.lowPrice.textContent = text(quote.low);
  els.prevClose.textContent = text(quote.previous_close);
  els.turnover.textContent = text(quote.turnover_rate, "%");
  els.volume.textContent = formatVolume(quote.volume);
  els.volumeRatio.textContent = technical && technical.volume_ratio ? text(technical.volume_ratio, "x") : "--";
  els.source.textContent = text(quote.source);

  els.phaseTag.textContent = text(analysis.phase);
  els.postureTag.textContent = text(analysis.posture);
  setTone(els.postureTag, analysis.posture && analysis.posture.includes("风险") ? "red" : analysis.posture && analysis.posture.includes("持有") ? "green" : "amber");
  els.decisionTitle.textContent = analysis.posture || "等待分析";
  els.decisionText.textContent = analysis.action || "行情返回后生成承接位、压力位和条件化卖出提示。";
  els.defenseLine.textContent = text(analysis.defense_line);
  els.takeProfitLine.textContent = text(analysis.take_profit_line);

  renderTradeDayOptions(payload.available_intraday_days, payload.intraday_chart && payload.intraday_chart.trade_day);
  renderExecutionSummary(payload.execution_summary || (payload.today_strategy && payload.today_strategy.execution_summary));
  renderManualTrades(payload);
  renderPosition(payload.position);
  renderTPlan(payload.today_strategy, payload.t_plan);
  renderActiveChart();
  renderLevels(els.supportList, analysis.support_levels, "暂无可用承接位");
  renderLevels(els.resistanceList, analysis.resistance_levels, "暂无可用压力位");
  renderMa(technical);
  renderFlags(analysis);
  renderErrors(payload);
}

async function loadSnapshot(force, tradeDay) {
  els.refreshBtn.disabled = true;
  els.status.textContent = "正在刷新行情";
  try {
    const params = new URLSearchParams();
    if (force) {
      params.set("force", "1");
    }
    if (tradeDay) {
      params.set("trade_day", tradeDay);
    }
    const query = params.toString();
    const url = query ? `/api/snapshot?${query}` : "/api/snapshot";
    const response = await fetch(url, { cache: "no-store" });
    const payload = await response.json();
    if ((!response.ok || payload.status === "error") && !payload.quote) {
      throw new Error(payload.message || `HTTP ${response.status}`);
    }
    render(payload);
    updateRefreshStatus();
  } catch (error) {
    els.errorBox.hidden = false;
    els.errorBox.textContent = error.message || String(error);
    els.status.textContent = "刷新失败";
  } finally {
    els.refreshBtn.disabled = false;
  }
}

function activeTradeDay() {
  return latestPayload && latestPayload.intraday_chart && latestPayload.intraday_chart.trade_day
    ? latestPayload.intraday_chart.trade_day
    : selectedTradeDay;
}

async function postManualTrade(body) {
  const response = await fetch("/api/manual-trades", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  const payload = await response.json();
  if (!response.ok || payload.status === "error") {
    throw new Error(payload.message || `HTTP ${response.status}`);
  }
  render(payload);
  updateRefreshStatus();
}

async function deleteManualTrade(id) {
  const tradeDay = activeTradeDay();
  if (!tradeDay || !id) {
    return;
  }
  els.manualTradeStatus.textContent = "正在删除成交";
  try {
    await postManualTrade({ action: "delete", trade_day: tradeDay, id });
  } catch (error) {
    els.errorBox.hidden = false;
    els.errorBox.textContent = error.message || String(error);
    els.manualTradeStatus.textContent = "删除失败";
  }
}

async function updateManualTrade(id, priceValue, sharesValue) {
  const tradeDay = activeTradeDay();
  const price = numberValue(priceValue);
  const shares = Number.parseInt(sharesValue, 10);
  if (!tradeDay || !id || price === null || price <= 0 || !Number.isFinite(shares) || shares <= 0) {
    els.manualTradeStatus.textContent = "请填写有效的价格和股数";
    return;
  }
  els.manualTradeStatus.textContent = "正在保存修改";
  try {
    await postManualTrade({
      action: "update",
      trade_day: tradeDay,
      id,
      price: priceValue,
      shares
    });
  } catch (error) {
    els.errorBox.hidden = false;
    els.errorBox.textContent = error.message || String(error);
    els.manualTradeStatus.textContent = "修改失败";
  }
}

els.refreshBtn.addEventListener("click", () => loadSnapshot(true, selectedTradeDay));
els.chartViewButtons.forEach((button) => {
  button.addEventListener("click", () => setChartView(button.dataset.chartView));
});
els.manualSideButtons.forEach((button) => {
  button.addEventListener("click", () => setManualSide(button.dataset.manualSide));
});
setManualSide(els.manualSide.value || "buy");
els.manualTradeForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const tradeDay = activeTradeDay();
  const price = numberValue(els.manualPrice.value);
  const shares = Number.parseInt(els.manualShares.value, 10);
  if (!tradeDay || price === null || price <= 0 || !Number.isFinite(shares) || shares <= 0) {
    els.manualTradeStatus.textContent = "请填写有效的日期、价格和股数";
    return;
  }
  els.manualTradeStatus.textContent = "正在保存成交";
  try {
    await postManualTrade({
      trade_day: tradeDay,
      side: els.manualSide.value,
      time: els.manualTime.value || "09:30",
      price: els.manualPrice.value,
      shares,
      note: els.manualNote.value
    });
    els.manualPrice.value = "";
    els.manualShares.value = "";
    els.manualNote.value = "";
    syncManualTradeDefaults(latestPayload || {});
  } catch (error) {
    els.errorBox.hidden = false;
    els.errorBox.textContent = error.message || String(error);
    els.manualTradeStatus.textContent = "保存失败";
  }
});
els.tradeDaySelect.addEventListener("change", () => {
  selectedTradeDay = els.tradeDaySelect.value;
  chartHoverIndex = null;
  chartHoverSignal = null;
  if (refreshIntervalId) {
    window.clearInterval(refreshIntervalId);
    refreshIntervalId = null;
  }
  if (refreshTimeoutId) {
    window.clearTimeout(refreshTimeoutId);
    refreshTimeoutId = null;
  }
  loadSnapshot(true, selectedTradeDay).then(scheduleAutoRefresh);
});
els.intradayChart.addEventListener("mousemove", (event) => {
  if (!latestPayload || !latestChartLayout) {
    return;
  }
  const rect = els.intradayChart.getBoundingClientRect();
  const mouseX = event.clientX - rect.left;
  const mouseY = event.clientY - rect.top;
  const { points, signals, pricePlot, volumePlot, step, x, xForTime, xPositions, y, type } = latestChartLayout;
  const left = pricePlot.left;
  const right = rect.width - pricePlot.right;
  const top = pricePlot.top;
  const bottom = volumePlot.bottom;
  if (mouseX < left || mouseX > right || mouseY < top || mouseY > bottom) {
    if (chartHoverIndex !== null || chartHoverSignal !== null) {
      chartHoverIndex = null;
      chartHoverSignal = null;
      renderActiveChart();
    }
    return;
  }
  if (type === "daily") {
    const nextIndex = Math.max(0, Math.min(points.length - 1, Math.floor((mouseX - left) / step)));
    if (nextIndex !== chartHoverIndex || chartHoverSignal !== null) {
      chartHoverIndex = nextIndex;
      chartHoverSignal = null;
      renderActiveChart();
    }
    return;
  }
  let hoveredSignal = null;
  let hoveredSignalIndex = null;
  let hoveredDistance = Infinity;
  (signals || []).forEach((signal) => {
    const price = numberValue(signal.trade_price || signal.price);
    if (price === null) {
      return;
    }
    let index = points.findIndex((point) => point.time === signal.time);
    if (index < 0) {
      index = points.length - 1;
    }
    const signalX = signal.manual && xForTime ? xForTime(signal.time) : x(index);
    const dx = mouseX - signalX;
    const dy = mouseY - y(price);
    const distance = Math.sqrt(dx * dx + dy * dy);
    if (distance <= 18 && distance < hoveredDistance) {
      hoveredSignal = signal;
      hoveredSignalIndex = index;
      hoveredDistance = distance;
    }
  });
  const nextIndex = hoveredSignal
    ? hoveredSignalIndex
    : nearestIndexByX(xPositions || [], mouseX);
  if (nextIndex !== chartHoverIndex || signalKey(hoveredSignal) !== signalKey(chartHoverSignal)) {
    chartHoverIndex = nextIndex;
    chartHoverSignal = hoveredSignal;
    renderActiveChart();
  }
});
els.intradayChart.addEventListener("mouseleave", () => {
  if (chartHoverIndex !== null || chartHoverSignal !== null) {
    chartHoverIndex = null;
    chartHoverSignal = null;
    if (latestPayload) {
      renderActiveChart();
    }
  }
});
window.addEventListener("resize", () => {
  if (latestPayload) {
    renderActiveChart();
  }
});

function shanghaiTimeParts() {
  const formatter = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit"
  });
  const parts = {};
  formatter.formatToParts(new Date()).forEach((part) => {
    if (part.type !== "literal") {
      parts[part.type] = Number(part.value);
    }
  });
  return parts;
}

function autoRefreshState() {
  const parts = shanghaiTimeParts();
  const nowSeconds = parts.hour * 3600 + parts.minute * 60 + parts.second;
  const startSeconds = 9 * 3600 + 20 * 60;
  const endSeconds = 15 * 3600 + 5 * 60;
  const active = nowSeconds >= startSeconds && nowSeconds <= endSeconds;
  let secondsUntilStart = startSeconds - nowSeconds;
  if (secondsUntilStart <= 0) {
    secondsUntilStart += 24 * 3600;
  }
  return { active, secondsUntilStart };
}

function formatWait(seconds) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.ceil((seconds % 3600) / 60);
  if (hours <= 0) {
    return `${minutes}分钟`;
  }
  return `${hours}小时${minutes}分钟`;
}

function updateRefreshStatus() {
  if (latestPayload && latestPayload.intraday_chart && latestPayload.intraday_chart.is_history) {
    els.status.textContent = `正在查看 ${selectedTradeDay} 分时回放，不自动刷新`;
    return;
  }
  const state = autoRefreshState();
  if (state.active) {
    els.status.textContent = `已更新，${Math.round(REFRESH_MS / 1000)}秒后自动刷新`;
  } else {
    els.status.textContent = `已显示最新数据，自动刷新将在 09:20 左右开始`;
  }
}

function startAutoRefreshLoop() {
  if (refreshIntervalId) {
    return;
  }
  refreshIntervalId = window.setInterval(() => {
    if (autoRefreshState().active) {
      loadSnapshot(false, selectedTradeDay);
    } else {
      window.clearInterval(refreshIntervalId);
      refreshIntervalId = null;
      scheduleAutoRefresh();
    }
  }, REFRESH_MS);
}

function scheduleAutoRefresh() {
  if (refreshTimeoutId) {
    window.clearTimeout(refreshTimeoutId);
    refreshTimeoutId = null;
  }
  if (latestPayload && latestPayload.intraday_chart && latestPayload.intraday_chart.is_history) {
    els.status.textContent = `正在查看 ${selectedTradeDay} 分时回放，不自动刷新`;
    return;
  }
  const state = autoRefreshState();
  if (state.active) {
    startAutoRefreshLoop();
    return;
  }
  const waitMs = Math.max(1000, state.secondsUntilStart * 1000);
  els.status.textContent = `已显示最新数据，自动刷新将在约 ${formatWait(state.secondsUntilStart)} 后开始`;
  refreshTimeoutId = window.setTimeout(() => {
    refreshTimeoutId = null;
    loadSnapshot(true, selectedTradeDay);
    startAutoRefreshLoop();
  }, waitMs);
}

loadSnapshot(true).then(scheduleAutoRefresh);
