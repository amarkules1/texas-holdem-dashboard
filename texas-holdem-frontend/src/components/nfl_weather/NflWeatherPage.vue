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
        <button class="nw-btn nw-btn-primary" @click="toggleSubscribePanel">
          {{ showSubscribe ? 'Hide Alert Signup' : 'Get Email Alerts' }}
        </button>
      </div>
    </header>

    <!-- Public Email Alert Signup Panel -->
    <section v-if="showSubscribe" class="nw-card nw-subscribe-card">
      <div class="nw-card-header" style="margin-bottom: 10px;">
        <div>
          <div class="nw-card-title">Subscribe to Bet Trigger Email Alerts</div>
          <div class="nw-card-subtitle">
            Receive one condensed email whenever new 4d or 2d plays trigger. Unsubscribe anytime with a single click from any email.
          </div>
        </div>
      </div>

      <form @submit.prevent="submitPublicSubscribe" class="nw-sub-form">
        <input
          class="nw-input"
          type="email"
          v-model="subForm.email"
          placeholder="you@example.com"
          required
          style="min-width: 230px; flex: 1;"
        />
        <input
          class="nw-input"
          type="text"
          v-model="subForm.name"
          placeholder="Name (optional)"
          maxlength="100"
          style="min-width: 150px;"
        />
        <label class="nw-chk-label">
          <input type="checkbox" v-model="subForm.notify_4d" />
          4d Unders (96h)
        </label>
        <label class="nw-chk-label">
          <input type="checkbox" v-model="subForm.notify_2d" />
          2d O/U (48h)
        </label>
        <button class="nw-btn nw-btn-primary" type="submit" :disabled="subLoading">
          <span v-if="subLoading" class="nw-spinner"></span>
          {{ subLoading ? 'Subscribing...' : 'Subscribe' }}
        </button>
      </form>

      <div
        v-if="subFeedback"
        class="nw-toast"
        :class="subFeedback.ok ? 'nw-toast-ok' : 'nw-toast-err'"
        style="margin-top: 12px; margin-bottom: 0;"
      >
        <span>{{ subFeedback.text }}</span>
        <button class="nw-btn" style="padding: 4px 10px; font-size: 0.75rem;" @click="subFeedback = null">Dismiss</button>
      </div>
    </section>

    <!-- Toast Notification -->
    <div v-if="toast" class="nw-toast" :class="toast.ok ? 'nw-toast-ok' : 'nw-toast-err'">
      <span>{{ toast.text }}</span>
      <button class="nw-btn" style="padding: 4px 10px; font-size: 0.76rem;" @click="toast = null">Dismiss</button>
    </div>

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
        :ror="stats.risk_of_ruin"
        :watchlist-count="stats.watchlist?.length || 0"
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
import { onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import './nflWeather.css'
import { NFL_WEATHER_API, formatLocalDateTime } from './api'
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

const showSubscribe = ref(false)
const subLoading = ref(false)
const subFeedback = ref(null)
const subForm = reactive({
  email: '',
  name: '',
  notify_4d: true,
  notify_2d: true,
})

function toggleSubscribePanel() {
  showSubscribe.value = !showSubscribe.value
  if (!showSubscribe.value) {
    subFeedback.value = null
  }
}

async function submitPublicSubscribe() {
  subLoading.value = true
  subFeedback.value = null
  try {
    const res = await fetch(`${NFL_WEATHER_API}/subscribe`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        email: subForm.email,
        name: subForm.name,
        notify_4d: subForm.notify_4d,
        notify_2d: subForm.notify_2d,
      }),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      subFeedback.value = {
        ok: false,
        text: data.message || (res.status === 429
          ? 'Too many subscribe requests. Please wait a minute and try again.'
          : `Subscription failed (${res.status}).`),
      }
      return
    }
    subFeedback.value = { ok: true, text: data.message || 'Subscribed to email alerts!' }
    subForm.email = ''
    subForm.name = ''
    subForm.notify_4d = true
    subForm.notify_2d = true
  } catch (err) {
    subFeedback.value = { ok: false, text: `Request failed: ${err.message}` }
  } finally {
    subLoading.value = false
  }
}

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
const pageLimit = 20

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

function formatShortIso(iso) {
  return formatLocalDateTime(iso, 'Never')
}

onMounted(loadAll)
</script>

<style scoped>
.nw-subscribe-card {
  border-color: rgba(56, 189, 248, 0.35);
  background: linear-gradient(180deg, rgba(56, 189, 248, 0.06), var(--nw-bg-card));
}

.nw-sub-form {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}

.nw-chk-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.82rem;
  color: var(--nw-text-muted);
  cursor: pointer;
  user-select: none;
}
</style>
