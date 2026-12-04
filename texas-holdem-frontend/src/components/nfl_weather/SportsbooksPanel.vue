<template>
  <div>
    <!-- Michigan-Licensed Sportsbooks (Active Model Books) -->
    <div class="nw-card">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">Michigan-Licensed Sportsbooks (Used by the Live Model)</div>
          <div class="nw-card-subtitle">
            All 8 MGCB-licensed books scraped hourly for best-line shopping, sorted by how often each book offered the best Over/Under line in our dataset.
          </div>
        </div>
        <span class="nw-badge nw-badge-4d">8 Active MI Books</span>
      </div>

      <div class="book-grid">
        <div v-for="bk in sortedSportsbooks" :key="bk.slug" class="book-card">
          <div class="book-top">
            <div>
              <div class="book-name">{{ bk.name }}</div>
              <div class="nw-dim" style="font-size: 0.75rem;">{{ bk.regulator }}</div>
            </div>
            <a
              :href="bk.url"
              target="_blank"
              rel="noopener noreferrer"
              class="nw-btn nw-btn-primary"
              style="padding: 6px 12px; font-size: 0.78rem; text-decoration: none;"
            >
              Visit Site &#8599;
            </a>
          </div>

          <!-- Model Usage Stats from PostgreSQL -->
          <div class="book-stats" v-if="bk.stats">
            <div>
              <div class="bs-lbl">Model Bets</div>
              <div class="bs-val">
                {{ bk.stats.bets }}
                <span class="nw-dim" style="font-size: 0.74rem;">({{ bk.sharePct }}%)</span>
              </div>
            </div>
            <div>
              <div class="bs-lbl">Win %</div>
              <div class="bs-val">{{ bk.stats.bets ? bk.stats.win_pct.toFixed(1) + '%' : '—' }}</div>
            </div>
            <div>
              <div class="bs-lbl">Avg Odds</div>
              <div class="bs-val">{{ bk.stats.avg_odds !== null ? formatOdds(bk.stats.avg_odds) : '—' }}</div>
            </div>
            <div>
              <div class="bs-lbl">Hist P&amp;L</div>
              <div class="bs-val" :class="bk.stats.pnl >= 0 ? 'nw-pos' : 'nw-neg'">
                {{ bk.stats.bets ? formatUsd(bk.stats.pnl, true) : '—' }}
              </div>
            </div>
          </div>

          <!-- Welcome Offer & Promo Code -->
          <div class="offer-box">
            <div class="offer-headline">{{ bk.offer }}</div>
            <div class="offer-details">{{ bk.offerDetails }}</div>
            <div class="promo-row">
              <span class="nw-dim" style="font-size: 0.75rem;">Promo Code:</span>
              <template v-if="bk.promoCodes.length">
                <button
                  v-for="code in bk.promoCodes"
                  :key="code"
                  class="code-chip"
                  @click="copyCode(code)"
                  :title="`Copy ${code}`"
                >
                  <code>{{ code }}</code>
                  <span class="copy-hint">{{ copiedCode === code ? 'Copied!' : 'Copy' }}</span>
                </button>
              </template>
              <span v-else class="nw-badge nw-badge-cv">No code required (auto-applied)</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Prediction Markets (Exploratory Research Platforms) -->
    <div class="nw-card">
      <div class="nw-card-header">
        <div>
          <div class="nw-card-title">Prediction Markets (Analyzed in Exploratory Research)</div>
          <div class="nw-card-subtitle">
            Event-contract exchanges scraped during initial cross-platform NFL discovery (not included in the Michigan sportsbook O/U model, which requires half-point total lines).
          </div>
        </div>
        <span class="nw-badge nw-badge-2d">2 Prediction Markets</span>
      </div>

      <div class="book-grid">
        <div v-for="pm in predictionMarkets" :key="pm.slug" class="book-card">
          <div class="book-top">
            <div>
              <div class="book-name">{{ pm.name }}</div>
              <div class="nw-dim" style="font-size: 0.75rem;">{{ pm.regulator }}</div>
            </div>
            <a
              :href="pm.url"
              target="_blank"
              rel="noopener noreferrer"
              class="nw-btn nw-btn-primary"
              style="padding: 6px 12px; font-size: 0.78rem; text-decoration: none;"
            >
              Visit Site &#8599;
            </a>
          </div>

          <div class="nw-muted" style="font-size: 0.81rem; margin-bottom: 10px;">
            {{ pm.roleNote }}
          </div>

          <div class="offer-box">
            <div class="offer-headline">{{ pm.offer }}</div>
            <div class="offer-details">{{ pm.offerDetails }}</div>
            <div class="promo-row">
              <span class="nw-dim" style="font-size: 0.75rem;">Promo / Referral Codes:</span>
              <button
                v-for="code in pm.promoCodes"
                :key="code"
                class="code-chip"
                @click="copyCode(code)"
                :title="`Copy ${code}`"
              >
                <code>{{ code }}</code>
                <span class="copy-hint">{{ copiedCode === code ? 'Copied!' : 'Copy' }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Disclaimer & Eligibility Notes -->
    <div class="nw-card" style="font-size: 0.8rem; color: var(--nw-text-muted);">
      <strong style="color: var(--nw-text);">Eligibility &amp; Promo Notes:</strong>
      Michigan sportsbooks require you to be <strong>21+</strong> and physically located inside Michigan (verified via geolocation).
      Welcome offers, minimum odds, and partner promo codes rotate frequently around the NFL calendar &mdash; always confirm the active terms on each operator's sign-up page before depositing.
      Bonus bets / trading credits generally expire in 7&ndash;14 days and return net winnings only (stake not returned).
    </div>
  </div>
</template>

<script setup>
/* global defineProps */
import { computed, ref } from 'vue'

const props = defineProps({
  bySportsbook: { type: Object, default: () => ({}) },
  totalBets: { type: Number, default: 0 },
})

const copiedCode = ref('')

function copyCode(code) {
  if (navigator.clipboard) {
    navigator.clipboard.writeText(code).catch(() => {})
  }
  copiedCode.value = code
  setTimeout(() => {
    if (copiedCode.value === code) copiedCode.value = ''
  }, 1600)
}

const MI_BOOKS_META = [
  {
    slug: 'draftkings',
    name: 'DraftKings Sportsbook',
    regulator: 'MGCB Licensed (Michigan)',
    url: 'https://sportsbook.draftkings.com/',
    offer: 'Bet $5+, Get $150 in Bonus Bets',
    offerDetails: 'Typically awards bonus bet tokens after your initial $5+ qualifying wager (check active MI promos for instant vs. win-contingent terms; bonus bets expire in 7–14 days).',
    promoCodes: [],
  },
  {
    slug: 'fanduel',
    name: 'FanDuel Sportsbook',
    regulator: 'MGCB Licensed (Michigan)',
    url: 'https://sportsbook.fanduel.com/',
    offer: 'Bet $5, Get $200 in Bonus Bets',
    offerDetails: 'Low-entry welcome offer on your first $5+ real-money wager (structure alternates between guaranteed and win-your-first-bet depending on the NFL week).',
    promoCodes: [],
  },
  {
    slug: 'betmgm',
    name: 'BetMGM Sportsbook',
    regulator: 'MGCB Licensed (Michigan)',
    url: 'https://sports.mi.betmgm.com/',
    offer: 'Bet $10, Get $150 (If First Bet Wins) or First-Bet Safety Net up to $1,500',
    offerDetails: 'Rotates in Michigan between Bet $10/Get $150 and a First-Bet Offer safety net paid back in bonus bets if your first wager loses.',
    promoCodes: ['ROTOSPORTS', 'PLAYLSR'],
  },
  {
    slug: 'caesars',
    name: 'Caesars Sportsbook',
    regulator: 'MGCB Licensed (Michigan)',
    url: 'https://www.caesars.com/sportsbook-and-casino/mi/',
    offer: 'First-Bet Safety Net / Bonus Bet Package (up to $250–$1,000)',
    offerDetails: 'Seasonal MI welcome offer providing bonus bet resets or first-bet protection, plus Caesars Rewards tier credits on every wager.',
    promoCodes: ['ROTOBR250'],
  },
  {
    slug: 'bet_rivers_co',
    name: 'BetRivers Sportsbook',
    regulator: 'MGCB Licensed (Michigan)',
    url: 'https://mi.betrivers.com/',
    offer: '2nd Chance Bet up to $500',
    offerDetails: 'If your first real-money sports wager loses, BetRivers refunds your stake as a single matching bonus bet up to $500 (1x playthrough).',
    promoCodes: ['SPORTS'],
  },
  {
    slug: 'bet365',
    name: 'bet365 Sportsbook',
    regulator: 'MGCB Licensed (Michigan)',
    url: 'https://www.mi.bet365.com/',
    offer: 'Bet $10, Get $200 in Bonus Bets (Win or Lose)',
    offerDetails: 'Deposit and place a $10+ qualifying wager (typically min odds -500) to unlock $200 in bonus bets regardless of outcome (often paired with an alternate $1,000 First Bet Safety Net option).',
    promoCodes: ['BONUS365US'],
  },
  {
    slug: 'fanatics',
    name: 'Fanatics Sportsbook',
    regulator: 'MGCB Licensed (Michigan)',
    url: 'https://sportsbook.fanatics.com/',
    offer: 'Up to $1,000 in FanCash (10-Day Bet Match)',
    offerDetails: 'Matches qualifying daily cash wagers up to $100/day across your first 10 days (min odds -500), redeemable as bonus bets or Fanatics gear.',
    promoCodes: ['FAN2026', 'ROTOWIRE'],
  },
  {
    slug: 'hardrock',
    name: 'Hard Rock Bet',
    regulator: 'MGCB Licensed (Michigan)',
    url: 'https://www.hardrock.bet/',
    offer: 'No Sweat First Bet / Bonus Bets up to $500',
    offerDetails: 'First-bet protection returning bonus bets if your initial qualifying wager loses (check active MI welcome offer inside the app).',
    promoCodes: [],
  },
]

const predictionMarkets = [
  {
    slug: 'kalshi',
    name: 'Kalshi',
    regulator: 'CFTC-Regulated US Exchange',
    url: 'https://kalshi.com/',
    roleNote: 'Used in initial 2024–2026 cross-platform NFL moneyline/spread discovery (binary YES/NO event contracts).',
    offer: '$25 to $60 in Bonus Trading Credits',
    offerDetails: 'Typically requires a $10+ deposit and completing ~$25+ in qualifying trades within your first 7 days to unlock promotional trading credits (plus Refer-a-Friend credits).',
    promoCodes: ['MAX60', 'MILE', 'ROTOWIRE'],
  },
  {
    slug: 'polymarket',
    name: 'Polymarket US',
    regulator: 'US Prediction Market Platform',
    url: 'https://polymarket.us/',
    roleNote: 'Used alongside Kalshi in initial 2024–2026 NFL pre-game price discovery and cross-platform comparison.',
    offer: 'Deposit $10, Get $25 Trading Bonus',
    offerDetails: 'New US accounts receive promotional trading credits after identity verification and an initial $10+ deposit (check current state eligibility inside the app).',
    promoCodes: ['POLYBONUS', 'GOAL', 'FOX'],
  },
]

const sortedSportsbooks = computed(() => {
  const tot = Math.max(props.totalBets, 1)
  return MI_BOOKS_META.map((m) => {
    const st = props.bySportsbook[m.slug] || null
    const bets = st ? st.bets : 0
    return {
      ...m,
      stats: st,
      sharePct: ((100 * bets) / tot).toFixed(1),
    }
  }).sort((a, b) => (b.stats?.bets || 0) - (a.stats?.bets || 0))
})

function formatOdds(o) {
  const n = Math.round(Number(o))
  return n > 0 ? `+${n}` : `${n}`
}

function formatUsd(v, signed = false) {
  const n = Number(v)
  const sign = signed ? (n >= 0 ? '+' : '-') : (n < 0 ? '-' : '')
  return `${sign}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}
</script>

<style scoped>
.book-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
  gap: 14px;
}

.book-card {
  background: var(--nw-bg-elev);
  border: 1px solid var(--nw-border);
  border-radius: 10px;
  padding: 15px 16px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
}

.book-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
  margin-bottom: 12px;
}

.book-name {
  font-size: 1rem;
  font-weight: 700;
  color: var(--nw-text);
}

.book-stats {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 8px;
  padding: 9px 10px;
  border-radius: 8px;
  background: rgba(11, 17, 32, 0.55);
  border: 1px solid rgba(36, 50, 77, 0.7);
  margin-bottom: 12px;
}

.bs-lbl {
  font-size: 0.68rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--nw-text-dim);
}

.bs-val {
  font-size: 0.85rem;
  font-weight: 700;
  margin-top: 2px;
}

.offer-box {
  background: rgba(56, 189, 248, 0.05);
  border: 1px solid rgba(56, 189, 248, 0.18);
  border-radius: 8px;
  padding: 10px 12px;
}

.offer-headline {
  font-size: 0.86rem;
  font-weight: 700;
  color: var(--nw-accent);
}

.offer-details {
  font-size: 0.77rem;
  color: var(--nw-text-muted);
  margin-top: 4px;
  line-height: 1.4;
}

.promo-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 9px;
}

.code-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: var(--nw-bg-card);
  border: 1px dashed rgba(56, 189, 248, 0.5);
  color: var(--nw-text);
  padding: 3px 8px;
  border-radius: 6px;
  font-size: 0.76rem;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}

.code-chip:hover {
  background: var(--nw-bg-hover);
  border-color: var(--nw-accent);
}

.copy-hint {
  font-size: 0.68rem;
  color: var(--nw-accent);
  font-weight: 600;
}

@media (max-width: 520px) {
  .book-grid { grid-template-columns: 1fr; }
  .book-stats { grid-template-columns: repeat(2, 1fr); }
}
</style>
