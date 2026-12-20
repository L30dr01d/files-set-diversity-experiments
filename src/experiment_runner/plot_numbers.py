"""Consistent numeric text for Plotly's static and interactive outputs."""

import math


def plot_number(value, precision=8):
    if value is None:
        return "—"
    if value == 0:
        return "0"
    exponent = math.floor(math.log10(abs(value)))
    if abs(value) < 0.001 or abs(value) >= 10000:
        mantissa, power = f"{value:.{precision - 1}e}".split("e")
        return mantissa.rstrip("0").rstrip(".") + "e" + power
    decimals = max(0, precision - exponent - 1)
    result = f"{round(value, precision - exponent - 1):.{decimals}f}"
    return result.rstrip("0").rstrip(".") if decimals else result


def format_matplotlib(fig):
    from matplotlib.ticker import FuncFormatter, ScalarFormatter

    for axes in fig.axes:
        for axis in (axes.xaxis, axes.yaxis):
            if isinstance(axis.get_major_formatter(), ScalarFormatter):
                axis.set_major_formatter(FuncFormatter(lambda value, _: plot_number(value)))
    return fig


def numeric_ticks(axis, limits):
    low, high = sorted(limits)
    step = (high - low) / 5
    if not step or not math.isfinite(step):
        ticks = sorted({low, high})
    else:
        scale = 10 ** math.floor(math.log10(step))
        spacing = axis.dtick or next(n for n in (1, 2, 5, 10) if n * scale >= step) * scale
        ticks = [i * spacing for i in range(math.ceil(low / spacing), math.floor(high / spacing) + 1)]
    labels = [(axis.tickprefix or "") + plot_number(n) + (axis.ticksuffix or "") for n in ticks]
    axis.update(tickmode="array", tickvals=ticks, ticktext=labels)


def format_figure(fig):
    for axis in fig.select_yaxes():
        if axis.range and axis.type != "category":
            numeric_ticks(axis, axis.range)
    for trace in fig.data:
        if trace.type == "box":
            trace.yhoverformat = ".8e"
            continue
        if trace.type not in ("scatter", "bar"):
            continue
        template = trace.hovertemplate or "%{x}<br>%{y}"
        if "%{customdata[" in template and trace.customdata is not None and len(trace.customdata):
            width = len(trace.customdata[0])
            rows = []
            for row in trace.customdata:
                display = [plot_number(v) if v is None or isinstance(v, (int, float)) else v for v in row]
                rows.append([*row, *display])
            trace.customdata = rows
            for i in range(width):
                template = template.replace(f"%{{customdata[{i}]}}", f"%{{customdata[{width + i}]}}")
        if "%{x}" in template and trace.x is not None and any(isinstance(v, (int, float)) for v in trace.x):
            rows = trace.customdata if trace.customdata is not None else [[] for _ in trace.x]
            index = len(rows[0])
            axis = fig.layout[trace.xaxis.replace("x", "xaxis") if trace.xaxis else "xaxis"]
            trace.customdata = [[*row, plot_number(x) + (axis.ticksuffix or "")]
                                for row, x in zip(rows, trace.x, strict=True)]
            template = template.replace("%{x}", "%{customdata[" + str(index) + "]}")
        if "%{y}" in template:
            trace.hovertext = [plot_number(v) for v in trace.y]
        trace.hovertemplate = template.replace("%{y}", "%{hovertext}")
    return fig


# Recalculate numeric ticks after a Plotly zoom, reset, or fit button.
ZOOM_TICKS = """
const gd = document.getElementById('{plot_id}');
function formatNumber(value) {
  if (!value) return '0';
  if (Math.abs(value) >= 0.001 && Math.abs(value) < 10000) return String(Number(value.toPrecision(8)));
  const [mantissa, exponent] = value.toExponential(7).split('e');
  return Number(mantissa)+'e'+(Number(exponent)<0?'-':'+')+String(Math.abs(Number(exponent))).padStart(2,'0');
}
// Plotly calculates quartiles and whiskers in the browser. Label aliases
// apply the shared notation to its native box-summary hover labels.
const boxAliases = {};
for (const points of gd.calcdata) {
  const trace = points[0]?.trace;
  if (trace?.type !== 'box') continue;
  const key = trace.yaxis.replace('y', 'yaxis') + '.labelalias';
  const aliases = boxAliases[key] ??= {};
  for (const point of points) {
    const values = ['min','lf','q1','med','mean','q3','uf','max'].map(stat => point[stat]);
    for (const sample of point.pts ?? []) values.push(sample.v);
    for (const value of values.filter(Number.isFinite)) {
      const printed = value.toExponential(8);
      for (const label of [printed, printed.replace('-', '−'), printed.replaceAll('-', '−')]) {
        aliases[label] = formatNumber(value);
      }
    }
  }
}
if (Object.keys(boxAliases).length) Plotly.relayout(gd, boxAliases);
gd.on('plotly_relayout', changes => {
  if (!Object.keys(changes).some(k => /(?:range|autorange)/.test(k))) return;
  const update = {};
  for (const [key, axis] of Object.entries(gd._fullLayout)) {
    if (!/^[xy]axis[0-9]*$/.test(key) || axis.tickmode !== 'array' || axis.type !== 'linear') continue;
    const [lo, hi] = [...axis.range].sort((a,b) => a-b);
    const target = (hi-lo)/5;
    if (!(target > 0)) continue;
    const scale = 10 ** Math.floor(Math.log10(target));
    const step = [1,2,5,10].find(n => n*scale >= target)*scale;
    const values = [];
    const first = Math.ceil(lo/step);
    const count = Math.floor(hi/step) - first + 1;
    for (let i=0; i<count; i++) values.push((first+i)*step);
    update[key+'.tickvals'] = values;
    update[key+'.ticktext'] = values.map(v => (axis.tickprefix || '') + formatNumber(v) + (axis.ticksuffix || ''));
  }
  if (Object.keys(update).length) Plotly.relayout(gd, update);
});
"""
