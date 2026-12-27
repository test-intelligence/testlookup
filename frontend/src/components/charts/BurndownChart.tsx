/**
 * The burndown of a test plan run (TM-5 X8) inside `ChartFrame`: one area, the
 * test cases without a result, falling to 0 as results are recorded. One
 * series, so no legend: the title and the axis name it. Lives in the chart kit
 * because only the kit may import Recharts (`scripts/chart-guard.mjs`).
 */
import { forwardRef, useMemo } from 'react'
import { Area, CartesianGrid, ComposedChart, Tooltip, XAxis, YAxis } from 'recharts'
import { formatCompactDateTime, formatNumber } from '@/utils/formatters'
import ChartFrame, { type ChartFrameProps } from './ChartFrame'
import ChartResponsive from './ChartResponsive'
import { BURNDOWN_LABEL, burndownTick, burndownToChartSeries, type BurndownModel } from './burndownModel'
import type { ChartState } from './chartStateCore'
import { useChartAnimation } from './motion'
import { CHART_VARS, RECHARTS_AXIS_TICK, RECHARTS_AXIS_TITLE, RECHARTS_GRID, RECHARTS_TOOLTIP_STYLE } from './tokens'

export type BurndownChartFrameProps = Omit<ChartFrameProps, 'children' | 'series' | 'chartType' | 'axes'> & {
  state: ChartState<unknown>
  model: BurndownModel | null
  animate?: boolean
}

function BurndownTooltip({ active, label, model }: { active?: boolean; label?: string | number; model: BurndownModel }) {
  const row = active ? model.rows.find((one) => one.time === Number(label)) : undefined
  if (!row) return null
  return (
    <div data-burndown-tip="" style={{ ...RECHARTS_TOOLTIP_STYLE, padding: '8px 10px' }}>
      <div className="font-semibold">{formatCompactDateTime(row.at)}</div>
      <div>{BURNDOWN_LABEL}: {formatNumber(row.remaining)}</div>
    </div>
  )
}

export function BurndownPlot({ model, height, animate: requested }: { model: BurndownModel; height: number; animate?: boolean }) {
  const animate = useChartAnimation(requested)
  return (
    <ChartResponsive height={height}>
      <ComposedChart data={model.rows} margin={{ top: 16, right: 32, left: 8, bottom: 8 }} accessibilityLayer={false}>
        <CartesianGrid {...RECHARTS_GRID} vertical={false} />
        <XAxis
          dataKey="time" type="number" scale="time" domain={['dataMin', 'dataMax']} ticks={model.ticks} minTickGap={24}
          tickFormatter={(time: number) => burndownTick(time, model.span)} axisLine={false} tickLine={false} tick={RECHARTS_AXIS_TICK}
        />
        <YAxis
          domain={model.scale.domain} ticks={model.scale.ticks} allowDecimals={false} axisLine={false} tickLine={false} tick={RECHARTS_AXIS_TICK} width={56}
          label={{ value: BURNDOWN_LABEL, angle: -90, position: 'insideLeft', ...RECHARTS_AXIS_TITLE }}
        />
        <Tooltip content={<BurndownTooltip model={model} />} isAnimationActive={false} />
        <Area
          dataKey="remaining" name={BURNDOWN_LABEL} type="linear" stroke={CHART_VARS.measure} strokeWidth={2} fill={CHART_VARS.measureTint}
          fillOpacity={1} dot={false} isAnimationActive={animate}
        />
      </ComposedChart>
    </ChartResponsive>
  )
}

const BurndownChartFrame = forwardRef<HTMLDivElement, BurndownChartFrameProps>(function BurndownChartFrame(
  { model, animate, height = 240, ...frameProps },
  ref,
) {
  const series = useMemo(() => (model ? burndownToChartSeries(model) : null), [model])
  return (
    <ChartFrame {...frameProps} ref={ref} height={height} series={series} chartType="Area chart" axes={{ x: 'Time', y: BURNDOWN_LABEL }}>
      {model ? <BurndownPlot model={model} height={height} animate={animate} /> : null}
    </ChartFrame>
  )
})

export default BurndownChartFrame
