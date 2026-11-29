/* One-series time chart: 2px line, recessive grid, crosshair + tooltip on
 * hover, and a table view so the values never depend on the picture alone.
 * Replaces the original inline-SVG sparkline without adding a chart library. */
import { useMemo, useRef, useState, useEffect, useId } from "react";
import { useTranslation } from "react-i18next";
import { fmtNum, fmtTime } from "../lib/format";
import { localeOf } from "../i18n";

const H = 200;
const PAD = { top: 14, right: 14, bottom: 26, left: 44 };

function niceTicks(min, max, count = 4) {
  if (min === max) { min -= 1; max += 1; }
  const step0 = (max - min) / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) ?? step0;
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Number(v.toFixed(6)));
  return ticks;
}

export default function LineChart({ title, unit, points, digits = 1 }) {
  const { t, i18n } = useTranslation();
  const wrapRef = useRef(null);
  const [w, setW] = useState(560);
  const [hover, setHover] = useState(null);
  const [table, setTable] = useState(false);
  const gradId = `fill${useId().replace(/:/g, "")}`;

  useEffect(() => {
    const el = wrapRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(260, e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const data = useMemo(
    () => points.map((p) => ({ x: new Date(p.at).getTime(), y: Number(p.value), at: p.at })),
    [points]
  );

  const geo = useMemo(() => {
    if (data.length < 2) return null;
    const xs = data.map((d) => d.x), ys = data.map((d) => d.y);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    const ticks = niceTicks(Math.min(...ys), Math.max(...ys));
    const y0 = ticks[0], y1 = ticks[ticks.length - 1];
    const iw = w - PAD.left - PAD.right, ih = H - PAD.top - PAD.bottom;
    const sx = (x) => PAD.left + ((x - x0) / (x1 - x0 || 1)) * iw;
    const sy = (y) => PAD.top + ih - ((y - y0) / (y1 - y0 || 1)) * ih;
    const path = data.map((d, i) => `${i ? "L" : "M"}${sx(d.x).toFixed(1)},${sy(d.y).toFixed(1)}`).join("");
    const area = `${path}L${sx(x1).toFixed(1)},${sy(y0).toFixed(1)}L${sx(x0).toFixed(1)},${sy(y0).toFixed(1)}Z`;
    const xTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => x0 + f * (x1 - x0));
    return { sx, sy, path, area, ticks, xTicks };
  }, [data, w]);

  function onMove(e) {
    if (!geo) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - rect.left) / rect.width) * w;
    let best = 0, bestD = Infinity;
    data.forEach((d, i) => { const dd = Math.abs(geo.sx(d.x) - px); if (dd < bestD) { bestD = dd; best = i; } });
    setHover(best);
  }

  const last = data[data.length - 1];
  const hv = hover != null ? data[hover] : null;
  const lang = i18n.language;

  return (
    <figure className="chart" ref={wrapRef}>
      <figcaption className="chart-head">
        <span className="chart-title">{title}</span>
        {last && (
          <span className="chart-now">
            {fmtNum(last.y, lang, digits)} <span className="unit">{unit}</span>
          </span>
        )}
      </figcaption>

      {!geo ? (
        <p className="muted chart-empty">{t("dash.empty")}</p>
      ) : (
        <div className="chart-plot" dir="ltr">
          <svg viewBox={`0 0 ${w} ${H}`} width="100%" height={H} role="img" aria-label={title}
               onPointerMove={onMove} onPointerLeave={() => setHover(null)}>
            <defs>
              <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--chart)" stopOpacity="0.18" />
                <stop offset="100%" stopColor="var(--chart)" stopOpacity="0" />
              </linearGradient>
            </defs>
            {geo.ticks.map((v) => (
              <g key={v}>
                <line x1={PAD.left} x2={w - PAD.right} y1={geo.sy(v)} y2={geo.sy(v)} className="grid" />
                <text x={PAD.left - 8} y={geo.sy(v)} className="axis" textAnchor="end" dominantBaseline="middle">
                  {fmtNum(v, lang, v % 1 ? 1 : 0)}
                </text>
              </g>
            ))}
            {geo.xTicks.map((x, i) => (
              <text key={i} x={geo.sx(x)} y={H - 6} className="axis"
                    textAnchor={i === 0 ? "start" : i === 4 ? "end" : "middle"}>
                {new Date(x).toLocaleTimeString(localeOf(lang), { hour: "2-digit", minute: "2-digit" })}
              </text>
            ))}
            <path d={geo.area} fill={`url(#${gradId})`} />
            <path d={geo.path} fill="none" stroke="var(--chart)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
            {hv && (
              <g>
                <line x1={geo.sx(hv.x)} x2={geo.sx(hv.x)} y1={PAD.top} y2={H - PAD.bottom} className="crosshair" />
                <circle cx={geo.sx(hv.x)} cy={geo.sy(hv.y)} r="5" fill="var(--chart)" stroke="var(--surface)" strokeWidth="2" />
              </g>
            )}
          </svg>
          {hv && (
            <div className="tooltip" style={{ left: `${(geo.sx(hv.x) / w) * 100}%` }}>
              <strong>{fmtNum(hv.y, lang, digits)} {unit}</strong>
              <span>{fmtTime(hv.at, lang)}</span>
            </div>
          )}
        </div>
      )}

      {geo && (
        <button className="linkish" onClick={() => setTable((v) => !v)} aria-expanded={table}>
          {table ? t("dash.hideTable") : t("dash.showTable")}
        </button>
      )}
      {table && geo && (
        <div className="tablewrap chart-table">
          <table>
            <thead><tr><th>{t("dash.time")}</th><th>{t("dash.value")} ({unit})</th></tr></thead>
            <tbody>
              {data.slice(-60).reverse().map((d) => (
                <tr key={d.x}><td>{fmtTime(d.at, lang)}</td><td className="num">{fmtNum(d.y, lang, digits)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </figure>
  );
}
