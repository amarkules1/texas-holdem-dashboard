<template>
  <div>
    <!-- Recommended & Historical Bets Table (Most Recent First) -->
    <div class="nw-card">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">
            {{ isV1 ? 'V1 Legacy Tracked Bets (Most Recent First)' : 'Recommended & Tracked Bets — V2 Model (Most Recent First)' }}
          </div>
          <div class="nw-card-subtitle" v-if="!isV1">
            <strong>How to bet:</strong> Active plays appear at the top marked <strong>ACTIONABLE</strong> once a regular or postseason
            outdoor game hits its <strong>4-day (96h)</strong> or <strong>2-day (48h)</strong> check with predicted weather deviation
            <strong>&le; &minus;0.5 pts</strong> and <strong>EV &ge; +0.5%</strong>. Place a flat-unit <strong>UNDER</strong> wager on the
            listed <strong>Line</strong> at the <strong>Best MI Book</strong> (EV-selected across clean lines &amp; vig). Showing {{ bets.length }} of {{ total }} bets ($100 flat stake).
          </div>
          <div class="nw-card-subtitle" v-else>
            <strong>Legacy V1 baseline:</strong> Tracks the original 5-feature OLS model (4d Unders &le; &minus;0.5 and 2d Overs/Unders &plusmn;0.5,
            including preseason and raw line-first book selection). No email alerts are sent for V1 triggers. Showing {{ bets.length }} of {{ total }} bets ($100 flat stake).
          </div>
        </div>
      </div>

      <div class="nw-filter-bar">
        <div class="nw-pill-group">
          <button
            v-for="opt in statusOpts"
            :key="opt.val"
            class="nw-pill-btn"
            :class="{ active: filters.status === opt.val }"
            @click="setFilter('status', opt.val)"
          >
            {{ opt.label }}
          </button>
        </div>

        <div class="nw-pill-group">
          <button
            v-for="opt in stratOpts"
            :key="opt.val"
            class="nw-pill-btn"
            :class="{ active: filters.strategy === opt.val }"
            @click="setFilter('strategy', opt.val)"
          >
            {{ opt.label }}
          </button>
        </div>

        <div class="nw-pill-group">
          <button
            v-for="opt in sourceOpts"
            :key="opt.val"
            class="nw-pill-btn"
            :class="{ active: filters.source === opt.val }"
            @click="setFilter('source', opt.val)"
          >
            {{ opt.label }}
          </button>
        </div>

        <input
          class="nw-input"
          type="text"
          v-model="filters.search"
          @input="debouncedEmit"
          placeholder="Search team, venue, book..."
          style="min-width: 210px;"
        />
      </div>

      <div v-if="loading" class="nw-muted" style="padding: 28px; text-align: center;">Loading bets...</div>
      <div v-else-if="!bets.length" class="nw-muted" style="padding: 28px; text-align: center;">
        No bets match the current filters.
      </div>
      <div v-else class="nw-table-wrap">
        <table>
          <thead>
            <tr>
              <th>Game Date</th>
              <th>Matchup &amp; Venue</th>
              <th>Strategy</th>
              <th>Bet</th>
              <th>Best MI Book</th>
              <th class="nw-num">Line / Odds</th>
              <th class="nw-num">{{ isV1 ? 'Pred Edge' : 'Pred Edge / EV' }}</th>
              <th>Forecast Weather</th>
              <th class="nw-num">Final Total</th>
              <th>Status</th>
              <th class="nw-num">P&amp;L ($100)</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="b in bets"
              :key="b.id"
              :class="{ 'nw-row-pending': b.status === 'pending' }"
            >
              <td style="white-space: nowrap;">
                <div><strong>{{ formatLocalDate(b.kickoff_utc, b.game_date) }}</strong></div>
                <div class="nw-dim" style="font-size: 0.73rem;">
                  <template v-if="b.status === 'pending' && b.kickoff_utc">
                    {{ formatLocalTime(b.kickoff_utc) }}
                    <span v-if="b.week">&middot; Wk {{ b.week }}</span>
                  </template>
                  <template v-else>
                    {{ b.season }} <span v-if="b.week">&middot; Wk {{ b.week }}</span>
                  </template>
                </div>
              </td>
              <td>
                <div>
                  <strong>{{ b.away_team }} @ {{ b.home_team }}</strong>
                  <span v-if="!b.is_historical_cv" class="nw-badge nw-badge-live" style="margin-left: 6px;">LIVE</span>
                </div>
                <div class="nw-muted" style="font-size: 0.75rem;">{{ b.venue_name || 'Outdoor Stadium' }}</div>
              </td>
              <td>
                <span class="nw-badge" :class="is4dStrategy(b.strategy) ? 'nw-badge-4d' : 'nw-badge-2d'">
                  {{ b.strategy_label }}
                </span>
              </td>
              <td>
                <span class="nw-badge" :class="b.side === 'Under' ? 'nw-badge-under' : 'nw-badge-over'">
                  {{ b.side.toUpperCase() }}
                </span>
              </td>
              <td style="white-space: nowrap;">
                <strong>{{ b.sportsbook_name }}</strong>
              </td>
              <td class="nw-num">
                <strong>{{ b.line.toFixed(1) }}</strong>
                <span class="nw-muted"> ({{ formatOdds(b.american_odds) }})</span>
              </td>
              <td class="nw-num" :class="b.predicted_deviation < 0 ? 'badge-text-under' : 'badge-text-over'">
                <div><strong>{{ formatSigned(b.predicted_deviation) }} pts</strong></div>
                <div v-if="b.ev_pct !== null && b.ev_pct !== undefined" class="nw-pos" style="font-size: 0.72rem;">
                  {{ formatSigned(b.ev_pct, 1) }}% EV
                </div>
              </td>
              <td>
                <div class="nw-weather-pills">
                  <span class="nw-w-chip" :class="{ 'nw-w-chip-hot': b.pred_wind_mph >= 12 }" v-if="b.pred_wind_mph !== null">
                    {{ b.pred_wind_mph }} mph
                  </span>
                  <span class="nw-w-chip nw-w-chip-hot" v-if="b.pred_rain_in > 0">
                    {{ b.pred_rain_in }}" rain
                  </span>
                  <span class="nw-w-chip nw-w-chip-hot" v-if="b.pred_snow_in > 0">
                    {{ b.pred_snow_in }}" snow
                  </span>
                  <span class="nw-w-chip" v-if="b.pred_temp_f !== null">
                    {{ Math.round(b.pred_temp_f) }}&deg;F
                  </span>
                </div>
              </td>
              <td class="nw-num">
                <span v-if="b.total_score !== null">
                  <strong>{{ b.total_score }}</strong>
                  <span class="nw-dim" style="font-size: 0.74rem;"> ({{ b.away_score }}-{{ b.home_score }})</span>
                </span>
                <span v-else class="nw-dim">Pending</span>
              </td>
              <td>
                <span class="nw-badge" :class="'nw-badge-' + b.status">
                  {{ b.status === 'pending' ? 'ACTIONABLE' : b.status.toUpperCase() }}
                </span>
              </td>
              <td class="nw-num">
                <span v-if="b.pnl !== null" :class="b.pnl > 0 ? 'nw-pos' : b.pnl < 0 ? 'nw-neg' : 'nw-muted'">
                  {{ formatUsd(b.pnl, true) }}
                </span>
                <span v-else class="nw-dim">&mdash;</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="bets.length < total" style="margin-top: 14px; text-align: center;">
        <button class="nw-btn" @click="$emit('load-more')" :disabled="loading">
          Load {{ Math.min(20, total - bets.length) }} More ({{ total - bets.length }} remaining)
        </button>
      </div>
    </div>

    <!-- Upcoming Outdoor Watchlist (Live Signals Approaching 4d / 2d Trigger Windows) -->
    <div v-if="watchlist && watchlist.length" class="nw-card">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">
            {{ isV1 ? 'Upcoming Outdoor NFL Watchlist (V1 Legacy Signals)' : 'Upcoming Outdoor NFL Watchlist (Live Forecasts & V2 Signals)' }}
          </div>
          <div class="nw-card-subtitle" v-if="!isV1">
            Lookahead of upcoming regular &amp; postseason outdoor games approaching their single-shot
            <strong>4d (96h, Under &le; &minus;0.5 &amp; EV &ge; +0.5%)</strong> and
            <strong>2d (48h, Under &le; &minus;0.5 &amp; EV &ge; +0.5%)</strong> checks. Once a signal fires,
            <strong>Best MI Under</strong> locks to that signal's snapshot and any triggered play appears in Recommended Bets above.
          </div>
          <div class="nw-card-subtitle" v-else>
            Lookahead of upcoming outdoor games approaching their V1 single-shot <strong>4d (96h, Unders &le; &minus;0.5)</strong> and
            <strong>2d (48h, Over/Under &plusmn;0.5)</strong> triggers.
          </div>
        </div>
        <button class="nw-btn" @click="showAllWatchlist = !showAllWatchlist">
          {{ showAllWatchlist ? 'Show Next 10' : `Show All (${watchlist.length})` }}
        </button>
      </div>

      <div class="nw-table-wrap">
        <table>
          <thead>
            <tr>
              <th>Kickoff ({{ localTzAbbr }})</th>
              <th>Matchup &amp; Venue</th>
              <th>Signals</th>
              <th :title="isV1 ? 'Best Michigan sportsbook lines at the time of the most recent signal (or live)' : 'EV-optimal clean Michigan sportsbook Under line'">
                {{ isV1 ? 'Best MI Under / Over' : 'Best MI Under (EV)' }}
              </th>
              <th>Live Weather</th>
              <th class="nw-num">{{ isV1 ? 'Consensus Mean' : 'Clean Median' }}</th>
              <th class="nw-num">Hrs Out</th>
              <th class="nw-num" title="Live preview only — evaluated once at the 96h mark (94–96.5h)">4d Preview</th>
              <th class="nw-num" title="Live preview only — evaluated once at the 48h mark (46–48.5h)">2d Preview</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="g in visibleWatchlist"
              :key="g.game_id"
              :class="{ 'nw-row-pending': g.locked_bets && g.locked_bets.length > 0 }"
            >
              <td style="white-space: nowrap;">
                <div><strong>{{ formatLocalShortDate(g.kickoff_utc, g.game_date) }}</strong></div>
                <div class="nw-dim" style="font-size: 0.74rem;">{{ formatLocalTime(g.kickoff_utc) }}</div>
              </td>
              <td>
                <div><strong>{{ g.away_team }} @ {{ g.home_team }}</strong> <span class="nw-dim" v-if="g.week">Wk {{ g.week }}</span></div>
                <div class="nw-muted" style="font-size: 0.75rem;">{{ g.venue_name || 'Outdoor Venue' }}</div>
              </td>
              <td>
                <div style="display: flex; flex-direction: column; gap: 4px; align-items: flex-start;">
                  <span v-if="g.status_4d" class="nw-badge" :class="evalBadgeClass(g.status_4d.state)">
                    {{ g.status_4d.text }}
                  </span>
                  <span v-if="g.status_2d" class="nw-badge" :class="evalBadgeClass(g.status_2d.state)">
                    {{ g.status_2d.text }}
                  </span>
                </div>
              </td>
              <td
                style="font-size: 0.78rem; white-space: nowrap;"
                :title="g.best_odds_captured_at ? `Captured ${formatLocalDateTime(g.best_odds_captured_at)}` : ''"
              >
                <div v-if="g.best_under">
                  <span class="nw-badge nw-badge-under">U {{ g.best_under.line }}</span>
                  {{ g.best_under.sportsbook_name }} ({{ formatOdds(g.best_under.american_odds) }})
                </div>
                <div v-if="isV1 && g.best_over" style="margin-top: 3px;">
                  <span class="nw-badge nw-badge-over">O {{ g.best_over.line }}</span>
                  {{ g.best_over.sportsbook_name }} ({{ formatOdds(g.best_over.american_odds) }})
                </div>
                <div v-if="(g.best_under || (isV1 && g.best_over)) && (g.best_odds_source === '4d' || g.best_odds_source === '2d')" class="nw-dim" style="font-size: 0.7rem; margin-top: 3px;">
                  Locked at {{ g.best_odds_source }} signal
                </div>
                <span v-if="!g.best_under && !(isV1 && g.best_over)" class="nw-dim">No odds posted yet</span>
              </td>
              <td>
                <div class="nw-weather-pills" v-if="g.pred_temp_f !== null || g.pred_wind_mph !== null">
                  <span class="nw-w-chip" :class="{ 'nw-w-chip-hot': g.pred_wind_mph >= 12 }" v-if="g.pred_wind_mph !== null">{{ g.pred_wind_mph }} mph</span>
                  <span class="nw-w-chip" :class="{ 'nw-w-chip-hot': g.pred_rain_in > 0.01 }" v-if="g.pred_rain_in > 0">{{ g.pred_rain_in }}" rain</span>
                  <span class="nw-w-chip nw-w-chip-hot" v-if="g.pred_snow_in > 0">{{ g.pred_snow_in }}" snow</span>
                  <span class="nw-w-chip" v-if="g.pred_temp_f !== null">{{ Math.round(g.pred_temp_f) }}&deg;F</span>
                </div>
                <span v-else class="nw-dim">Pending forecast</span>
                <div v-if="forecastInfo(g)" style="margin-top: 4px;">
                  <a
                    :href="forecastInfo(g).url"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="nw-forecast-link"
                    :title="`View ${forecastInfo(g).modelName} forecast on Windy for ${g.venue_name || g.home_team}`"
                  >
                    {{ forecastInfo(g).label }} &#8599;
                  </a>
                </div>
              </td>
              <td class="nw-num">
                <span v-if="g.mean_line !== null">{{ g.mean_line.toFixed(1) }}</span>
                <span v-else class="nw-dim">&mdash;</span>
                <div class="nw-dim" style="font-size: 0.72rem;" v-if="g.num_books">{{ g.num_books }} MI books</div>
              </td>
              <td class="nw-num">{{ g.hours_to_kickoff }}h</td>
              <td class="nw-num" :class="g.in_4d_window ? predClass(g.pred_dev_4d, true, g.ev_4d) : 'nw-dim'">
                <div>{{ g.pred_dev_4d !== null ? formatSigned(g.pred_dev_4d) : '—' }}</div>
                <div v-if="!isV1 && g.ev_4d !== null && g.ev_4d !== undefined" style="font-size: 0.7rem;" :class="g.ev_4d >= 0.5 && g.pred_dev_4d <= -0.5 ? 'nw-pos' : 'nw-dim'">
                  {{ formatSigned(g.ev_4d, 1) }}% EV
                </div>
              </td>
              <td class="nw-num" :class="g.in_2d_window ? predClass(g.pred_dev_2d, !isV1, g.ev_2d) : 'nw-dim'">
                <div>{{ g.pred_dev_2d !== null ? formatSigned(g.pred_dev_2d) : '—' }}</div>
                <div v-if="!isV1 && g.ev_2d !== null && g.ev_2d !== undefined" style="font-size: 0.7rem;" :class="g.ev_2d >= 0.5 && g.pred_dev_2d <= -0.5 ? 'nw-pos' : 'nw-dim'">
                  {{ formatSigned(g.ev_2d, 1) }}% EV
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<script setup>
/* global defineProps, defineEmits */
import { computed, reactive, ref, watch } from 'vue'
import {
  formatLocalDate,
  formatLocalDateTime,
  formatLocalShortDate,
  formatLocalTime,
  getForecastLink,
  getLocalTzAbbr,
} from './api'

const localTzAbbr = getLocalTzAbbr()

const props = defineProps({
  bets: { type: Array, default: () => [] },
  total: { type: Number, default: 0 },
  loading: { type: Boolean, default: false },
  watchlist: { type: Array, default: () => [] },
  modelVersion: { type: String, default: 'v2' },
})

const emit = defineEmits(['filter-change', 'load-more'])

const isV1 = computed(() => props.modelVersion === 'v1')

const showAllWatchlist = ref(false)
const visibleWatchlist = computed(() =>
  showAllWatchlist.value ? props.watchlist : props.watchlist.slice(0, 10)
)

const filters = reactive({
  status: 'all',
  strategy: 'all',
  source: 'all',
  search: '',
})

watch(
  () => props.modelVersion,
  () => {
    filters.strategy = 'all'
  }
)

const statusOpts = [
  { val: 'all', label: 'All' },
  { val: 'pending', label: 'Upcoming / Actionable' },
  { val: 'settled', label: 'Settled' },
  { val: 'won', label: 'Won' },
  { val: 'lost', label: 'Lost' },
]

const stratOpts = computed(() =>
  isV1.value
    ? [
        { val: 'all', label: 'Both V1 Strategies' },
        { val: '4d_under_0.5', label: '4d 0.5 Unders' },
        { val: '2d_both_0.5', label: '2d 0.5 O/U' },
      ]
    : [
        { val: 'all', label: 'Both V2 Strategies' },
        { val: 'v2_4d_under', label: '4d Unders (V2)' },
        { val: 'v2_2d_under', label: '2d Unders (V2)' },
      ]
)

const sourceOpts = [
  { val: 'all', label: 'All Bets' },
  { val: 'live', label: 'Live Only' },
  { val: 'historical', label: 'Historical CV' },
]

function is4dStrategy(strat) {
  return strat === 'v2_4d_under' || strat === '4d_under_0.5'
}

let searchTimer = null
function setFilter(key, val) {
  filters[key] = val
  emit('filter-change', { ...filters })
}

function debouncedEmit() {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    emit('filter-change', { ...filters })
  }, 240)
}

function formatOdds(o) {
  if (o === null || o === undefined) return '—'
  const n = Math.round(Number(o))
  return n > 0 ? `+${n}` : `${n}`
}

function formatSigned(v, digits = 2) {
  if (v === null || v === undefined) return '—'
  const n = Number(v)
  return `${n >= 0 ? '+' : ''}${n.toFixed(digits)}`
}

function formatUsd(v, signed = false) {
  const n = Number(v)
  const sign = signed ? (n >= 0 ? '+' : '-') : (n < 0 ? '-' : '')
  return `${sign}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

function forecastInfo(g) {
  return getForecastLink(g.venue_lat, g.venue_lon, g.hours_to_kickoff)
}

function predClass(val, underOnly, evPct = null) {
  if (val === null || val === undefined) return 'nw-dim'
  if (!isV1.value && evPct !== null && evPct !== undefined) {
    return val <= -0.5 && evPct >= 0.5 ? 'nw-pos' : 'nw-muted'
  }
  if (val <= -0.5) return 'nw-pos'
  if (!underOnly && val >= 0.5) return 'nw-pos'
  return 'nw-muted'
}

function evalBadgeClass(state) {
  if (state === 'bet') return 'nw-badge-pending'
  if (state === 'due') return 'nw-badge-over'
  if (state === 'past') return 'nw-badge-push'
  return 'nw-badge-cv'
}
</script>

<style scoped>
.badge-text-under { color: #7dd3fc; }
.badge-text-over { color: #fde68a; }
.nw-forecast-link {
  font-size: 0.72rem;
  color: var(--nw-accent);
  text-decoration: none;
  font-weight: 600;
}
.nw-forecast-link:hover {
  text-decoration: underline;
}
</style>
