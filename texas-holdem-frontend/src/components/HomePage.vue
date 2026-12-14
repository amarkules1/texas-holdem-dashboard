<template>
    <div class="container mt-5">
        <div class="row mb-4">
            <div class="col text-center text-white">
                <h1>Welcome to CasinoSolver</h1>
                <p class="lead">Select a tool to get started</p>
            </div>
        </div>
        <div class="row justify-content-center mb-4">
            <div class="col-lg-10">
                <div class="disclaimer-banner" role="note" aria-label="Disclaimer">
                    <span class="disclaimer-label">Disclaimer:</span>
                    All models and tools on this site are for entertainment purposes only. Gambling is inherently risky—use any information seen here at your own risk.
                </div>
            </div>
        </div>
        <div class="row justify-content-center">
            <div class="col-md-4 mb-4" v-for="tool in tools" :key="tool.path">
                <div class="card h-100 bg-dark text-white border-secondary tool-card" @click="$router.push(tool.path)">
                    <div class="card-body text-center">
                        <h5 class="card-title text-info">{{ tool.title }}</h5>
                        <p class="card-text">{{ tool.description }}</p>
                        <router-link :to="tool.path" class="btn btn-outline-info">Go to Tool</router-link>
                    </div>
                </div>
            </div>
        </div>
    </div>
</template>

<script>
export default {
    name: 'HomePage',
    data() {
        return {
            tools: [
                {
                    title: "Texas Hold'em AI",
                    description: "Deep Reinforcement Learning & GTO advisor recommending optimal game moves, bet sizing, and probability distributions for any scenario.",
                    path: "/texas-holdem-ai"
                },
                {
                    title: "Poker Hand Stats",
                    description: "Analyze your Texas Hold'em hand strength, win rates, and determine the best move for specific scenarios.",
                    path: "/poker-hand-stats"
                },
                {
                    title: "Hand Comparison",
                    description: "Compare poker hands to see their odds of beating eachother, watch the odds change through the flop, turn, and river.",
                    path: "/hand-comparison"
                },
                {
                    title: "Outs Tracker",
                    description: "See each player's outs in a game based on all known cards.",
                    path: "/outs-tracker"
                },
                {
                    title: "Bet Analysis",
                    description: "Analyze betting odds to find the implied probability of each outcome and determine the house edge. Also works for finding arbitrage opportunities.",
                    path: "/bet-analysis"
                },
                {
                    title: "Blackjack Strategy",
                    description: "Blackjack basic strategy charts for a variety of game rule sets.",
                    path: "/blackjack-strategy"
                },
                {
                    title: "Blackjack Quiz",
                    description: "Test your Blackjack basic strategy knowledge with a quiz.",
                    path: "/blackjack-quiz"
                },
                {
                    title: "NFL Weather O/U",
                    description: "Outdoor NFL weather + Michigan sportsbook Over/Under OLS model, live watchlist, historical performance, and Risk of Ruin analytics.",
                    path: "/nfl-weather"
                }
            ]
        }
    }
}
</script>

<style scoped>
.disclaimer-banner {
    background: rgba(251, 191, 36, 0.08);
    border: 1px solid rgba(251, 191, 36, 0.3);
    border-radius: 10px;
    padding: 12px 18px;
    color: #e2e8f0;
    font-size: 0.92rem;
    line-height: 1.5;
    text-align: center;
}

.disclaimer-label {
    color: #fbbf24;
    font-weight: 600;
    margin-right: 6px;
}

.tool-card {
    cursor: pointer;
    transition: transform 0.2s;
}

.tool-card:hover {
    transform: translateY(-5px);
    border-color: #17a2b8 !important;
    /* Bootstrap info color */
}
</style>
