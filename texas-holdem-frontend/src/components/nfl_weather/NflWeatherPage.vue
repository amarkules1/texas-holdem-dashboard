<template>
  <div class="nfl-weather-page">
    <!-- Top Header -->
    <header class="nw-topbar">
      <div class="nw-brand">
        <h1>
          NFL Weather O/U Edge
          <span class="nw-badge nw-badge-4d" style="font-size: 0.72rem;">V2 Model</span>
        </h1>
        <div class="nw-brand-sub">
          Automated hourly weather + Michigan sportsbook O/U scraper &amp; EV-aware V2 Under model
          (4d &amp; 2d Adverse-Weather Unders, Reg/Postseason)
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

    <!-- Public Email Alert Signup Panel (V2 Triggers Only) -->
    <section v-if="showSubscribe" class="nw-card nw-subscribe-card">
      <div class="nw-card-header" style="margin-bottom: 10px;">
        <div>
          <div class="nw-card-title">Subscribe to V2 Bet Trigger Email Alerts</div>
          <div class="nw-card-subtitle">
            Receive one condensed email whenever new V2 4d or 2d Under plays trigger. Unsubscribe anytime with a single click from any email.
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
          2d Unders (48h)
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

    <!-- Navigation Tabs (V1 Legacy Tab is ONLY visible when logged in as Admin) -->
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
      <button
        v-if="adminAuth.authenticated"
        class="nw-tab-btn nw-tab-v1"
        :class="{ active: activeTab === 'v1' }"
        @click="setTab('v1')"
      >
        V1 Model (Legacy)
      </button>
      <button class="nw-tab-btn" :class="{ active: activeTab === 'admin' }" @click="setTab('admin')">
        Admin
      </button>
    </nav>

    <div v-if="initialLoading" class="nw-card nw-muted" style="text-align: center; padding: 48px;">
      Loading NFL Weather Betting Dashboard...
    </div>

    <template v-else-if="stats">
      <!-- Public V2 Tabs -->
      <BetsTable
        v-if="activeTab === 'bets'"
        model-version="v2"
        :bets="bets"
        :total="betsTotal"
        :loading="betsLoading"
        :watchlist="stats.watchlist"
        @filter-change="onFilterChange"
        @load-more="loadMoreBets"
      />

      <ModelStatsPanel
        v-if="activeTab === 'stats'"
        model-version="v2"
        :models="stats.models"
        :performance="stats.performance"
        :ror="stats.risk_of_ruin"
        :watchlist-count="stats.watchlist?.length || 0"
      />

      <RiskOfRuinPanel
        v-if="activeTab === 'ror'"
        model-version="v2"
        :ror="stats.risk_of_ruin"
        @recalculate="onRecalculateRor"
      />

      <SportsbooksPanel
        v-if="activeTab === 'books'"
        :by-sportsbook="stats.performance.by_sportsbook"
        :total-bets="stats.performance.combined.bets"
      />

      <!-- Admin-Only Hidden V1 Legacy Tab -->
      <div v-if="activeTab === 'v1' && adminAuth.authenticated">
        <div class="nw-card nw-v1-banner">
          <div class="nw-card-header" style="margin-bottom: 0;">
            <div>
              <div class="nw-card-title" style="display: flex; align-items: center; gap: 8px;">
                <span>V1 Legacy Model (Admin-Only)</span>
                <span class="nw-badge nw-badge-2d">Hidden from Public &middot; No Email Alerts</span>
              </div>
              <div class="nw-card-subtitle">
                Continues tracking live V1 5-feature OLS predictions and triggers (<code>4d_under_0.5</code> &amp; <code>2d_both_0.5</code>)
                for side-by-side comparison against V2.
              </div>
            </div>
            <div class="nw-pill-group">
              <button
                class="nw-pill-btn"
                :class="{ active: v1SubTab === 'bets' }"
                @click="v1SubTab = 'bets'"
              >
                V1 Bets &amp; Watchlist
              </button>
              <button
                class="nw-pill-btn"
                :class="{ active: v1SubTab === 'stats' }"
                @click="v1SubTab = 'stats'"
              >
                V1 Fit (R&sup2;) &amp; Performance
              </button>
              <button
                class="nw-pill-btn"
                :class="{ active: v1SubTab === 'ror' }"
                @click="v1SubTab = 'ror'"
              >
                V1 Risk of Ruin
              </button>
            </div>
          </div>
        </div>

        <div v-if="v1InitialLoading" class="nw-card nw-muted" style="text-align: center; padding: 36px;">
          Loading V1 Legacy Model data...
        </div>
        <template v-else-if="v1Stats">
          <BetsTable
            v-if="v1SubTab === 'bets'"
            model-version="v1"
            :bets="v1Bets"
            :total="v1BetsTotal"
            :loading="v1BetsLoading"
            :watchlist="v1Stats.watchlist"
            @filter-change="onV1FilterChange"
            @load-more="loadMoreV1Bets"
          />

          <ModelStatsPanel
            v-if="v1SubTab === 'stats'"
            model-version="v1"
            :models="v1Stats.models"
            :performance="v1Stats.performance"
            :ror="v1Stats.risk_of_ruin"
            :watchlist-count="v1Stats.watchlist?.length || 0"
          />

          <RiskOfRuinPanel
            v-if="v1SubTab === 'ror'"
            model-version="v1"
            :ror="v1Stats.risk_of_ruin"
            @recalculate="onRecalculateV1Ror"
          />
        </template>
      </div>

      <AdminPanel
        v-if="activeTab === 'admin'"
        :initial-authenticated="adminAuth.authenticated"
        :initial-password="adminAuth.password"
        @auth-change="onAdminAuthChange"
        @scrape-complete="onScrapeComplete"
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

const SESSION_KEY = 'nfl_weather_admin_pw'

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

// V2 Public State
const stats = ref(null)
const bets = ref([])
const betsTotal = ref(0)
const betsLoading = ref(false)

// Admin Authentication & V1 Legacy State (only loaded when admin is logged in)
const adminAuth = reactive({
  authenticated: false,
  password: '',
})
const v1SubTab = ref('bets')
const v1InitialLoading = ref(false)
const v1Stats = ref(null)
const v1Bets = ref([])
const v1BetsTotal = ref(0)
const v1BetsLoading = ref(false)
const v1RorParams = ref({ bankroll: 5000, unit: 100 })
const v1CurrentFilters = ref({ status: 'all', strategy: 'all', source: 'all', search: '' })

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
    subFeedback.value = { ok: true, text: data.message || 'Subscribed to V2 email alerts!' }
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

async function setTab(tab) {
  if (tab === 'v1' && !adminAuth.authenticated) {
    return
  }
  activeTab.value = tab
  const targetPath = tab === 'admin' ? '/nfl-weather/admin' : '/nfl-weather'
  if (route.path !== targetPath) {
    router.replace(targetPath)
  }
  if (tab === 'v1' && !v1Stats.value) {
    await loadV1All()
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

// ---- Admin-Only V1 Fetchers ----

function adminHeaders() {
  return { 'X-Admin-Password': adminAuth.password }
}

async function checkSavedAdminSession() {
  const saved = sessionStorage.getItem(SESSION_KEY)
  if (!saved) return
  try {
    const res = await fetch(`${NFL_WEATHER_API}/admin/verify`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: saved }),
    })
    const data = await res.json().catch(() => ({}))
    if (res.ok && data.authenticated) {
      adminAuth.authenticated = true
      adminAuth.password = saved
    } else {
      sessionStorage.removeItem(SESSION_KEY)
    }
  } catch {
    // Ignore network errors during background session check
  }
}

function clearV1State() {
  v1Stats.value = null
  v1Bets.value = []
  v1BetsTotal.value = 0
}

function onAdminAuthChange({ authenticated, password }) {
  adminAuth.authenticated = Boolean(authenticated)
  adminAuth.password = password || ''
  if (!adminAuth.authenticated) {
    clearV1State()
    if (activeTab.value === 'v1') {
      activeTab.value = 'bets'
    }
  }
}

async function fetchV1Stats() {
  if (!adminAuth.authenticated) return
  const q = new URLSearchParams({
    bankroll: String(v1RorParams.value.bankroll),
    unit: String(v1RorParams.value.unit),
  })
  const res = await fetch(`${NFL_WEATHER_API}/admin/v1/stats?${q}`, { headers: adminHeaders() })
  if (res.status === 401) {
    onAdminAuthChange({ authenticated: false, password: '' })
    return
  }
  if (!res.ok) throw new Error(`V1 stats fetch failed (${res.status})`)
  v1Stats.value = await res.json()
}

async function fetchV1Bets(append = false) {
  if (!adminAuth.authenticated) return
  v1BetsLoading.value = true
  try {
    const offset = append ? v1Bets.value.length : 0
    const q = new URLSearchParams({
      status: v1CurrentFilters.value.status,
      strategy: v1CurrentFilters.value.strategy,
      source: v1CurrentFilters.value.source,
      search: v1CurrentFilters.value.search,
      limit: String(pageLimit),
      offset: String(offset),
    })
    const res = await fetch(`${NFL_WEATHER_API}/admin/v1/bets?${q}`, { headers: adminHeaders() })
    if (res.status === 401) {
      onAdminAuthChange({ authenticated: false, password: '' })
      return
    }
    if (!res.ok) throw new Error(`V1 bets fetch failed (${res.status})`)
    const data = await res.json()
    v1BetsTotal.value = data.total
    v1Bets.value = append ? [...v1Bets.value, ...data.bets] : data.bets
  } finally {
    v1BetsLoading.value = false
  }
}

async function loadV1All() {
  if (!adminAuth.authenticated) return
  v1InitialLoading.value = !v1Stats.value
  try {
    await Promise.all([fetchV1Stats(), fetchV1Bets(false)])
  } catch (err) {
    toast.value = { ok: false, text: `Failed to load V1 model data: ${err.message}` }
  } finally {
    v1InitialLoading.value = false
  }
}

async function loadAll() {
  try {
    await Promise.all([fetchStats(), fetchBets(false), checkSavedAdminSession()])
  } catch (err) {
    toast.value = { ok: false, text: `Failed to load dashboard data: ${err.message}` }
  } finally {
    initialLoading.value = false
  }
}

async function onScrapeComplete() {
  await Promise.all([
    fetchStats(),
    fetchBets(false),
    ...(adminAuth.authenticated && v1Stats.value ? [fetchV1Stats(), fetchV1Bets(false)] : []),
  ])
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

function onV1FilterChange(f) {
  v1CurrentFilters.value = f
  fetchV1Bets(false)
}

function loadMoreV1Bets() {
  fetchV1Bets(true)
}

async function onRecalculateV1Ror({ bankroll, unit }) {
  v1RorParams.value = { bankroll, unit }
  await fetchV1Stats()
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

.nw-v1-banner {
  border-color: rgba(167, 139, 250, 0.4);
  background: linear-gradient(180deg, rgba(167, 139, 250, 0.08), var(--nw-bg-card));
}

.nw-tab-v1 {
  color: #c4b5fd !important;
}

.nw-tab-v1.active {
  color: #c4b5fd !important;
  border-bottom-color: #a78bfa !important;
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
