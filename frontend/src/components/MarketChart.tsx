import { useMemo } from 'react';
import type { Candle } from '../lib/api';
import { formatCandleAxisTime } from '../lib/presentation';

const WIDTH = 1000;
const HEIGHT = 250;
const PAD = { top: 12, right: 8, bottom: 22, left: 8 };

export function MarketChart({ candles, interval }: { candles: Candle[]; interval: string }) {
  const chart = useMemo(() => {
    if (!candles.length) return null;
    const visible = candles.slice(-90);
    const lows = visible.map(c => Number(c.low));
    const highs = visible.map(c => Number(c.high));
    const rawMin = Math.min(...lows), rawMax = Math.max(...highs);
    const margin = (rawMax - rawMin || rawMax * 0.002 || 1) * 0.08;
    const min = rawMin - margin, max = rawMax + margin;
    const plotHeight = HEIGHT - PAD.top - PAD.bottom;
    const plotWidth = WIDTH - PAD.left - PAD.right;
    const slot = plotWidth / visible.length;
    const y = (price: number) => PAD.top + (max - price) / (max - min) * plotHeight;
    const bars = visible.map((c, i) => {
      const open = Number(c.open), close = Number(c.close);
      const x = PAD.left + i * slot + slot / 2;
      return { ...c, x, yOpen: y(open), yClose: y(close), yHigh: y(Number(c.high)), yLow: y(Number(c.low)), rising: close >= open };
    });
    const labels = [0, .25, .5, .75, 1].map(r => ({ y: PAD.top + r * plotHeight, label: (max - r * (max - min)).toLocaleString('en-US', { maximumFractionDigits: max < 1 ? 6 : 2 }) }));
    const timeLabels = [0, .25, .5, .75, 1].map(r => ({ x: PAD.left + r * plotWidth, label: formatCandleAxisTime(visible[Math.min(visible.length - 1, Math.floor(r * (visible.length - 1)))].time, interval) }));
    return { bars, labels, timeLabels, min, max, slot };
  }, [candles, interval]);

  if (!chart) return <div className="chart-empty"><span className="empty-icon">⌁</span><strong>Графік з’явиться після отримання даних</strong><span>Без інтернету ми не показуємо вигадані ціни.</span></div>;
  const candleWidth = Math.max(2, Math.min(9, chart.slot * .62));
  return <div className="chart-area"><svg className="candlestick-svg" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label="Японські свічки з публічних Binance Spot даних" preserveAspectRatio="none">
    {chart.labels.map(line => <g key={line.y}><line x1={PAD.left} x2={WIDTH - PAD.right} y1={line.y} y2={line.y} stroke="#202b3b" strokeDasharray="3 5"/><text x={WIDTH - PAD.right} y={line.y - 3} fill="#75839a" textAnchor="end" fontSize="10">{line.label}</text></g>)}
    {chart.bars.map((c, i) => {const color = c.rising ? '#00d49a' : '#ff627b'; const bodyY = Math.min(c.yOpen, c.yClose); const bodyHeight = Math.max(1.25, Math.abs(c.yClose - c.yOpen));return <g key={`${c.time}-${i}`}><title>{new Date(c.time*1000).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv'})} · O {c.open} · H {c.high} · L {c.low} · C {c.close}{c.closed?'':' · свічка формується'}</title><line x1={c.x} x2={c.x} y1={c.yHigh} y2={c.yLow} stroke={color} strokeWidth="1.15"/><rect x={c.x-candleWidth/2} y={bodyY} width={candleWidth} height={bodyHeight} rx=".6" fill={color} opacity={c.closed?'.92':'.45'}/></g>})}
    {chart.timeLabels.map(t=><text key={t.x} x={t.x} y={HEIGHT-4} fill="#75839a" textAnchor={t.x===PAD.left?'start':t.x>WIDTH/2?'end':'middle'} fontSize="10">{t.label}</text>)}
  </svg></div>;
}
