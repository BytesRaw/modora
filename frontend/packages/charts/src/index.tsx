// SPDX-License-Identifier: Apache-2.0
/** Charts of the client: bars (upright, or lying when the names are long), lines and a ring.
 * They are SVG drawn with d3's scales and shapes, coloured only through the classes and tokens
 * of `@modora/ui`, and they know nothing about models. The views load this package when the
 * first chart shows.
 *
 * Every mark can be picked: with the pointer, or with the arrow keys once the chart has the
 * focus (left and right along the axis, up and down through the series, Enter picks); the
 * mark in question is read out. */

import { scaleBand, scaleLinear, scalePoint } from "d3-scale";
import { arc, area, curveMonotoneX, line, pie } from "d3-shape";
import { type KeyboardEvent, type PointerEvent, useEffect, useId, useMemo, useRef, useState } from "react";

export type ChartType = "bar" | "line" | "pie";

export interface ChartSeries {
  name: string;
  values: (number | null)[];
  /** Several gathered in one: drawn in grey. */
  other?: boolean;
}

export interface ChartData {
  labels: string[];
  series: ChartSeries[];
  /** The axis is time: its marks stay side by side whatever their names. */
  time?: boolean;
  /** The point that gathers several (a ring's last piece), or -1. */
  otherPoint?: number;
}

export interface ChartProps {
  data: ChartData;
  type: ChartType;
  /** Bars and lines on top of each other instead of side by side. */
  stacked?: boolean;
  /** The full text of a value. */
  format: (value: number) => string;
  /** What the chart shows, for screen readers. */
  label: string;
  height?: number;
  onPick?: (series: number, point: number) => void;
}

interface Spot {
  series: number;
  point: number;
}

const compact = new Intl.NumberFormat(typeof navigator === "undefined" ? "en-US" : navigator.language, { notation: "compact", maximumFractionDigits: 1 });
const plain = new Intl.NumberFormat(typeof navigator === "undefined" ? "en-US" : navigator.language, { maximumFractionDigits: 2 });

/** The class that carries the colour of a series (or of a ring's piece). */
export function toneOf(index: number, other = false): string {
  return other ? "md-tone-other" : `md-tone-${(index % 8) + 1}`;
}

/** About how wide a label of the axes is. */
const widthOf = (text: string) => text.length * 6.8;
const cut = (text: string, room: number) => {
  const most = Math.max(3, Math.floor(room / 6.8));
  return text.length > most ? `${text.slice(0, most - 1)}…` : text;
};

function useWidth() {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    const measure = () => setWidth(element.clientWidth || 640);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [frame, width] as const;
}

/** A bar from the baseline to its value: only the far end is rounded. */
function barPath(x: number, y: number, w: number, h: number, end: "top" | "bottom" | "left" | "right" | null): string {
  const r = end ? Math.min(4, w / 2, h / 2) : 0;
  const corner = { tl: end === "top" || end === "left", tr: end === "top" || end === "right", br: end === "bottom" || end === "right", bl: end === "bottom" || end === "left" };
  const [tl, tr, br, bl] = [corner.tl, corner.tr, corner.br, corner.bl].map((on) => (on ? r : 0));
  return `M${x + tl},${y}h${w - tl - tr}q${tr},0 ${tr},${tr}v${h - tr - br}q0,${br} ${-br},${br}h${-(w - br - bl)}q${-bl},0 ${-bl},${-bl}v${-(h - bl - tl)}q0,${-tl} ${tl},${-tl}z`;
}

export function Chart(props: ChartProps) {
  const { data, type, format, label, onPick } = props;
  const [frame, width] = useWidth();
  const [spot, setSpot] = useState<(Spot & { x: number; y: number }) | null>(null);
  const [keyed, setKeyed] = useState(false);
  const help = useId();
  const points = data.labels.length;
  const pick = (at: Spot | null) => at && data.series[at.series]?.values[at.point] != null && onPick?.(at.series, at.point);
  const say = (at: Spot) => {
    const value = data.series[at.series]?.values[at.point];
    const name = data.series.length > 1 ? `, ${data.series[at.series]?.name}` : "";
    return `${data.labels[at.point]}${name}: ${value == null ? "none" : format(value)}`;
  };
  const place = (at: Spot): { x: number; y: number } => {
    const mark = frame.current?.querySelector(`[data-mark="${at.series}:${at.point}"]`);
    const box = frame.current?.getBoundingClientRect();
    if (!mark || !box) return { x: 0, y: 0 };
    const rect = mark.getBoundingClientRect();
    return { x: rect.left + rect.width / 2 - box.left, y: rect.top - box.top };
  };
  const move = (event: KeyboardEvent) => {
    const at = spot ?? { series: 0, point: -1 };
    const steps: Record<string, [number, number]> = { ArrowRight: [0, 1], ArrowLeft: [0, -1], ArrowDown: [1, 0], ArrowUp: [-1, 0] };
    const step = steps[event.key];
    if (step && points) {
      event.preventDefault();
      const next = {
        series: Math.min(data.series.length - 1, Math.max(0, at.series + step[0])),
        point: Math.min(points - 1, Math.max(0, at.point + step[1])),
      };
      setKeyed(true);
      setSpot({ ...next, ...place(next) });
    } else if (event.key === "Enter" && spot) {
      event.preventDefault();
      pick(spot);
    } else if (event.key === "Escape") setSpot(null);
  };
  const shown: Drawing = {
    ...props,
    width,
    spot,
    onSpot: (at, event) => {
      setKeyed(false);
      const box = frame.current?.getBoundingClientRect();
      setSpot(at && event && box ? { ...at, x: event.clientX - box.left, y: event.clientY - box.top } : null);
    },
    onPick: pick,
  };
  const legend: ChartSeries[] = type === "pie" ? data.labels.map((name, i) => ({ name, values: [], other: i === data.otherPoint })) : data.series.length > 1 ? data.series : [];
  return (
    <div className="md-chart">
      {legend.length ? (
        <ul className="md-chart-legend">
          {legend.map((one, i) => (
            <li key={`${i}:${one.name}`}>
              <span className={`md-chart-key ${toneOf(i, one.other)}`} aria-hidden="true" />
              {one.name}
            </li>
          ))}
        </ul>
      ) : null}
      <div
        ref={frame}
        className="md-chart-frame"
        role="application"
        aria-roledescription="chart"
        aria-label={label}
        aria-describedby={help}
        tabIndex={0}
        onKeyDown={move}
        onBlur={() => setSpot(null)}
        onPointerLeave={() => setSpot(null)}
      >
        {width ? type === "pie" ? <Ring {...shown} /> : type === "line" ? <Lines {...shown} /> : <Bars {...shown} /> : null}
        {spot ? (
          <div className="md-chart-tip md-glass md-glass-float" style={{ left: Math.min(Math.max(spot.x, 90), Math.max(90, width - 90)), top: spot.y }} aria-hidden="true">
            <Tip data={data} type={type} spot={spot} format={format} />
          </div>
        ) : null}
      </div>
      <p id={help} className="md-visually-hidden">
        The arrow keys move over the marks{onPick ? "; Enter opens the records of one" : ""}.
      </p>
      <p className="md-visually-hidden" aria-live="polite">
        {keyed && spot ? say(spot) : ""}
      </p>
    </div>
  );
}

/** The values of the point under the pointer: all series, the one in question in bold. */
function Tip({ data, type, spot, format }: { data: ChartData; type: ChartType; spot: Spot; format: (value: number) => string }) {
  if (type === "pie") {
    const values = data.series[0]?.values ?? [];
    const whole = values.reduce<number>((sum, value) => sum + Math.max(0, value ?? 0), 0);
    const value = values[spot.point] ?? 0;
    return (
      <>
        <strong>{data.labels[spot.point]}</strong>
        <span className="md-chart-tip-row">
          <span>{format(value)}</span> <span>{whole ? `${Math.round((value / whole) * 1000) / 10}%` : ""}</span>
        </span>
      </>
    );
  }
  return (
    <>
      <strong>{data.labels[spot.point]}</strong>
      {data.series.map((series, i) => {
        const value = series.values[spot.point];
        if (value == null) return null;
        return (
          <span key={i} className="md-chart-tip-row" data-hot={i === spot.series || undefined}>
            <span className={`md-chart-key ${toneOf(i, series.other)}`} />
            <span>{series.name}</span>
            <span>{format(value)}</span>
          </span>
        );
      })}
    </>
  );
}

interface Drawing extends Omit<ChartProps, "onPick"> {
  width: number;
  spot: Spot | null;
  onSpot: (spot: Spot | null, event?: PointerEvent) => void;
  onPick: (spot: Spot) => void;
}

const TOP = 12;
const BOTTOM = 28;

/** The lowest and highest value drawn, zero always among them. */
function extent(series: ChartSeries[], points: number, stacked: boolean): [number, number] {
  let low = 0;
  let high = 0;
  for (let p = 0; p < points; p++) {
    let up = 0;
    let down = 0;
    for (const one of series) {
      const value = one.values[p] ?? 0;
      if (stacked) {
        if (value > 0) up += value;
        else down += value;
      } else {
        up = Math.max(up, value);
        down = Math.min(down, value);
      }
    }
    high = Math.max(high, up);
    low = Math.min(low, down);
  }
  return low === high ? [low, high + 1] : [low, high];
}

const tick = (value: number, most: number) => (most >= 10_000 ? compact : plain).format(value);

function Bars({ data, width, stacked = true, height = 340, spot, onSpot, onPick }: Drawing) {
  const { labels, series } = data;
  const longest = Math.max(0, ...labels.map(widthOf));
  // names that do not fit under their bars: the bars lie down and grow with the page
  const lying = !data.time && labels.length > 1 && longest > (width - 60) / labels.length - 8;
  const [low, high] = extent(series, labels.length, stacked);
  const values = scaleLinear().domain([low, high]).nice(5);
  const [bottom, top] = values.domain();
  const most = Math.max(Math.abs(bottom), Math.abs(top));
  const start = lying ? Math.min(180, longest + 12, width * 0.4) : Math.max(...values.ticks(5).map((value) => widthOf(tick(value, most)))) + 14;
  const side = stacked ? 1 : series.length;
  const full = lying ? TOP + BOTTOM + labels.length * Math.max(30, side * 14 + 10) : height;
  const band = scaleBand<number>()
    .domain(labels.map((_, i) => i))
    .range(lying ? [TOP, full - BOTTOM] : [start, width - 8])
    .paddingInner(0.28)
    .paddingOuter(0.14);
  values.range(lying ? [start, width - 24] : [full - BOTTOM, TOP]);
  const zero = values(0);
  const thick = Math.min(24, Math.max(1, band.bandwidth() / side - (side > 1 ? 2 : 0)));
  const group = side * thick + (side - 1) * 2;
  // as many names as fit without touching
  const every = lying ? 1 : Math.max(1, Math.ceil((longest + 12) / band.step()));

  const marks = [];
  for (let p = 0; p < labels.length; p++) {
    const from = (band(p) ?? 0) + (band.bandwidth() - group) / 2;
    let up = 0;
    let down = 0;
    const last = { up: -1, down: -1 };
    if (stacked) {
      series.forEach((one, s) => {
        const value = one.values[p] ?? 0;
        if (value > 0) last.up = s;
        else if (value < 0) last.down = s;
      });
    }
    for (let s = 0; s < series.length; s++) {
      const value = series[s].values[p];
      if (!value) continue;
      const base = stacked ? (value > 0 ? up : down) : 0;
      if (stacked) {
        if (value > 0) up += value;
        else down += value;
      }
      let [a, b] = [values(base), values(base + value)].sort((x, y) => x - y);
      const outer = !stacked || last[value > 0 ? "up" : "down"] === s;
      // the gap between the pieces of a stack
      if (stacked && base !== 0) {
        if (lying === value > 0) a = Math.min(a + 2, b);
        else b = Math.max(b - 2, a);
      }
      const along = from + (stacked ? 0 : s * (thick + 2));
      const end = outer ? (lying ? (value > 0 ? "right" : "left") : value > 0 ? "top" : "bottom") : null;
      const d = lying ? barPath(a, along, Math.max(b - a, 1), thick, end) : barPath(along, a, thick, Math.max(b - a, 1), end);
      const hot = spot?.series === s && spot.point === p;
      marks.push(
        <path
          key={`${s}:${p}`}
          d={d}
          data-mark={`${s}:${p}`}
          className={`md-chart-bar ${toneOf(s, series[s].other)}`}
          data-hot={hot || undefined}
          onPointerMove={(event) => onSpot({ series: s, point: p }, event)}
          onClick={() => onPick({ series: s, point: p })}
        />,
      );
    }
  }
  return (
    <svg className="md-chart-svg" width={width} height={full} aria-hidden="true">
      {values.ticks(5).map((value) => {
        const at = values(value);
        return (
          <g key={value} className="md-chart-axis">
            {lying ? <line x1={at} x2={at} y1={TOP} y2={full - BOTTOM} /> : <line x1={start} x2={width - 8} y1={at} y2={at} />}
            <text x={lying ? at : start - 8} y={lying ? full - 8 : at} dy={lying ? 0 : "0.32em"} textAnchor={lying ? "middle" : "end"}>
              {tick(value, most)}
            </text>
          </g>
        );
      })}
      {marks}
      {lying ? <line className="md-chart-zero" x1={zero} x2={zero} y1={TOP} y2={full - BOTTOM} /> : <line className="md-chart-zero" x1={start} x2={width - 8} y1={zero} y2={zero} />}
      {labels.map((name, p) => {
        if (p % every) return null;
        const centre = (band(p) ?? 0) + band.bandwidth() / 2;
        return (
          <text key={p} className="md-chart-name" x={lying ? start - 8 : centre} y={lying ? centre : full - 8} dy={lying ? "0.32em" : 0} textAnchor={lying ? "end" : "middle"}>
            {lying ? cut(name, start - 12) : name}
          </text>
        );
      })}
    </svg>
  );
}

function Lines({ data, width, stacked = false, height = 340, spot, onSpot, onPick }: Drawing) {
  const { labels, series } = data;
  const [low, high] = extent(series, labels.length, stacked);
  const y = scaleLinear().domain([low, high]).nice(5).range([height - BOTTOM, TOP]);
  const [bottom, top] = y.domain();
  const most = Math.max(Math.abs(bottom), Math.abs(top));
  const start = Math.max(...y.ticks(5).map((value) => widthOf(tick(value, most)))) + 14;
  const longest = Math.max(0, ...labels.map(widthOf));
  const edge = Math.min(longest / 2, 60);
  const x = scalePoint<number>().domain(labels.map((_, i) => i)).range([start + edge, Math.max(start + edge + 1, width - 12 - edge)]);
  const every = Math.max(1, Math.ceil((longest + 12) / Math.max(1, x.step() || width)));
  // every value where it is drawn: on its own, or on top of the series before it
  const drawn = useMemo(() => {
    const sums = labels.map(() => 0);
    return series.map((one) =>
      one.values.map((value, p) => {
        const base = stacked ? sums[p] : 0;
        if (stacked) sums[p] += value ?? 0;
        return value === null && !stacked ? null : { from: base, to: base + (value ?? 0) };
      }),
    );
  }, [labels, series, stacked]);
  type Point = { from: number; to: number } | null;
  const path = line<Point>().defined(Boolean).x((_, i) => x(i) ?? 0).y((at) => y(at?.to ?? 0)).curve(curveMonotoneX);
  const wash = area<Point>().defined(Boolean).x((_, i) => x(i) ?? 0).y0((at) => y(at?.from ?? 0)).y1((at) => y(at?.to ?? 0)).curve(curveMonotoneX);

  /** The mark nearest to the pointer, anywhere over the plot. */
  const nearest = (event: PointerEvent<SVGRectElement>): Spot | null => {
    const box = event.currentTarget.ownerSVGElement?.getBoundingClientRect();
    if (!box || !labels.length) return null;
    const point = Math.min(labels.length - 1, Math.max(0, Math.round((event.clientX - box.left - (x(0) ?? 0)) / (x.step() || 1))));
    let best: Spot | null = null;
    let distance = Number.POSITIVE_INFINITY;
    drawn.forEach((one, s) => {
      const at = one[point];
      if (!at) return;
      const far = Math.abs(y(at.to) - (event.clientY - box.top));
      if (far < distance) {
        distance = far;
        best = { series: s, point };
      }
    });
    return best;
  };
  const dots = labels.length <= 40;
  return (
    <svg className="md-chart-svg" width={width} height={height} aria-hidden="true">
      {y.ticks(5).map((value) => (
        <g key={value} className="md-chart-axis">
          <line x1={start} x2={width - 8} y1={y(value)} y2={y(value)} />
          <text x={start - 8} y={y(value)} dy="0.32em" textAnchor="end">
            {tick(value, most)}
          </text>
        </g>
      ))}
      <line className="md-chart-zero" x1={start} x2={width - 8} y1={y(0)} y2={y(0)} />
      {spot ? <line className="md-chart-cross" x1={x(spot.point)} x2={x(spot.point)} y1={TOP} y2={height - BOTTOM} /> : null}
      {drawn.map((one, s) => (
        <g key={s} className={toneOf(s, series[s].other)}>
          {stacked || series.length === 1 ? <path className="md-chart-area" d={wash(one) ?? ""} /> : null}
          <path className="md-chart-line" d={path(one) ?? ""} />
          {one.map((at, p) => {
            const hot = spot?.series === s && spot.point === p;
            return at ? <circle key={p} data-mark={`${s}:${p}`} className="md-chart-dot" data-hot={hot || undefined} data-quiet={(!dots && !hot) || undefined} cx={x(p)} cy={y(at.to)} r={hot ? 6 : 4} /> : null;
          })}
        </g>
      ))}
      {labels.map((name, p) =>
        p % every ? null : (
          <text key={p} className="md-chart-name" x={x(p)} y={height - 8} textAnchor="middle">
            {name}
          </text>
        ),
      )}
      <rect
        className="md-chart-hit"
        x={start}
        y={0}
        width={Math.max(0, width - start)}
        height={height}
        onPointerMove={(event) => onSpot(nearest(event), event)}
        onClick={(event) => {
          const at = nearest(event as unknown as PointerEvent<SVGRectElement>);
          if (at) onPick(at);
        }}
      />
    </svg>
  );
}

function Ring({ data, width, height = 340, spot, onSpot, onPick, format }: Drawing) {
  const values = data.labels.map((_, i) => Math.max(0, data.series[0]?.values[i] ?? 0));
  const whole = values.reduce((sum, value) => sum + value, 0);
  const radius = Math.max(40, Math.min(width, height) / 2 - 8);
  const pieces = pie<number>().sort(null).padAngle(values.filter(Boolean).length > 1 ? 0.014 : 0).value((value) => value)(values);
  const shape = arc<(typeof pieces)[number]>().innerRadius(radius * 0.62).outerRadius(radius).cornerRadius(3);
  return (
    <svg className="md-chart-svg" width={width} height={height} aria-hidden="true">
      <g transform={`translate(${width / 2},${height / 2})`}>
        {pieces.map((piece, i) =>
          values[i] ? (
            <path
              key={i}
              d={shape(piece) ?? ""}
              data-mark={`0:${i}`}
              className={`md-chart-piece ${toneOf(i, i === data.otherPoint)}`}
              data-hot={spot?.point === i || undefined}
              onPointerMove={(event) => onSpot({ series: 0, point: i }, event)}
              onClick={() => onPick({ series: 0, point: i })}
            />
          ) : null,
        )}
        <text className="md-chart-whole" textAnchor="middle" dy="0.1em">
          {whole >= 10_000 ? compact.format(whole) : format(whole)}
        </text>
        <text className="md-chart-name" textAnchor="middle" dy="1.9em">
          {data.series[0]?.name}
        </text>
      </g>
    </svg>
  );
}
