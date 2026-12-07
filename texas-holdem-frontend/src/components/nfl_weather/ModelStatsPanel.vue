<template>
  <div>
    <!-- Summary KPI Cards -->
    <section class="nw-kpi-grid">
      <div class="nw-kpi-card">
        <div class="nw-kpi-label">Actionable Pending Bets</div>
        <div class="nw-kpi-value" :class="performance.combined.pending > 0 ? 'nw-pos' : ''">
          {{ performance.combined.pending }}
        </div>
        <div class="nw-kpi-sub">
          ${{ (performance.combined.pending * 100).toLocaleString() }} active risk &middot;
          {{ watchlistCount }} upcoming outdoor games
        </div>
      </div>

      <div class="nw-kpi-card">
        <div class="nw-kpi-label">Combined Actual P&amp;L ($100/bet)</div>
        <div class="nw-kpi-value" :class="performance.combined.pnl >= 0 ? 'nw-pos' : 'nw-neg'">
          {{ formatUsd(performance.combined.pnl, true) }}
        </div>
        <div class="nw-kpi-sub">
          {{ performance.combined.wins }}-{{ performance.combined.losses }}-{{ performance.combined.pushes }}
          ({{ performance.combined.win_pct.toFixed(1) }}% win &middot;
          {{ performance.combined.roi_pct >= 0 ? '+' : '' }}{{ performance.combined.roi_pct.toFixed(2) }}% ROI)
        </div>
      </div>

      <div class="nw-kpi-card" v-if="models && models['4d']">
        <div class="nw-kpi-label">4d 0.5 Unders Model</div>
        <div class="nw-kpi-value nw-pos">
          {{ formatUsd(performance.by_strategy['4d_under_0.5'].pnl, true) }}
        </div>
        <div class="nw-kpi-sub">
          R&sup2; = {{ (models['4d'].r2 * 100).toFixed(2) }}% (p={{ models['4d'].f_pval.toFixed(4) }}) &middot;
          {{ performance.by_strategy['4d_under_0.5'].roi_pct >= 0 ? '+' : '' }}{{ performance.by_strategy['4d_under_0.5'].roi_pct.toFixed(1) }}% ROI
        </div>
      </div>

      <div class="nw-kpi-card" v-if="models && models['2d']">
        <div class="nw-kpi-label">2d 0.5 Both (O/U) Model</div>
        <div class="nw-kpi-value nw-pos">
          {{ formatUsd(performance.by_strategy['2d_both_0.5'].pnl, true) }}
        </div>
        <div class="nw-kpi-sub">
          R&sup2; = {{ (models['2d'].r2 * 100).toFixed(2) }}% (p={{ models['2d'].f_pval.toFixed(4) }}) &middot;
          {{ performance.by_strategy['2d_both_0.5'].roi_pct >= 0 ? '+' : '' }}{{ performance.by_strategy['2d_both_0.5'].roi_pct.toFixed(1) }}% ROI
        </div>
      </div>

      <div class="nw-kpi-card" v-if="headlineRor">
        <div class="nw-kpi-label">5-Yr Risk of Ruin (${{ (headlineRor.bankroll / 1000).toFixed(0) }}k)</div>
        <div class="nw-kpi-value" :class="headlineRor.ror_hard_5yr <= 1 ? 'nw-pos' : headlineRor.ror_hard_5yr <= 5 ? '' : 'nw-neg'">
          {{ headlineRor.ror_hard_5yr.toFixed(2) }}%
        </div>
        <div class="nw-kpi-sub">
          50%-edge stress: {{ headlineRor.ror_half_edge_5yr.toFixed(2) }}% &middot;
          Inf RoR: {{ headlineRor.ror_infinite.toFixed(2) }}%
        </div>
      </div>
    </section>

    <!-- Live OLS Regression Fit for 4d & 2d Models -->
    <div class="nw-grid-2">
      <div v-for="hKey in ['4d', '2d']" :key="hKey" class="nw-card">
        <div class="nw-card-header">
          <div>
            <div class="nw-card-title">
              {{ hKey === '4d' ? '4-Day Out (-96h) OLS Model' : '2-Day Out (-48h) OLS Model' }}
            </div>
            <div class="nw-card-subtitle">
              Target: <code>Actual Total &minus; Mean MI O/U</code> &middot; Linear weather (no Temp&sup2;) &middot; Outdoor games only
            </div>
          </div>
          <span class="nw-badge" :class="hKey === '4d' ? 'nw-badge-4d' : 'nw-badge-2d'">
            {{ hKey === '4d' ? 'Unders Only (&le; -0.5)' : 'Overs & Unders (&plusmn;0.5)' }}
          </span>
        </div>

        <div v-if="models && models[hKey]">
          <div class="ols-meta-grid">
            <div class="ols-stat">
              <div class="ols-lbl">R&sup2;</div>
              <div class="ols-val">{{ (models[hKey].r2 * 100).toFixed(3) }}%</div>
            </div>
            <div class="ols-stat">
              <div class="ols-lbl">Adj R&sup2;</div>
              <div class="ols-val">{{ (models[hKey].adj_r2 * 100).toFixed(3) }}%</div>
            </div>
            <div class="ols-stat">
              <div class="ols-lbl">F-Stat</div>
              <div class="ols-val">{{ models[hKey].f_stat.toFixed(2) }}</div>
            </div>
            <div class="ols-stat">
              <div class="ols-lbl">Model p-value</div>
              <div class="ols-val" :class="models[hKey].f_pval < 0.05 ? 'nw-pos' : 'nw-muted'">
                {{ formatPval(models[hKey].f_pval) }}
              </div>
            </div>
            <div class="ols-stat">
              <div class="ols-lbl">N (Outdoor)</div>
              <div class="ols-val">{{ models[hKey].n_games.toLocaleString() }}</div>
            </div>
          </div>

          <div class="nw-table-wrap" style="margin-top: 12px;">
            <table>
              <thead>
                <tr>
                  <th>Predictor</th>
                  <th class="nw-num">Coef (&beta;)</th>
                  <th class="nw-num">Std Err</th>
                  <th class="nw-num">t-stat</th>
                  <th class="nw-num">p-value</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="c in models[hKey].coefficients" :key="c.feature">
                  <td><strong>{{ c.label }}</strong></td>
                  <td class="nw-num" :class="c.feature !== 'intercept' && c.p_value < 0.1 ? (c.coef < 0 ? 'nw-neg' : 'nw-pos') : ''">
                    {{ c.coef >= 0 ? '+' : '' }}{{ c.coef.toFixed(4) }}
                  </td>
                  <td class="nw-num nw-muted">{{ c.std_err.toFixed(4) }}</td>
                  <td class="nw-num">{{ c.t_stat.toFixed(2) }}</td>
                  <td class="nw-num" :class="c.p_value < 0.05 ? 'nw-pos' : c.p_value < 0.1 ? 'nw-muted' : 'nw-dim'">
                    {{ formatPval(c.p_value) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div v-else class="nw-muted">Insufficient completed outdoor games to fit model yet.</div>
      </div>
    </div>

    <!-- Cumulative Equity Curve Chart -->
    <div class="nw-card" v-if="equityCurve.length > 1">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">Cumulative Bet Performance (Actual Recorded MI Sportsbook Odds, $100 Flat Bets)</div>
          <div class="nw-card-subtitle">
            Chronological P&amp;L across {{ performance.combined.bets.toLocaleString() }} settled bets
            ({{ performance.live_only.bets }} live production + {{ performance.historical_cv.bets }} LOSO-CV historical)
          </div>
        </div>
      </div>

      <svg class="nw-svg-chart" :viewBox="`0 0 ${svgW} ${svgH}`">
        <!-- Horizontal grid lines -->
        <g v-for="tick in yTicks" :key="tick.val">
          <line
            :x1="padL" :x2="svgW - padR"
            :y1="tick.y" :y2="tick.y"
            :stroke="tick.val === 0 ? '#475569' : '#1e293b'"
            :stroke-dasharray="tick.val === 0 ? '4 4' : '2 4'"
            stroke-width="1"
          />
          <text :x="padL - 8" :y="tick.y + 4" text-anchor="end" fill="#94a3b8" font-size="11">
            {{ formatShortUsd(tick.val) }}
          </text>
        </g>

        <!-- X-axis date labels -->
        <g v-for="xt in xTicks" :key="xt.label">
          <text :x="xt.x" :y="svgH - 8" text-anchor="middle" fill="#94a3b8" font-size="11">
            {{ xt.label }}
          </text>
        </g>

        <!-- Lines -->
        <polyline fill="none" stroke="#22c55e" stroke-width="2.2" :points="polyPoints('cum_4d')" />
        <polyline fill="none" stroke="#a78bfa" stroke-width="2.2" :points="polyPoints('cum_2d')" />
        <polyline fill="none" stroke="#38bdf8" stroke-width="2.8" :points="polyPoints('cum_combined')" />
      </svg>

      <div class="nw-legend">
        <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#38bdf8"></span>Combined ({{ formatUsd(performance.combined.pnl, true) }})</span>
        <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#22c55e"></span>4d 0.5 Unders ({{ formatUsd(performance.by_strategy['4d_under_0.5'].pnl, true) }})</span>
        <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#a78bfa"></span>2d 0.5 Both ({{ formatUsd(performance.by_strategy['2d_both_0.5'].pnl, true) }})</span>
      </div>
    </div>

    <!-- Actual Bet Performance Breakdown (Strategy, Side, Live vs Historical) -->
    <div class="nw-card">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">Actual Bet Performance Summary</div>
          <div class="nw-card-subtitle">All figures use each Michigan sportsbook's exact recorded Over/Under American odds.</div>
        </div>
      </div>

      <div class="nw-table-wrap">
        <table>
          <thead>
            <tr>
              <th>Segment</th>
              <th class="nw-num">Settled Bets</th>
              <th class="nw-num">Pending</th>
              <th class="nw-num">W - L - P</th>
              <th class="nw-num">Win %</th>
              <th class="nw-num">Avg Odds</th>
              <th class="nw-num">Avg / Max Wk</th>
              <th class="nw-num">Total Risked</th>
              <th class="nw-num">Net P&amp;L</th>
              <th class="nw-num">ROI %</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in summaryRows" :key="row.label">
              <td><strong>{{ row.label }}</strong></td>
              <td class="nw-num">{{ row.data.bets.toLocaleString() }}</td>
              <td class="nw-num">{{ row.data.pending }}</td>
              <td class="nw-num">{{ row.data.wins }}-{{ row.data.losses }}-{{ row.data.pushes }}</td>
              <td class="nw-num">{{ row.data.win_pct.toFixed(1) }}%</td>
              <td class="nw-num nw-muted">{{ row.data.avg_odds !== null ? formatOdds(row.data.avg_odds) : '—' }}</td>
              <td class="nw-num nw-muted">{{ row.data.avg_bets_per_week.toFixed(1) }} / {{ row.data.max_bets_per_week }}</td>
              <td class="nw-num">${{ row.data.total_stake.toLocaleString() }}</td>
              <td class="nw-num" :class="row.data.pnl >= 0 ? 'nw-pos' : 'nw-neg'">{{ formatUsd(row.data.pnl, true) }}</td>
              <td class="nw-num" :class="row.data.roi_pct >= 0 ? 'nw-pos' : 'nw-neg'">{{ row.data.roi_pct >= 0 ? '+' : '' }}{{ row.data.roi_pct.toFixed(2) }}%</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- Season-by-Season Performance Table -->
    <div class="nw-card" v-if="performance.by_season && performance.by_season.length">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">Year-by-Year Strategy Breakdown</div>
          <div class="nw-card-subtitle">Annual profitability for 4d 0.5 Unders, 2d 0.5 Both, and Combined portfolio.</div>
        </div>
      </div>

      <div class="nw-table-wrap">
        <table>
          <thead>
            <tr>
              <th>Season</th>
              <th class="nw-num">4d U Bets</th>
              <th class="nw-num">4d U Win%</th>
              <th class="nw-num">4d U P&amp;L</th>
              <th class="nw-num">2d Both Bets</th>
              <th class="nw-num">2d Both Win%</th>
              <th class="nw-num">2d Both P&amp;L</th>
              <th class="nw-num">Combined Bets</th>
              <th class="nw-num">Combined P&amp;L</th>
              <th class="nw-num">Combined ROI</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in [...performance.by_season].reverse()" :key="s.season">
              <td><strong>{{ s.season }}</strong></td>
              <td class="nw-num">{{ s['4d_under_0.5'].bets }}</td>
              <td class="nw-num nw-muted">{{ s['4d_under_0.5'].win_pct.toFixed(1) }}%</td>
              <td class="nw-num" :class="s['4d_under_0.5'].pnl >= 0 ? 'nw-pos' : 'nw-neg'">{{ formatUsd(s['4d_under_0.5'].pnl, true) }}</td>
              <td class="nw-num">{{ s['2d_both_0.5'].bets }}</td>
              <td class="nw-num nw-muted">{{ s['2d_both_0.5'].win_pct.toFixed(1) }}%</td>
              <td class="nw-num" :class="s['2d_both_0.5'].pnl >= 0 ? 'nw-pos' : 'nw-neg'">{{ formatUsd(s['2d_both_0.5'].pnl, true) }}</td>
              <td class="nw-num"><strong>{{ s.combined.bets }}</strong></td>
              <td class="nw-num" :class="s.combined.pnl >= 0 ? 'nw-pos' : 'nw-neg'">{{ formatUsd(s.combined.pnl, true) }}</td>
              <td class="nw-num" :class="s.combined.roi_pct >= 0 ? 'nw-pos' : 'nw-neg'">{{ s.combined.roi_pct >= 0 ? '+' : '' }}{{ s.combined.roi_pct.toFixed(2) }}%</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<script setup>
/* global defineProps */
import { computed } from 'vue'

const props = defineProps({
  models: { type: Object, default: () => ({}) },
  performance: { type: Object, required: true },
  ror: { type: Object, default: () => ({}) },
  watchlistCount: { type: Number, default: 0 },
})

const headlineRor = computed(() => {
  const rows = props.ror?.table || []
  const targetB = props.ror?.custom_bankroll || 5000
  return rows.find((r) => r.strategy_key === 'combined' && r.bankroll === targetB) || null
})

const summaryRows = computed(() => [
  { label: 'Combined Portfolio (4d U + 2d Both)', data: props.performance.combined },
  { label: '4d 0.5 Unders Only', data: props.performance.by_strategy['4d_under_0.5'] },
  { label: '2d 0.5 Both (Overs + Unders)', data: props.performance.by_strategy['2d_both_0.5'] },
  { label: 'All Under Bets', data: props.performance.by_side.Under },
  { label: 'All Over Bets', data: props.performance.by_side.Over },
  { label: 'Live Production Bets Only (Cron)', data: props.performance.live_only },
  { label: 'Historical LOSO-CV Baseline (2019–2026)', data: props.performance.historical_cv },
])

const svgW = 920
const svgH = 260
const padL = 68
const padR = 18
const padT = 16
const padB = 30

const equityCurve = computed(() => props.performance.equity_curve || [])

const yExtent = computed(() => {
  const vals = [0]
  for (const pt of equityCurve.value) {
    vals.push(pt.cum_4d, pt.cum_2d, pt.cum_combined)
  }
  const mn = Math.min(...vals)
  const mx = Math.max(...vals)
  const span = Math.max(mx - mn, 1000)
  return { min: mn - span * 0.08, max: mx + span * 0.08 }
})

function mapX(idx) {
  const n = Math.max(equityCurve.value.length - 1, 1)
  return padL + (idx / n) * (svgW - padL - padR)
}

function mapY(val) {
  const { min, max } = yExtent.value
  return padT + (1 - (val - min) / (max - min)) * (svgH - padT - padB)
}

function polyPoints(key) {
  return equityCurve.value
    .map((pt, i) => `${mapX(i).toFixed(1)},${mapY(pt[key]).toFixed(1)}`)
    .join(' ')
}

const yTicks = computed(() => {
  const { min, max } = yExtent.value
  const step = Math.max(1000, Math.round((max - min) / 5 / 500) * 500)
  const start = Math.ceil(min / step) * step
  const ticks = []
  for (let v = start; v <= max; v += step) {
    ticks.push({ val: v, y: mapY(v) })
  }
  if (!ticks.some((t) => t.val === 0) && min < 0 && max > 0) {
    ticks.push({ val: 0, y: mapY(0) })
  }
  return ticks
})

const xTicks = computed(() => {
  const pts = equityCurve.value
  if (!pts.length) return []
  const count = Math.min(8, pts.length)
  const ticks = []
  for (let i = 0; i < count; i++) {
    const idx = Math.round((i / Math.max(count - 1, 1)) * (pts.length - 1))
    ticks.push({ x: mapX(idx), label: pts[idx].date.slice(0, 7) })
  }
  return ticks
})

function formatPval(p) {
  if (p === null || p === undefined) return '—'
  if (p < 0.0001) return p.toExponential(2)
  return p.toFixed(4)
}

function formatOdds(o) {
  const n = Math.round(Number(o))
  return n > 0 ? `+${n}` : `${n}`
}

function formatUsd(v, signed = false) {
  const n = Number(v)
  const sign = signed ? (n >= 0 ? '+' : '-') : (n < 0 ? '-' : '')
  return `${sign}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

function formatShortUsd(v) {
  const sign = v < 0 ? '-' : ''
  const abs = Math.abs(v)
  if (abs >= 1000) return `${sign}$${(abs / 1000).toFixed(abs % 1000 === 0 ? 0 : 1)}k`
  return `${sign}$${abs}`
}
</script>

<style scoped>
.ols-meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(95px, 1fr));
  gap: 8px;
}

.ols-stat {
  background: var(--nw-bg-elev);
  border: 1px solid var(--nw-border);
  border-radius: 8px;
  padding: 9px 10px;
}

.ols-lbl {
  font-size: 0.7rem;
  color: var(--nw-text-muted);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.ols-val {
  font-size: 1.05rem;
  font-weight: 700;
  margin-top: 2px;
}
</style>
