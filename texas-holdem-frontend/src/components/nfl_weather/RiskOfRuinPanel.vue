<template>
  <div>
    <!-- Interactive Bankroll & Unit Controls -->
    <div class="nw-card">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">{{ isV1 ? 'V1 Legacy' : 'V2 Model' }} Risk of Ruin Calculator &amp; Stress Test</div>
          <div class="nw-card-subtitle">
            20,000-path weekly-block bootstrap Monte Carlo (5 NFL seasons = 100 active weeks), two-stage hierarchical bootstrap
            capturing estimation uncertainty in true EV, and 50%-edge haircut stress test.
          </div>
        </div>
        <div class="ror-controls">
          <label class="ctrl">
            <span>Starting Bankroll ($)</span>
            <input class="nw-input" type="number" v-model.number="localBankroll" min="500" max="250000" step="500" style="width: 115px;" />
          </label>
          <label class="ctrl">
            <span>Flat Bet Unit ($)</span>
            <input class="nw-input" type="number" v-model.number="localUnit" min="10" max="10000" step="25" style="width: 95px;" />
          </label>
          <button class="nw-btn nw-btn-primary" @click="applyParams">Recalculate</button>
        </div>
      </div>

      <!-- Empirical Risk Profiles -->
      <div class="profile-grid" v-if="ror.profiles && ror.profiles.length">
        <div v-for="p in ror.profiles" :key="p.key" class="profile-card">
          <div class="profile-title">{{ p.label }}</div>
          <div class="profile-stats">
            <div><span class="nw-muted">Unique Games:</span> <strong>{{ p.unique_games }}</strong></div>
            <div><span class="nw-muted">Mean / Game:</span> <strong :class="p.mean_pnl_per_game >= 0 ? 'nw-pos' : 'nw-neg'">{{ formatUsd(p.mean_pnl_per_game, true) }}</strong></div>
            <div><span class="nw-muted">SD / Game:</span> <strong>${{ p.sd_pnl_per_game.toFixed(2) }}</strong></div>
            <div><span class="nw-muted">Max Wk Stake:</span> <strong>${{ p.max_weekly_stake.toLocaleString() }}</strong></div>
            <div><span class="nw-muted">Worst Week:</span> <strong class="nw-neg">{{ formatUsd(p.worst_week_pnl, true) }}</strong></div>
            <div><span class="nw-muted">Hist Max DD:</span> <strong class="nw-neg">{{ formatUsd(p.hist_max_drawdown, true) }}</strong></div>
          </div>
        </div>
      </div>
    </div>

    <!-- Side-by-side SVG Risk of Ruin Curves -->
    <div class="nw-grid-2" v-if="ror.bankrolls && ror.bankrolls.length">
      <div class="nw-card">
        <div class="nw-card-title">Uncertainty-Adjusted EV &mdash; 5-Yr Hard Ruin (%)</div>
        <div class="nw-card-subtitle" style="margin-bottom: 10px;">
          Two-stage hierarchical bootstrap accounting for sampling uncertainty in true edge
        </div>
        <svg class="nw-svg-chart" :viewBox="`0 0 ${svgW} ${svgH}`">
          <g v-for="yt in [0, 10, 20, 30, 40, 50]" :key="yt">
            <line :x1="padL" :x2="svgW - padR" :y1="mapY(yt)" :y2="mapY(yt)" stroke="#1e293b" stroke-dasharray="2 4" />
            <text :x="padL - 8" :y="mapY(yt) + 4" text-anchor="end" fill="#94a3b8" font-size="10">{{ yt }}%</text>
          </g>
          <line :x1="padL" :x2="svgW - padR" :y1="mapY(5)" :y2="mapY(5)" stroke="#fbbf24" stroke-dasharray="4 4" stroke-opacity="0.6" />
          <g v-for="xt in xTicks" :key="xt.b">
            <text :x="xt.x" :y="svgH - 6" text-anchor="middle" fill="#94a3b8" font-size="10">${{ (xt.b/1000).toFixed(xt.b%1000===0?0:1) }}k</text>
          </g>
          <polyline fill="none" stroke="#22c55e" stroke-width="2.4" :points="curvePoints(strat4dKey, primaryCurveField)" />
          <polyline fill="none" stroke="#a78bfa" stroke-width="2.4" :points="curvePoints(strat2dKey, primaryCurveField)" />
          <polyline fill="none" stroke="#f87171" stroke-width="2.6" :points="curvePoints('combined', primaryCurveField)" />
        </svg>
        <div class="nw-legend">
          <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#22c55e"></span>{{ strat4dLabel }}</span>
          <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#a78bfa"></span>{{ strat2dLabel }}</span>
          <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#f87171"></span>Combined</span>
          <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#fbbf24"></span>5% threshold</span>
        </div>
      </div>

      <div class="nw-card">
        <div class="nw-card-title">50%-Edge Haircut Stress Test &mdash; 5-Yr Hard Ruin (%)</div>
        <div class="nw-card-subtitle" style="margin-bottom: 10px;">Conservative scenario assuming real-world future EV is half of historical EV</div>
        <svg class="nw-svg-chart" :viewBox="`0 0 ${svgW} ${svgH}`">
          <g v-for="yt in [0, 10, 20, 30, 40, 50]" :key="yt">
            <line :x1="padL" :x2="svgW - padR" :y1="mapY(yt)" :y2="mapY(yt)" stroke="#1e293b" stroke-dasharray="2 4" />
            <text :x="padL - 8" :y="mapY(yt) + 4" text-anchor="end" fill="#94a3b8" font-size="10">{{ yt }}%</text>
          </g>
          <line :x1="padL" :x2="svgW - padR" :y1="mapY(5)" :y2="mapY(5)" stroke="#fbbf24" stroke-dasharray="4 4" stroke-opacity="0.6" />
          <g v-for="xt in xTicks" :key="xt.b">
            <text :x="xt.x" :y="svgH - 6" text-anchor="middle" fill="#94a3b8" font-size="10">${{ (xt.b/1000).toFixed(xt.b%1000===0?0:1) }}k</text>
          </g>
          <polyline fill="none" stroke="#22c55e" stroke-width="2.4" :points="curvePoints(strat4dKey, 'ror_half_edge_5yr')" />
          <polyline fill="none" stroke="#a78bfa" stroke-width="2.4" :points="curvePoints(strat2dKey, 'ror_half_edge_5yr')" />
          <polyline fill="none" stroke="#f87171" stroke-width="2.6" :points="curvePoints('combined', 'ror_half_edge_5yr')" />
        </svg>
        <div class="nw-legend">
          <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#22c55e"></span>{{ strat4dLabel }}</span>
          <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#a78bfa"></span>{{ strat2dLabel }}</span>
          <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#f87171"></span>Combined</span>
          <span class="nw-legend-item"><span class="nw-legend-dot" style="background:#fbbf24"></span>5% threshold</span>
        </div>
      </div>
    </div>

    <!-- Full Risk of Ruin Table -->
    <div class="nw-card">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">Risk of Ruin Breakdown by Bankroll (Unit = ${{ ror.unit_stake }})</div>
          <div class="nw-card-subtitle">Highlighted rows match your selected bankroll (${{ ror.custom_bankroll?.toLocaleString() }}).</div>
        </div>
        <div class="nw-pill-group">
          <button
            v-for="opt in stratTabs"
            :key="opt.key"
            class="nw-pill-btn"
            :class="{ active: selectedStrat === opt.key }"
            @click="selectedStrat = opt.key"
          >
            {{ opt.label }}
          </button>
        </div>
      </div>

      <div class="nw-table-wrap">
        <table>
          <thead>
            <tr>
              <th>Strategy</th>
              <th class="nw-num">Bankroll</th>
              <th class="nw-num">Units</th>
              <th class="nw-num" title="Standard point-estimate bootstrap">5-Yr Hard Ruin</th>
              <th class="nw-num" title="Hierarchical bootstrap incorporating estimation uncertainty in true EV">5-Yr EV-Uncertain</th>
              <th class="nw-num">5-Yr Can't Cover Wk</th>
              <th class="nw-num">Infinite RoR</th>
              <th class="nw-num">50%-Edge 5-Yr RoR</th>
              <th class="nw-num">50%-Edge Inf RoR</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="r in filteredRows"
              :key="r.strategy_key + '_' + r.bankroll"
              :class="{ 'nw-row-highlight': r.bankroll === ror.custom_bankroll }"
            >
              <td><strong>{{ r.strategy_label }}</strong></td>
              <td class="nw-num"><strong>${{ r.bankroll.toLocaleString() }}</strong></td>
              <td class="nw-num nw-muted">{{ r.units }}u</td>
              <td class="nw-num" :class="rorColor(r.ror_hard_5yr)">{{ r.ror_hard_5yr.toFixed(2) }}%</td>
              <td class="nw-num" :class="rorColor(r.ror_uncertain_5yr ?? r.ror_hard_5yr)">{{ (r.ror_uncertain_5yr ?? r.ror_hard_5yr).toFixed(2) }}%</td>
              <td class="nw-num" :class="rorColor(r.ror_margin_5yr)">{{ r.ror_margin_5yr.toFixed(2) }}%</td>
              <td class="nw-num" :class="rorColor(r.ror_infinite)">{{ r.ror_infinite.toFixed(2) }}%</td>
              <td class="nw-num" :class="rorColor(r.ror_half_edge_5yr)">{{ r.ror_half_edge_5yr.toFixed(2) }}%</td>
              <td class="nw-num" :class="rorColor(r.ror_half_edge_inf)">{{ r.ror_half_edge_inf.toFixed(2) }}%</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<script setup>
/* global defineProps, defineEmits */
import { computed, ref, watch } from 'vue'

const props = defineProps({
  ror: { type: Object, required: true },
  modelVersion: { type: String, default: 'v2' },
})

const emit = defineEmits(['recalculate'])

const isV1 = computed(() => props.modelVersion === 'v1')
const strat4dKey = computed(() => (isV1.value ? '4d_under_0.5' : 'v2_4d_under'))
const strat2dKey = computed(() => (isV1.value ? '2d_both_0.5' : 'v2_2d_under'))
const strat4dLabel = computed(() => (isV1.value ? '4d 0.5 Unders' : '4d Unders (V2)'))
const strat2dLabel = computed(() => (isV1.value ? '2d 0.5 Both' : '2d Unders (V2)'))

const localBankroll = ref(props.ror.custom_bankroll || 5000)
const localUnit = ref(props.ror.unit_stake || 100)
const selectedStrat = ref('combined')

watch(() => props.ror.custom_bankroll, (v) => { if (v) localBankroll.value = v })
watch(() => props.ror.unit_stake, (v) => { if (v) localUnit.value = v })
watch(() => props.modelVersion, () => { selectedStrat.value = 'combined' })

const stratTabs = computed(() => [
  { key: 'combined', label: 'Combined' },
  { key: strat4dKey.value, label: strat4dLabel.value },
  { key: strat2dKey.value, label: strat2dLabel.value },
  { key: 'all', label: 'All' },
])

const primaryCurveField = computed(() => {
  const rows = props.ror.table || []
  return rows.length && rows[0].ror_uncertain_5yr !== undefined ? 'ror_uncertain_5yr' : 'ror_hard_5yr'
})

const filteredRows = computed(() => {
  const rows = props.ror.table || []
  if (selectedStrat.value === 'all') return rows
  return rows.filter((r) => r.strategy_key === selectedStrat.value)
})

function applyParams() {
  emit('recalculate', { bankroll: localBankroll.value, unit: localUnit.value })
}

const svgW = 500
const svgH = 220
const padL = 44
const padR = 14
const padT = 12
const padB = 26

const maxBankroll = computed(() => Math.max(...(props.ror.bankrolls || [15000])))
const minBankroll = computed(() => Math.min(...(props.ror.bankrolls || [1000])))

function mapX(b) {
  const span = Math.max(maxBankroll.value - minBankroll.value, 1)
  return padL + ((b - minBankroll.value) / span) * (svgW - padL - padR)
}

function mapY(pct) {
  const clamped = Math.min(Math.max(pct, 0), 55)
  return padT + (1 - clamped / 55) * (svgH - padT - padB)
}

const xTicks = computed(() => {
  const bs = [1000, 3000, 5000, 7500, 10000, 15000].filter((b) => b <= maxBankroll.value)
  return bs.map((b) => ({ b, x: mapX(b) }))
})

function curvePoints(stratKey, field) {
  const rows = (props.ror.table || [])
    .filter((r) => r.strategy_key === stratKey)
    .sort((a, b) => a.bankroll - b.bankroll)
  return rows.map((r) => `${mapX(r.bankroll).toFixed(1)},${mapY(r[field] ?? 0).toFixed(1)}`).join(' ')
}

function rorColor(pct) {
  if (pct <= 1.0) return 'nw-pos'
  if (pct <= 5.0) return ''
  return 'nw-neg'
}

function formatUsd(v, signed = false) {
  const n = Number(v)
  const sign = signed ? (n >= 0 ? '+' : '-') : (n < 0 ? '-' : '')
  return `${sign}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}
</script>

<style scoped>
.ror-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
}

.ctrl {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 0.74rem;
  color: var(--nw-text-muted);
}

.profile-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: 12px;
}

.profile-card {
  background: var(--nw-bg-elev);
  border: 1px solid var(--nw-border);
  border-radius: 8px;
  padding: 13px 15px;
}

.profile-title {
  font-weight: 700;
  font-size: 0.9rem;
  margin-bottom: 8px;
  color: var(--nw-accent);
}

.profile-stats {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 5px 12px;
  font-size: 0.8rem;
}
</style>
