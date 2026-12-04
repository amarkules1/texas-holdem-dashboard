import { createApp } from 'vue'
import App from './App.vue'


// Import Bootstrap and BootstrapVue CSS files (order is important)
import 'bootstrap/dist/css/bootstrap.min.css'
import 'bootstrap-vue/dist/bootstrap-vue.css'
import "bootstrap"
import { createRouter, createWebHashHistory } from 'vue-router'
import HomePage from './components/HomePage.vue'
import CardStatsContainer from './components/CardStatsContainer'
import ResourcesComponent from './components/ResourcesComponent.vue'
import HandComparison from './components/HandComparison.vue'
import PlayerStats from './components/PlayerStats.vue'
import OutsTracker from './components/OutsTracker.vue'
import BlackjackStrategy from './components/BlackjackStrategy.vue'
import BlackjackQuiz from './components/BlackjackQuiz.vue'
import BetSummary from './components/BetSummary.vue'
import NflWeatherPage from './components/nfl_weather/NflWeatherPage.vue'
import TexasHoldemAI from './components/TexasHoldemAI.vue'

const router = createRouter({
    history: createWebHashHistory(),
    routes: [
        { path: '/home', component: HomePage },
        { path: '/texas-holdem-ai', component: TexasHoldemAI },
        { path: '/poker-hand-stats', component: CardStatsContainer },
        { path: '/resources', component: ResourcesComponent },
        { path: '/hand-comparison', component: HandComparison },
        { path: '/player-stats', component: PlayerStats },
        { path: '/outs-tracker', component: OutsTracker },
        { path: '/blackjack-strategy', component: BlackjackStrategy },
        { path: '/blackjack-quiz', component: BlackjackQuiz },
        { path: '/bet-analysis', component: BetSummary },
        { path: '/nfl-weather', component: NflWeatherPage },
        { path: '/nfl-weather/admin', component: NflWeatherPage, props: { initialTab: 'admin' } },
        { path: '/', redirect: '/home' }
    ]
})

createApp(App).use(router).mount('#app')
