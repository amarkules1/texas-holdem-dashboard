<template>
  <div class="nfl-weather-page">
    <!-- Top Header -->
    <header class="nw-topbar">
      <div class="nw-brand">
        <h1>NFL Weather O/U Edge</h1>
        <div class="nw-brand-sub">
          Automated hourly weather + sportsbook O/U scraper &amp; OLS model
          (4d 0.5 Unders &amp; 2d 0.5 Overs/Unders)
        </div>
      </div>

      <div class="nw-topbar-actions">
        <div class="nw-meta-chip" v-if="stats">
          DB: <strong>{{ stats.db_summary.completed_outdoor_games.toLocaleString() }}</strong> outdoor games
          <span v-if="stats.last_scrape">
            &middot; Last scrape: <strong>{{ formatShortIso(stats.last_scrape.finished_at || stats.last_scrape.started_at) }}</strong>
          </span>
        </div>
      </div>
    </header>

    <!-- Toast Notification -->
    <div v-if="toast" class="nw-toast" :class="toast.ok ? 'nw-toast-ok' : 'nw-toast-err'">
      <span>{{ toast.text }}</span>
      <button class="nw-btn" style="padding: 4px 10px; font-size: 0.76rem;" @click="toast = null">Dismiss</button>
    </div>

    <!-- Top KPI Strip -->
    <section class="nw-kpi-grid" v-if="stats">
      <div class="nw-kpi-card">
        <div class="nw-kpi-label">Actionable Pending Bets</div>
        <div class="nw-kpi-value" :class="stats.performance.combined.pending > 0 ? 'nw-pos' : ''">
          {{ stats.performance.combined.pending }}
        </div>
        <div class="nw-kpi-sub">
          ${{ (stats.performance.combined.pending * 100).toLocaleString() }} active risk &middot;
          {{ stats.watchlist?.length || 0 }} upcoming outdoor games
        </div>
      </div>

      <div class="nw-kpi-card">
        <div class="nw-kpi-label">Combined Actual P&amp;L ($100/bet)</div>
        <div class="nw-kpi-value" :class="stats.performance.combined.pnl >= 0 ? 'nw-pos' : 'nw-neg'">
          {{ formatUsd(stats.performance.combined.pnl, true) }}
        </div>
        <div class="nw-kpi-sub">
          {{ stats.performance.combined.wins }}-{{ stats.performance.combined.losses }}-{{ stats.performance.combined.pushes }}
          ({{ stats.performance.combined.win_pct.toFixed(1) }}% win &middot;
          {{ stats.performance.combined.roi_pct >= 0 ? '+' : '' }}{{ stats.performance.combined.roi_pct.toFixed(2) }}% ROI)
        </div>
      </div>

      <div class="nw-kpi-card" v-if="stats.models['4d']">
        <div class="nw-kpi-label">4d 0.5 Unders Model</div>
        <div class="nw-kpi-value nw-pos">
          {{ formatUsd(stats.performance.by_strategy['4d_under_0.5'].pnl, true) }}
        </div>
        <div class="nw-kpi-sub">
          R&sup2; = {{ (stats.models['4d'].r2 * 100).toFixed(2) }}% (p={{ stats.models['4d'].f_pval.toFixed(4) }}) &middot;
          {{ stats.performance.by_strategy['4d_under_0.5'].roi_pct >= 0 ? '+' : '' }}{{ stats.performance.by_strategy['4d_under_0.5'].roi_pct.toFixed(1) }}% ROI
        </div>
      </div>

      <div class="nw-kpi-card" v-if="stats.models['2d']">
        <div class="nw-kpi-label">2d 0.5 Both (O/U) Model</div>
        <div class="nw-kpi-value nw-pos">
          {{ formatUsd(stats.performance.by_strategy['2d_both_0.5'].pnl, true) }}
        </div>
        <div class="nw-kpi-sub">
          R&sup2; = {{ (stats.models['2d'].r2 * 100).toFixed(2) }}% (p={{ stats.models['2d'].f_pval.toFixed(4) }}) &middot;
          {{ stats.performance.by_strategy['2d_both_0.5'].roi_pct >= 0 ? '+' : '' }}{{ stats.performance.by_strategy['2d_both_0.5'].roi_pct.toFixed(1) }}% ROI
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

    <!-- Navigation Tabs -->
    <nav class="nw-tabs">
      <button class="nw-tab-btn" :class="{ active: activeTab === 'bets' }" @click="setTab('bets')">
        Recommended Bets &amp; Watchlist
      </button>
      <button class="nw-tab-btn" :class="{ active: activeTab === 'stats' }" @click="setTab('stats')">
        Model Fit (R&sup2;) &amp; Bet Performance
      </button>
      <button class="nw-tab-btn" :class="{ active: activeTab === 'ror' }" @click="setTab('ror')">
        Risk of Ruin (RoR)
      </button>
      <button class="nw-tab-btn" :class="{ active: activeTab === 'books' }" @click="setTab('books')">
        Sportsbooks &amp; Markets
      </button>
      <button class="nw-tab-btn" :class="{ active: activeTab === 'admin' }" @click="setTab('admin')">
        Admin
      </button>
    </nav>

    <div v-if="initialLoading" class="nw-card nw-muted" style="text-align: center; padding: 48px;">
      Loading NFL Weather Betting Dashboard...
    </div>

    <template v-else-if="stats">
      <BetsTable
        v-if="activeTab === 'bets'"
        :bets="bets"
        :total="betsTotal"
        :loading="betsLoading"
        :watchlist="stats.watchlist"
        @filter-change="onFilterChange"
        @load-more="loadMoreBets"
      />

      <ModelStatsPanel
        v-if="activeTab === 'stats'"
        :models="stats.models"
        :performance="stats.performance"
      />

      <RiskOfRuinPanel
        v-if="activeTab === 'ror'"
        :ror="stats.risk_of_ruin"
        @recalculate="onRecalculateRor"
      />

      <SportsbooksPanel
        v-if="activeTab === 'books'"
        :by-sportsbook="stats.performance.by_sportsbook"
        :total-bets="stats.performance.combined.bets"
      />

      <AdminPanel
        v-if="activeTab === 'admin'"
        @scrape-complete="loadAll"
      />
    </template>
  </div>
</template>

<script setup>
/* global defineProps */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import './nflWeather.css'
import { NFL_WEATHER_API } from './api'
import BetsTable from './BetsTable.vue'
import ModelStatsPanel from './ModelStatsPanel.vue'
import RiskOfRuinPanel from './RiskOfRuinPanel.vue'
import SportsbooksPanel from './SportsbooksPanel.vue'
import AdminPanel from './AdminPanel.vue'

const props = defineProps({
  initialTab: { type: String, default: '' },
})

const route = useRoute()
const router = useRouter()

const activeTab = ref(
  props.initialTab === 'admin' || route.path === '/nfl-weather/admin' ? 'admin' : 'bets'
)
const initialLoading = ref(true)
const toast = ref(null)

const stats = ref(null)
const bets = ref([])
const betsTotal = ref(0)
const betsLoading = ref(false)

watch(
  () => route.path,
  (newPath) => {
    if (newPath === '/nfl-weather/admin') {
      activeTab.value = 'admin'
    } else if (newPath === '/nfl-weather' && activeTab.value === 'admin') {
      activeTab.value = 'bets'
    }
  }
)

function setTab(tab) {
  activeTab.value = tab
  const targetPath = tab === 'admin' ? '/nfl-weather/admin' : '/nfl-weather'
  if (route.path !== targetPath) {
    router.replace(targetPath)
  }
}

const rorParams = ref({ bankroll: 5000, unit: 100 })
const currentFilters = ref({ status: 'all', strategy: 'all', source: 'all', search: '' })
const pageLimit = 100

const headlineRor = computed(() => {
  const rows = stats.value?.risk_of_ruin?.table || []
  const targetB = stats.value?.risk_of_ruin?.custom_bankroll || 5000
  return rows.find((r) => r.strategy_key === 'combined' && r.bankroll === targetB) || null
})

async function fetchStats() {
  const q = new URLSearchParams({
    bankroll: String(rorParams.value.bankroll),
    unit: String(rorParams.value.unit),
  })
  const res = await fetch(`${NFL_WEATHER_API}/stats?${q}`)
  if (!res.ok) throw new Error(`Stats fetch failed (${res.status})`)
  stats.value = await res.json()
}

async function fetchBets(append = false) {
  betsLoading.value = true
  try {
    const offset = append ? bets.value.length : 0
    const q = new URLSearchParams({
      status: currentFilters.value.status,
      strategy: currentFilters.value.strategy,
      source: currentFilters.value.source,
      search: currentFilters.value.search,
      limit: String(pageLimit),
      offset: String(offset),
    })
    const res = await fetch(`${NFL_WEATHER_API}/bets?${q}`)
    if (!res.ok) throw new Error(`Bets fetch failed (${res.status})`)
    const data = await res.json()
    betsTotal.value = data.total
    bets.value = append ? [...bets.value, ...data.bets] : data.bets
  } finally {
    betsLoading.value = false
  }
}

async function loadAll() {
  try {
    await Promise.all([fetchStats(), fetchBets(false)])
  } catch (err) {
    toast.value = { ok: false, text: `Failed to load dashboard data: ${err.message}` }
  } finally {
    initialLoading.value = false
  }
}

function onFilterChange(f) {
  currentFilters.value = f
  fetchBets(false)
}

function loadMoreBets() {
  fetchBets(true)
}

async function onRecalculateRor({ bankroll, unit }) {
  rorParams.value = { bankroll, unit }
  await fetchStats()
}

function formatUsd(v, signed = false) {
  const n = Number(v)
  const sign = signed ? (n >= 0 ? '+' : '-') : (n < 0 ? '-' : '')
  return `${sign}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

function formatShortIso(iso) {
  if (!iso) return 'Never'
  return iso.replace('T', ' ').replace('Z', ' UTC')
}

onMounted(loadAll)
</script>
