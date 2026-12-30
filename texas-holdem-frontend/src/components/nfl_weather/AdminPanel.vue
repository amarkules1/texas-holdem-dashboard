<template>
  <div>
    <!-- Password Login Gate -->
    <div v-if="!authenticated" class="nw-card login-card">
      <div class="nw-card-title" style="margin-bottom: 6px;">Admin Access</div>
      <div class="nw-card-subtitle" style="margin-bottom: 16px;">
        Enter the admin password configured via <code>ADMIN_PASSWORD</code> in <code>.env</code>.
      </div>

      <form @submit.prevent="login" class="login-form">
        <input
          class="nw-input"
          type="password"
          v-model="passwordInput"
          placeholder="Admin password"
          autocomplete="current-password"
          required
        />
        <button class="nw-btn nw-btn-primary" type="submit" :disabled="authLoading">
          <span v-if="authLoading" class="nw-spinner"></span>
          {{ authLoading ? 'Verifying...' : 'Unlock Admin' }}
        </button>
      </form>

      <div v-if="authError" class="nw-neg" style="font-size: 0.82rem; margin-top: 10px;">
        {{ authError }}
      </div>
    </div>

    <!-- Authenticated Admin Dashboard -->
    <template v-else>
      <div class="nw-card">
        <div class="nw-card-header" style="margin-bottom: 0;">
          <div>
            <div class="nw-card-title">Admin Controls &amp; Manual Scrape</div>
            <div class="nw-card-subtitle">
              Trigger an immediate scrape of Michigan sportsbooks, ESPN scores, and Open-Meteo weather, refit V2 &amp; V1 models, and evaluate any due 96h/48h games (email alerts fire for V2 triggers only).
            </div>
          </div>
          <div style="display: flex; gap: 10px; flex-wrap: wrap;">
            <button class="nw-btn nw-btn-primary" @click="triggerScrape" :disabled="scraping">
              <span v-if="scraping" class="nw-spinner"></span>
              {{ scraping ? 'Running Scrape...' : 'Run Hourly Scrape Now' }}
            </button>
            <button class="nw-btn" @click="logout">Lock / Sign Out</button>
          </div>
        </div>

        <div v-if="scrapeMsg" class="nw-toast" :class="scrapeMsg.ok ? 'nw-toast-ok' : 'nw-toast-err'" style="margin-top: 14px; margin-bottom: 0;">
          <span>{{ scrapeMsg.text }}</span>
          <button class="nw-btn" style="padding: 4px 10px; font-size: 0.75rem;" @click="scrapeMsg = null">Dismiss</button>
        </div>
      </div>

      <!-- Email Alert List Management -->
      <div class="nw-card">
        <div class="nw-card-header">
          <div>
            <div class="nw-card-title">Email Alert List (Resend)</div>
            <div class="nw-card-subtitle">
              Multiple triggered bets in the same hourly scrape are condensed into <strong>one email</strong> per active subscriber.
              <span v-if="emailStatus">
                &middot; Sender: <code>{{ emailStatus.from_email }}</code>
              </span>
            </div>
          </div>
          <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
            <span
              v-if="emailStatus"
              class="nw-badge"
              :class="emailStatus.configured ? 'nw-badge-won' : 'nw-badge-over'"
            >
              {{ emailStatus.configured ? 'Resend Connected' : 'RESEND_API_KEY Not Set' }}
            </span>
            <span class="nw-badge nw-badge-4d">{{ activeEmailCount }} Active / {{ subscribers.length }} Total</span>
          </div>
        </div>

        <!-- Test Email Bar -->
        <div class="test-bar">
          <input
            class="nw-input"
            type="email"
            v-model="testEmailTarget"
            placeholder="Optional test email (blank = send to all active subscribers)"
            style="min-width: 280px; flex: 1;"
          />
          <button
            class="nw-btn"
            @click="sendTest"
            :disabled="sendingTest || (emailStatus && !emailStatus.configured)"
          >
            <span v-if="sendingTest" class="nw-spinner"></span>
            {{ sendingTest ? 'Sending Test...' : 'Send Test Digest Email' }}
          </button>
        </div>

        <div v-if="testMsg" class="nw-toast" :class="testMsg.ok ? 'nw-toast-ok' : 'nw-toast-err'" style="margin-bottom: 14px;">
          <span>{{ testMsg.text }}</span>
          <button class="nw-btn" style="padding: 4px 10px; font-size: 0.75rem;" @click="testMsg = null">Dismiss</button>
        </div>

        <form @submit.prevent="addSubscriber" class="email-form">
          <input
            class="nw-input"
            type="email"
            v-model="newSub.email"
            placeholder="recipient@example.com"
            required
            style="min-width: 240px; flex: 1;"
          />
          <input
            class="nw-input"
            type="text"
            v-model="newSub.name"
            placeholder="Name (optional)"
            style="min-width: 160px;"
          />
          <label class="chk-label">
            <input type="checkbox" v-model="newSub.notify_4d" />
            4d Unders
          </label>
          <label class="chk-label">
            <input type="checkbox" v-model="newSub.notify_2d" />
            2d Unders
          </label>
          <button class="nw-btn nw-btn-primary" type="submit" :disabled="emailSubmitting">
            {{ emailSubmitting ? 'Adding...' : 'Add Email' }}
          </button>
        </form>

        <div v-if="emailError" class="nw-neg" style="font-size: 0.82rem; margin-bottom: 10px;">
          {{ emailError }}
        </div>

        <div v-if="!subscribers.length" class="nw-muted" style="padding: 20px; text-align: center;">
          No email recipients added yet. Add your first recipient above.
        </div>
        <div v-else class="nw-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Email</th>
                <th>Name</th>
                <th>Status</th>
                <th>4d Unders</th>
                <th>2d Unders</th>
                <th>Added ({{ localTzAbbr }})</th>
                <th class="nw-num">Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="s in subscribers" :key="s.id">
                <td><strong>{{ s.email }}</strong></td>
                <td class="nw-muted">{{ s.name || '—' }}</td>
                <td>
                  <button
                    class="nw-badge toggle-badge"
                    :class="s.unsubscribed ? 'nw-badge-lost' : s.active ? 'nw-badge-won' : 'nw-badge-push'"
                    :title="s.unsubscribed && s.unsubscribed_at ? `Unsubscribed ${formatLocalDateTime(s.unsubscribed_at)} (click to re-activate)` : 'Click to toggle active status'"
                    @click="toggleField(s, 'active')"
                  >
                    {{ s.unsubscribed ? 'UNSUBSCRIBED' : s.active ? 'ACTIVE' : 'PAUSED' }}
                  </button>
                  <div v-if="s.unsubscribed && s.unsubscribed_at" class="nw-dim" style="font-size: 0.7rem; margin-top: 2px;">
                    {{ formatLocalDateTime(s.unsubscribed_at) }}
                  </div>
                </td>
                <td>
                  <button
                    class="nw-badge toggle-badge"
                    :class="s.notify_4d ? 'nw-badge-4d' : 'nw-badge-cv'"
                    @click="toggleField(s, 'notify_4d')"
                  >
                    {{ s.notify_4d ? 'ON' : 'OFF' }}
                  </button>
                </td>
                <td>
                  <button
                    class="nw-badge toggle-badge"
                    :class="s.notify_2d ? 'nw-badge-2d' : 'nw-badge-cv'"
                    @click="toggleField(s, 'notify_2d')"
                  >
                    {{ s.notify_2d ? 'ON' : 'OFF' }}
                  </button>
                </td>
                <td class="nw-dim" style="white-space: nowrap; font-size: 0.78rem;">{{ formatLocalDateTime(s.created_at) }}</td>
                <td class="nw-num">
                  <button class="nw-btn nw-btn-danger" @click="deleteSubscriber(s)">Remove</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Recent Email Delivery Logs -->
        <div v-if="emailLogs.length" style="margin-top: 18px;">
          <div style="font-size: 0.85rem; font-weight: 700; margin-bottom: 8px; color: var(--nw-text-muted);">
            Recent Email Delivery Logs (Resend)
          </div>
          <div class="nw-table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Sent ({{ localTzAbbr }})</th>
                  <th>Recipient</th>
                  <th>Subject</th>
                  <th class="nw-num">Bets</th>
                  <th>Status</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="l in emailLogs" :key="l.id">
                  <td class="nw-dim" style="white-space: nowrap; font-size: 0.77rem;">{{ formatLocalDateTime(l.sent_at) }}</td>
                  <td>{{ l.recipient }}</td>
                  <td style="font-size: 0.8rem;">{{ l.subject }}</td>
                  <td class="nw-num">{{ l.bet_count }}</td>
                  <td>
                    <span class="nw-badge" :class="l.status === 'sent' ? 'nw-badge-won' : 'nw-badge-lost'">
                      {{ l.status.toUpperCase() }}
                    </span>
                  </td>
                  <td class="nw-dim" style="font-size: 0.76rem; max-width: 220px; overflow: hidden; text-overflow: ellipsis;">
                    {{ l.error || l.provider_id || 'OK' }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <!-- Cron Job Setup & Recent Scrape Runs -->
      <div class="nw-card">
        <div class="nw-card-header">
          <div>
            <div class="nw-card-title">Hourly Cron Job Setup</div>
            <div class="nw-card-subtitle">Schedule an hourly POST request to run the scraper automatically:</div>
          </div>
        </div>
        <pre class="nw-code-block"># Run every hour at minute 5 (Linux / macOS crontab -e)
5 * * * * curl -fsS -X POST {{ scrapeEndpointUrl }} &gt;&gt; /var/log/nfl-weather-scrape.log 2&gt;&amp;1

# If CRON_API_KEY is set in .env
5 * * * * curl -fsS -X POST -H "X-API-Key: YOUR_SECRET" {{ scrapeEndpointUrl }}</pre>
      </div>

      <div class="nw-card">
        <div class="nw-card-header">
          <div>
            <div class="nw-card-title">Recent Hourly Scrape Runs</div>
            <div class="nw-card-subtitle">Last {{ scrapeRuns.length }} executions logged in PostgreSQL (<code>nfl_weather.scrape_runs</code>).</div>
          </div>
          <button class="nw-btn" @click="fetchScrapeRuns">Refresh Logs</button>
        </div>

        <div v-if="!scrapeRuns.length" class="nw-muted" style="padding: 18px; text-align: center;">
          No scrape runs logged yet.
        </div>
        <div v-else class="nw-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Run #</th>
                <th>Started ({{ localTzAbbr }})</th>
                <th>Finished ({{ localTzAbbr }})</th>
                <th>Status</th>
                <th class="nw-num">Games</th>
                <th class="nw-num">MI Odds Rows</th>
                <th class="nw-num">Weather Rows</th>
                <th class="nw-num">New Bets</th>
                <th class="nw-num">Settled</th>
                <th>Message</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in scrapeRuns" :key="r.id">
                <td>#{{ r.id }}</td>
                <td style="white-space: nowrap;">{{ formatLocalDateTime(r.started_at) }}</td>
                <td style="white-space: nowrap;">{{ formatLocalDateTime(r.finished_at) }}</td>
                <td>
                  <span class="nw-badge" :class="r.status === 'success' ? 'nw-badge-won' : r.status === 'error' ? 'nw-badge-lost' : 'nw-badge-over'">
                    {{ r.status.toUpperCase() }}
                  </span>
                </td>
                <td class="nw-num">{{ r.games_updated }}</td>
                <td class="nw-num">{{ r.odds_rows_saved }}</td>
                <td class="nw-num">{{ r.weather_rows_saved }}</td>
                <td class="nw-num" :class="r.new_bets_created > 0 ? 'nw-pos' : 'nw-muted'">{{ r.new_bets_created }}</td>
                <td class="nw-num" :class="r.bets_settled > 0 ? 'nw-pos' : 'nw-muted'">{{ r.bets_settled }}</td>
                <td class="nw-muted" style="max-width: 260px; overflow: hidden; text-overflow: ellipsis;">{{ r.message || 'OK' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
/* global defineProps, defineEmits */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { NFL_WEATHER_API, formatLocalDateTime, getLocalTzAbbr } from './api'

const localTzAbbr = getLocalTzAbbr()

const props = defineProps({
  initialAuthenticated: { type: Boolean, default: false },
  initialPassword: { type: String, default: '' },
})

const emit = defineEmits(['scrape-complete', 'auth-change'])

const SESSION_KEY = 'nfl_weather_admin_pw'

const authenticated = ref(props.initialAuthenticated)
const adminPassword = ref(props.initialPassword)
const passwordInput = ref('')
const authLoading = ref(false)
const authError = ref('')

const scraping = ref(false)
const scrapeMsg = ref(null)
const scrapeRuns = ref([])

const subscribers = ref([])
const emailStatus = ref(null)
const emailLogs = ref([])
const testEmailTarget = ref('')
const sendingTest = ref(false)
const testMsg = ref(null)
const emailSubmitting = ref(false)
const emailError = ref('')
const newSub = reactive({
  email: '',
  name: '',
  notify_4d: true,
  notify_2d: true,
})

const activeEmailCount = computed(() => subscribers.value.filter((s) => s.active && !s.unsubscribed).length)

const scrapeEndpointUrl = computed(() => {
  if (NFL_WEATHER_API.startsWith('http')) {
    return `${NFL_WEATHER_API}/scrape`
  }
  return `${window.location.origin}${NFL_WEATHER_API}/scrape`
})

function authHeaders(extra = {}) {
  return {
    'X-Admin-Password': adminPassword.value,
    ...extra,
  }
}

function handleUnauthorized(res) {
  if (res.status === 401) {
    logout()
    authError.value = 'Session expired or password changed. Please sign in again.'
    return true
  }
  return false
}

async function verifyPassword(pw) {
  const res = await fetch(`${NFL_WEATHER_API}/admin/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password: pw }),
  })
  const data = await res.json().catch(() => ({}))
  return { ok: res.ok && data.authenticated, message: data.message || 'Invalid password.' }
}

async function login() {
  authLoading.value = true
  authError.value = ''
  try {
    const check = await verifyPassword(passwordInput.value)
    if (!check.ok) {
      authError.value = check.message
      return
    }
    adminPassword.value = passwordInput.value
    sessionStorage.setItem(SESSION_KEY, passwordInput.value)
    passwordInput.value = ''
    authenticated.value = true
    emit('auth-change', { authenticated: true, password: adminPassword.value })
    await Promise.all([fetchSubscribers(), fetchScrapeRuns(), fetchEmailStatus()])
  } catch (err) {
    authError.value = `Verification error: ${err.message}`
  } finally {
    authLoading.value = false
  }
}

function logout() {
  authenticated.value = false
  adminPassword.value = ''
  sessionStorage.removeItem(SESSION_KEY)
  subscribers.value = []
  scrapeRuns.value = []
  scrapeMsg.value = null
  emit('auth-change', { authenticated: false, password: '' })
}

async function fetchSubscribers() {
  const res = await fetch(`${NFL_WEATHER_API}/admin/emails`, { headers: authHeaders() })
  if (handleUnauthorized(res)) return
  if (res.ok) {
    const data = await res.json()
    subscribers.value = data.subscribers || []
  }
}

async function fetchScrapeRuns() {
  const res = await fetch(`${NFL_WEATHER_API}/admin/scrape-runs?limit=30`, { headers: authHeaders() })
  if (handleUnauthorized(res)) return
  if (res.ok) {
    const data = await res.json()
    scrapeRuns.value = data.runs || []
  }
}

async function fetchEmailStatus() {
  const res = await fetch(`${NFL_WEATHER_API}/admin/email-status`, { headers: authHeaders() })
  if (handleUnauthorized(res)) return
  if (res.ok) {
    const data = await res.json()
    emailStatus.value = {
      configured: data.configured,
      from_email: data.from_email,
      app_url: data.app_url,
    }
    emailLogs.value = data.logs || []
  }
}

async function sendTest() {
  sendingTest.value = true
  testMsg.value = null
  try {
    const res = await fetch(`${NFL_WEATHER_API}/admin/emails/test`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ email: testEmailTarget.value || null }),
    })
    if (handleUnauthorized(res)) return
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      const errDetail = (data.errors && data.errors.join('; ')) || data.message || `Failed (${res.status})`
      testMsg.value = { ok: false, text: `Test email failed: ${errDetail}` }
    } else {
      testMsg.value = {
        ok: true,
        text: `Test condensed digest sent to ${(data.recipients || []).join(', ')} (${data.sent} sent, ${data.failed} failed).`,
      }
    }
    await fetchEmailStatus()
  } catch (err) {
    testMsg.value = { ok: false, text: `Test email error: ${err.message}` }
  } finally {
    sendingTest.value = false
  }
}

async function addSubscriber() {
  emailSubmitting.value = true
  emailError.value = ''
  try {
    const res = await fetch(`${NFL_WEATHER_API}/admin/emails`, {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        email: newSub.email,
        name: newSub.name,
        notify_4d: newSub.notify_4d,
        notify_2d: newSub.notify_2d,
      }),
    })
    if (handleUnauthorized(res)) return
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      emailError.value = data.message || 'Could not add email.'
      return
    }
    subscribers.value = [data.subscriber, ...subscribers.value]
    newSub.email = ''
    newSub.name = ''
    newSub.notify_4d = true
    newSub.notify_2d = true
  } catch (err) {
    emailError.value = `Request failed: ${err.message}`
  } finally {
    emailSubmitting.value = false
  }
}

async function toggleField(sub, field) {
  const nextVal = !sub[field]
  const res = await fetch(`${NFL_WEATHER_API}/admin/emails/${sub.id}`, {
    method: 'PATCH',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify({ [field]: nextVal }),
  })
  if (handleUnauthorized(res)) return
  if (res.ok) {
    const data = await res.json()
    const idx = subscribers.value.findIndex((x) => x.id === sub.id)
    if (idx >= 0) subscribers.value[idx] = data.subscriber
  }
}

async function deleteSubscriber(sub) {
  const res = await fetch(`${NFL_WEATHER_API}/admin/emails/${sub.id}`, {
    method: 'DELETE',
    headers: authHeaders(),
  })
  if (handleUnauthorized(res)) return
  if (res.ok) {
    subscribers.value = subscribers.value.filter((x) => x.id !== sub.id)
  }
}

async function triggerScrape() {
  scraping.value = true
  scrapeMsg.value = null
  try {
    const res = await fetch(`${NFL_WEATHER_API}/admin/scrape`, {
      method: 'POST',
      headers: authHeaders(),
    })
    if (handleUnauthorized(res)) return
    const data = await res.json().catch(() => ({}))
    if (!res.ok) {
      scrapeMsg.value = { ok: false, text: data.message || `Scrape failed (${res.status})` }
      return
    }
    const emailNote = data.email_alerts?.sent
      ? `, ${data.email_alerts.sent} V2 alert email(s) sent`
      : ''
    const v1Note = data.new_bets_v1_created !== undefined
      ? ` (+${data.new_bets_v1_created} legacy V1)`
      : ''
    scrapeMsg.value = {
      ok: true,
      text: `Scrape #${data.run_id} finished: ${data.games_updated} games updated, ${data.odds_rows_saved} MI odds rows, ${data.weather_rows_saved} weather forecasts, ${data.new_bets_created} new V2 bets${v1Note}, ${data.bets_settled} settled${emailNote}.`,
    }
    await Promise.all([fetchScrapeRuns(), fetchEmailStatus()])
    emit('scrape-complete')
  } catch (err) {
    scrapeMsg.value = { ok: false, text: `Scrape request error: ${err.message}` }
  } finally {
    scraping.value = false
  }
}

watch(
  () => [props.initialAuthenticated, props.initialPassword],
  async ([isAuth, pw]) => {
    if (isAuth && pw && !authenticated.value) {
      adminPassword.value = pw
      authenticated.value = true
      await Promise.all([fetchSubscribers(), fetchScrapeRuns(), fetchEmailStatus()])
    }
  }
)

onMounted(async () => {
  if (authenticated.value && adminPassword.value) {
    await Promise.all([fetchSubscribers(), fetchScrapeRuns(), fetchEmailStatus()])
    return
  }
  const saved = sessionStorage.getItem(SESSION_KEY)
  if (saved) {
    const check = await verifyPassword(saved)
    if (check.ok) {
      adminPassword.value = saved
      authenticated.value = true
      emit('auth-change', { authenticated: true, password: saved })
      await Promise.all([fetchSubscribers(), fetchScrapeRuns(), fetchEmailStatus()])
    } else {
      sessionStorage.removeItem(SESSION_KEY)
      emit('auth-change', { authenticated: false, password: '' })
    }
  }
})
</script>

<style scoped>
.login-card {
  max-width: 460px;
  margin: 28px auto;
}

.login-form {
  display: flex;
  gap: 10px;
}

.login-form .nw-input {
  flex: 1;
}

.email-form {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 14px;
}

.test-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-bottom: 14px;
  padding: 10px 12px;
  border-radius: 8px;
  background: rgba(56, 189, 248, 0.05);
  border: 1px solid rgba(56, 189, 248, 0.16);
}

.chk-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.82rem;
  color: var(--nw-text-muted);
  cursor: pointer;
  user-select: none;
}

.toggle-badge {
  border: none;
  cursor: pointer;
}
</style>
