<template>
    <header class="site-header" ref="headerRef">
        <div class="container header-inner">
            <router-link class="brand" to="/home" @click="closeAll">
                <img
                    class="brand-logo"
                    src="../../public/web-app-manifest-192x192.png"
                    alt="CasinoSolver"
                    width="46"
                    height="46"
                />
                <span class="brand-name">CasinoSolver</span>
            </router-link>

            <!-- Desktop Navigation -->
            <nav class="desktop-nav" aria-label="Main navigation">
                <router-link
                    class="nav-item-link"
                    :class="{ 'is-active': isPathActive('/home') }"
                    to="/home"
                    @click="closeAll"
                >
                    Home
                </router-link>

                <div
                    v-for="group in navGroups"
                    :key="group.id"
                    class="nav-dropdown"
                    :class="{ 'is-open': openDropdown === group.id }"
                >
                    <button
                        type="button"
                        class="nav-dropdown-trigger"
                        :class="{ 'is-active': isGroupActive(group) }"
                        :aria-expanded="openDropdown === group.id"
                        :aria-controls="`dropdown-${group.id}`"
                        @click.stop="toggleDropdown(group.id)"
                    >
                        <span>{{ group.label }}</span>
                        <FontAwesomeIcon :icon="faChevronDown" class="chevron-icon" />
                    </button>

                    <Transition name="dropdown-fade">
                        <div
                            v-if="openDropdown === group.id"
                            :id="`dropdown-${group.id}`"
                            class="dropdown-panel"
                            role="menu"
                        >
                            <router-link
                                v-for="item in group.items"
                                :key="item.to"
                                class="dropdown-link"
                                :class="{ 'is-active': isPathActive(item.to) }"
                                :to="item.to"
                                role="menuitem"
                                @click="closeAll"
                            >
                                <span class="dropdown-link-dot" aria-hidden="true"></span>
                                <span>{{ item.label }}</span>
                            </router-link>
                        </div>
                    </Transition>
                </div>

                <router-link
                    class="nav-item-link"
                    :class="{ 'is-active': isPathActive('/resources') }"
                    to="/resources"
                    @click="closeAll"
                >
                    Resources
                </router-link>
            </nav>

            <!-- Mobile Menu Toggle -->
            <button
                type="button"
                class="mobile-toggle"
                :aria-expanded="mobileMenuOpen"
                aria-controls="mobile-nav-menu"
                aria-label="Toggle navigation"
                @click.stop="toggleMobileMenu"
            >
                <FontAwesomeIcon :icon="mobileMenuOpen ? faTimes : faBars" class="toggle-icon" />
            </button>
        </div>

        <!-- Mobile Collapsible Navigation -->
        <Transition name="mobile-slide">
            <nav
                v-if="mobileMenuOpen"
                id="mobile-nav-menu"
                class="mobile-nav"
                aria-label="Mobile navigation"
            >
                <div class="container mobile-nav-inner">
                    <div class="mobile-standalone">
                        <router-link
                            class="mobile-link"
                            :class="{ 'is-active': isPathActive('/home') }"
                            to="/home"
                            @click="closeAll"
                        >
                            Home
                        </router-link>
                    </div>

                    <div class="mobile-groups">
                        <div v-for="group in navGroups" :key="group.id" class="mobile-group">
                            <div class="mobile-group-label">{{ group.label }}</div>
                            <div class="mobile-group-links">
                                <router-link
                                    v-for="item in group.items"
                                    :key="item.to"
                                    class="mobile-link"
                                    :class="{ 'is-active': isPathActive(item.to) }"
                                    :to="item.to"
                                    @click="closeAll"
                                >
                                    {{ item.label }}
                                </router-link>
                            </div>
                        </div>
                    </div>

                    <div class="mobile-standalone mobile-footer-links">
                        <router-link
                            class="mobile-link"
                            :class="{ 'is-active': isPathActive('/resources') }"
                            to="/resources"
                            @click="closeAll"
                        >
                            Resources
                        </router-link>
                    </div>
                </div>
            </nav>
        </Transition>
    </header>
</template>

<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { useRoute } from 'vue-router'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faTimes, faBars, faChevronDown } from '@fortawesome/free-solid-svg-icons'

const route = useRoute()
const headerRef = ref(null)
const openDropdown = ref(null)
const mobileMenuOpen = ref(false)

const navGroups = [
    {
        id: 'poker',
        label: 'Poker',
        items: [
            { label: "Texas Hold'em AI", to: '/texas-holdem-ai' },
            { label: 'Poker Hand Stats', to: '/poker-hand-stats' },
            { label: 'Hand Comparison', to: '/hand-comparison' },
            { label: 'Outs Tracker', to: '/outs-tracker' }
        ]
    },
    {
        id: 'blackjack',
        label: 'Blackjack',
        items: [
            { label: 'Blackjack Strategy', to: '/blackjack-strategy' },
            { label: 'Blackjack Quiz', to: '/blackjack-quiz' }
        ]
    },
    {
        id: 'sports-betting',
        label: 'Sports Betting',
        items: [
            { label: 'Bet Analysis', to: '/bet-analysis' },
            { label: 'NFL Weather', to: '/nfl-weather' }
        ]
    }
]

function isPathActive(path) {
    if (path === '/home') {
        return route.path === '/home' || route.path === '/'
    }
    return route.path === path || route.path.startsWith(`${path}/`)
}

function isGroupActive(group) {
    return group.items.some((item) => isPathActive(item.to))
}

function toggleDropdown(groupId) {
    openDropdown.value = openDropdown.value === groupId ? null : groupId
}

function toggleMobileMenu() {
    mobileMenuOpen.value = !mobileMenuOpen.value
    if (mobileMenuOpen.value) {
        openDropdown.value = null
    }
}

function closeAll() {
    openDropdown.value = null
    mobileMenuOpen.value = false
}

function handleDocumentClick(event) {
    if (headerRef.value && !headerRef.value.contains(event.target)) {
        closeAll()
    }
}

function handleKeydown(event) {
    if (event.key === 'Escape') {
        closeAll()
    }
}

watch(
    () => route.fullPath,
    () => {
        closeAll()
    }
)

onMounted(() => {
    document.addEventListener('click', handleDocumentClick)
    document.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
    document.removeEventListener('click', handleDocumentClick)
    document.removeEventListener('keydown', handleKeydown)
})
</script>

<style scoped>
.site-header {
    position: sticky;
    top: 0;
    z-index: 950;
    width: 100%;
    background: rgba(8, 10, 14, 0.94);
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
    border-bottom: 1px solid rgba(255, 255, 255, 0.09);
    box-shadow: 0 4px 20px rgba(0, 0, 0, 0.45);
    margin-bottom: 20px;
}

.header-inner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    min-height: 68px;
    gap: 16px;
}

/* Brand */
.brand {
    display: inline-flex;
    align-items: center;
    gap: 12px;
    color: #f8fafc;
    text-decoration: none;
    padding: 6px 0;
    flex-shrink: 0;
    transition: opacity 0.18s ease;
}

.brand:hover {
    color: #ffffff;
    opacity: 0.92;
}

.brand:focus-visible {
    outline: 2px solid #38bdf8;
    outline-offset: 4px;
    border-radius: 6px;
}

.brand-logo {
    width: 44px;
    height: 44px;
    object-fit: contain;
    mix-blend-mode: screen;
    transition: transform 0.2s ease;
}

.brand:hover .brand-logo {
    transform: scale(1.05);
}

.brand-name {
    font-size: 1.4rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    line-height: 1;
}

/* Desktop Navigation */
.desktop-nav {
    display: none;
    align-items: center;
    gap: 6px;
}

.nav-item-link,
.nav-dropdown-trigger {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 8px 14px;
    border-radius: 8px;
    border: 1px solid transparent;
    background: transparent;
    color: #cbd5e1;
    font-size: 0.95rem;
    font-weight: 500;
    text-decoration: none;
    cursor: pointer;
    white-space: nowrap;
    transition: color 0.16s ease, background-color 0.16s ease, border-color 0.16s ease;
}

.nav-item-link:hover,
.nav-dropdown-trigger:hover {
    color: #ffffff;
    background-color: rgba(255, 255, 255, 0.07);
}

.nav-item-link:focus-visible,
.nav-dropdown-trigger:focus-visible {
    outline: 2px solid #38bdf8;
    outline-offset: 2px;
}

.nav-item-link.is-active,
.nav-dropdown-trigger.is-active {
    color: #38bdf8;
    background-color: rgba(56, 189, 248, 0.12);
    border-color: rgba(56, 189, 248, 0.22);
}

.nav-dropdown.is-open .nav-dropdown-trigger {
    color: #ffffff;
    background-color: rgba(255, 255, 255, 0.09);
}

.nav-dropdown.is-open .nav-dropdown-trigger.is-active {
    color: #38bdf8;
    background-color: rgba(56, 189, 248, 0.16);
}

.chevron-icon {
    font-size: 0.72rem;
    opacity: 0.75;
    transition: transform 0.2s ease, opacity 0.2s ease;
}

.nav-dropdown.is-open .chevron-icon {
    transform: rotate(180deg);
    opacity: 1;
}

/* Desktop Dropdown Panel */
.nav-dropdown {
    position: relative;
}

.dropdown-panel {
    position: absolute;
    top: calc(100% + 10px);
    left: 0;
    min-width: 210px;
    padding: 6px;
    background: #101521;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 10px;
    box-shadow: 0 14px 36px rgba(0, 0, 0, 0.6);
    display: flex;
    flex-direction: column;
    gap: 2px;
    text-align: left;
    z-index: 960;
}

.dropdown-link {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 9px 12px;
    border-radius: 7px;
    color: #cbd5e1;
    font-size: 0.92rem;
    font-weight: 500;
    text-decoration: none;
    transition: color 0.14s ease, background-color 0.14s ease;
}

.dropdown-link:hover {
    color: #ffffff;
    background-color: rgba(255, 255, 255, 0.08);
}

.dropdown-link:focus-visible {
    outline: 2px solid #38bdf8;
    outline-offset: -2px;
}

.dropdown-link-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background-color: transparent;
    flex-shrink: 0;
    transition: background-color 0.14s ease;
}

.dropdown-link.is-active {
    color: #38bdf8;
    background-color: rgba(56, 189, 248, 0.14);
}

.dropdown-link.is-active .dropdown-link-dot {
    background-color: #38bdf8;
}

/* Mobile Toggle Button */
.mobile-toggle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 42px;
    height: 42px;
    border-radius: 9px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(255, 255, 255, 0.04);
    color: #f1f5f9;
    cursor: pointer;
    transition: background-color 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

.mobile-toggle:hover {
    background: rgba(255, 255, 255, 0.1);
    border-color: rgba(255, 255, 255, 0.24);
    color: #ffffff;
}

.mobile-toggle:focus-visible {
    outline: 2px solid #38bdf8;
    outline-offset: 2px;
}

.toggle-icon {
    font-size: 1.25rem;
}

/* Mobile Collapsible Menu */
.mobile-nav {
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    background: #0c1018;
    text-align: left;
    max-height: calc(100vh - 69px);
    overflow-y: auto;
}

.mobile-nav-inner {
    padding-top: 12px;
    padding-bottom: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
}

.mobile-groups {
    display: grid;
    grid-template-columns: 1fr;
    gap: 14px;
    padding: 10px 0;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}

.mobile-group {
    display: flex;
    flex-direction: column;
    gap: 4px;
}

.mobile-group-label {
    padding: 2px 12px 4px;
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: #64748b;
}

.mobile-group-links {
    display: flex;
    flex-direction: column;
    gap: 2px;
}

.mobile-link {
    display: block;
    padding: 9px 12px;
    border-radius: 7px;
    color: #cbd5e1;
    font-size: 0.95rem;
    font-weight: 500;
    text-decoration: none;
    transition: color 0.14s ease, background-color 0.14s ease;
}

.mobile-link:hover {
    color: #ffffff;
    background-color: rgba(255, 255, 255, 0.07);
}

.mobile-link.is-active {
    color: #38bdf8;
    background-color: rgba(56, 189, 248, 0.14);
}

/* Transitions */
.dropdown-fade-enter-active,
.dropdown-fade-leave-active {
    transition: opacity 0.14s ease, transform 0.14s ease;
}

.dropdown-fade-enter-from,
.dropdown-fade-leave-to {
    opacity: 0;
    transform: translateY(-6px);
}

.mobile-slide-enter-active,
.mobile-slide-leave-active {
    transition: opacity 0.18s ease, transform 0.18s ease;
}

.mobile-slide-enter-from,
.mobile-slide-leave-to {
    opacity: 0;
    transform: translateY(-8px);
}

/* Responsive Breakpoints */
@media (min-width: 640px) and (max-width: 991.98px) {
    .mobile-groups {
        grid-template-columns: repeat(3, minmax(0, 1fr));
        gap: 16px;
    }
}

@media (min-width: 992px) {
    .desktop-nav {
        display: flex;
    }

    .mobile-toggle,
    .mobile-nav {
        display: none;
    }
}

@media (max-width: 400px) {
    .brand-logo {
        width: 38px;
        height: 38px;
    }

    .brand-name {
        font-size: 1.2rem;
    }
}
</style>
