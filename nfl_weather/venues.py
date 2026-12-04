"""
NFL stadium coordinates, roof/indoor-outdoor rules, team abbreviation normalization,
and Michigan Gaming Control Board (MGCB)-licensed sportsbook catalog.
"""

MI_SPORTSBOOKS = {
    "draftkings": "DraftKings",
    "fanduel": "FanDuel",
    "betmgm": "BetMGM",
    "caesars": "Caesars",
    "bet_rivers_co": "BetRivers",
    "bet365": "bet365",
    "fanatics": "Fanatics",
    "hardrock": "Hard Rock Bet",
}

TEAM_NORM = {
    "LA": "LAR",
    "LAR": "LAR",
    "STL": "LAR",
    "SD": "LAC",
    "OAK": "LV",
    "LAS": "LV",
    "JAC": "JAX",
    "WSH": "WAS",
    "ARZ": "ARI",
    "BLT": "BAL",
    "CLV": "CLE",
    "HST": "HOU",
    "GNB": "GB",
    "KAN": "KC",
    "NOR": "NO",
    "NWE": "NE",
    "SFO": "SF",
    "TAM": "TB",
}

STADIUM_COORDS_BY_ID = {
    "ATL97": {"venue_name": "Mercedes-Benz Stadium", "city": "Atlanta", "state": "GA", "country": "USA", "lat": 33.7554, "lon": -84.4010, "default_roof": "closed"},
    "BAL00": {"venue_name": "M&T Bank Stadium", "city": "Baltimore", "state": "MD", "country": "USA", "lat": 39.2780, "lon": -76.6227, "default_roof": "outdoors"},
    "BOS00": {"venue_name": "Gillette Stadium", "city": "Foxborough", "state": "MA", "country": "USA", "lat": 42.0909, "lon": -71.2643, "default_roof": "outdoors"},
    "BUF00": {"venue_name": "Highmark Stadium", "city": "Orchard Park", "state": "NY", "country": "USA", "lat": 42.7738, "lon": -78.7870, "default_roof": "outdoors"},
    "CAR00": {"venue_name": "Bank of America Stadium", "city": "Charlotte", "state": "NC", "country": "USA", "lat": 35.2258, "lon": -80.8528, "default_roof": "outdoors"},
    "CHI98": {"venue_name": "Soldier Field", "city": "Chicago", "state": "IL", "country": "USA", "lat": 41.8623, "lon": -87.6167, "default_roof": "outdoors"},
    "CIN00": {"venue_name": "Paycor Stadium", "city": "Cincinnati", "state": "OH", "country": "USA", "lat": 39.0955, "lon": -84.5161, "default_roof": "outdoors"},
    "CLE00": {"venue_name": "Huntington Bank Field", "city": "Cleveland", "state": "OH", "country": "USA", "lat": 41.5061, "lon": -81.6995, "default_roof": "outdoors"},
    "DAL00": {"venue_name": "AT&T Stadium", "city": "Arlington", "state": "TX", "country": "USA", "lat": 32.7473, "lon": -97.0945, "default_roof": "closed"},
    "DEN00": {"venue_name": "Empower Field at Mile High", "city": "Denver", "state": "CO", "country": "USA", "lat": 39.7439, "lon": -105.0201, "default_roof": "outdoors"},
    "DET00": {"venue_name": "Ford Field", "city": "Detroit", "state": "MI", "country": "USA", "lat": 42.3400, "lon": -83.0456, "default_roof": "dome"},
    "GNB00": {"venue_name": "Lambeau Field", "city": "Green Bay", "state": "WI", "country": "USA", "lat": 44.5013, "lon": -88.0622, "default_roof": "outdoors"},
    "HOU00": {"venue_name": "NRG Stadium", "city": "Houston", "state": "TX", "country": "USA", "lat": 29.6847, "lon": -95.4107, "default_roof": "closed"},
    "IND00": {"venue_name": "Lucas Oil Stadium", "city": "Indianapolis", "state": "IN", "country": "USA", "lat": 39.7601, "lon": -86.1639, "default_roof": "closed"},
    "JAX00": {"venue_name": "EverBank Stadium", "city": "Jacksonville", "state": "FL", "country": "USA", "lat": 30.3240, "lon": -81.6373, "default_roof": "outdoors"},
    "KAN00": {"venue_name": "GEHA Field at Arrowhead Stadium", "city": "Kansas City", "state": "MO", "country": "USA", "lat": 39.0489, "lon": -94.4839, "default_roof": "outdoors"},
    "LAX01": {"venue_name": "SoFi Stadium", "city": "Inglewood", "state": "CA", "country": "USA", "lat": 33.9535, "lon": -118.3390, "default_roof": "dome"},
    "LAX97": {"venue_name": "LA Memorial Coliseum", "city": "Los Angeles", "state": "CA", "country": "USA", "lat": 34.0141, "lon": -118.2879, "default_roof": "outdoors"},
    "LAX99": {"venue_name": "Dignity Health Sports Park", "city": "Carson", "state": "CA", "country": "USA", "lat": 33.8644, "lon": -118.2611, "default_roof": "outdoors"},
    "MIA00": {"venue_name": "Hard Rock Stadium", "city": "Miami Gardens", "state": "FL", "country": "USA", "lat": 25.9580, "lon": -80.2389, "default_roof": "outdoors"},
    "MIN01": {"venue_name": "U.S. Bank Stadium", "city": "Minneapolis", "state": "MN", "country": "USA", "lat": 44.9736, "lon": -93.2575, "default_roof": "dome"},
    "NAS00": {"venue_name": "Nissan Stadium", "city": "Nashville", "state": "TN", "country": "USA", "lat": 36.1665, "lon": -86.7713, "default_roof": "outdoors"},
    "NOR00": {"venue_name": "Caesars Superdome", "city": "New Orleans", "state": "LA", "country": "USA", "lat": 29.9511, "lon": -90.0812, "default_roof": "dome"},
    "NYC01": {"venue_name": "MetLife Stadium", "city": "East Rutherford", "state": "NJ", "country": "USA", "lat": 40.8135, "lon": -74.0745, "default_roof": "outdoors"},
    "OAK00": {"venue_name": "Oakland Coliseum", "city": "Oakland", "state": "CA", "country": "USA", "lat": 37.7516, "lon": -122.2005, "default_roof": "outdoors"},
    "PHI00": {"venue_name": "Lincoln Financial Field", "city": "Philadelphia", "state": "PA", "country": "USA", "lat": 39.9008, "lon": -75.1675, "default_roof": "outdoors"},
    "PHO00": {"venue_name": "State Farm Stadium", "city": "Glendale", "state": "AZ", "country": "USA", "lat": 33.5276, "lon": -112.2626, "default_roof": "closed"},
    "PIT00": {"venue_name": "Acrisure Stadium", "city": "Pittsburgh", "state": "PA", "country": "USA", "lat": 40.4468, "lon": -80.0158, "default_roof": "outdoors"},
    "SEA00": {"venue_name": "Lumen Field", "city": "Seattle", "state": "WA", "country": "USA", "lat": 47.5952, "lon": -122.3316, "default_roof": "outdoors"},
    "SFO01": {"venue_name": "Levi's Stadium", "city": "Santa Clara", "state": "CA", "country": "USA", "lat": 37.4032, "lon": -121.9698, "default_roof": "outdoors"},
    "TAM00": {"venue_name": "Raymond James Stadium", "city": "Tampa", "state": "FL", "country": "USA", "lat": 27.9759, "lon": -82.5033, "default_roof": "outdoors"},
    "VEG00": {"venue_name": "Allegiant Stadium", "city": "Las Vegas", "state": "NV", "country": "USA", "lat": 36.0909, "lon": -115.1833, "default_roof": "dome"},
    "WAS00": {"venue_name": "Northwest Stadium", "city": "Landover", "state": "MD", "country": "USA", "lat": 38.9076, "lon": -76.8645, "default_roof": "outdoors"},
    # International & Neutral Venues
    "LON00": {"venue_name": "Wembley Stadium", "city": "London", "state": "", "country": "UK", "lat": 51.5560, "lon": -0.2795, "default_roof": "outdoors"},
    "LON02": {"venue_name": "Tottenham Hotspur Stadium", "city": "London", "state": "", "country": "UK", "lat": 51.6042, "lon": -0.0662, "default_roof": "outdoors"},
    "GER00": {"venue_name": "Allianz Arena", "city": "Munich", "state": "", "country": "Germany", "lat": 48.2188, "lon": 11.6247, "default_roof": "outdoors"},
    "MUN01": {"venue_name": "Allianz Arena", "city": "Munich", "state": "", "country": "Germany", "lat": 48.2188, "lon": 11.6247, "default_roof": "outdoors"},
    "FRA00": {"venue_name": "Deutsche Bank Park", "city": "Frankfurt", "state": "", "country": "Germany", "lat": 50.0686, "lon": 8.6455, "default_roof": "closed"},
    "BER00": {"venue_name": "Olympiastadion", "city": "Berlin", "state": "", "country": "Germany", "lat": 52.5147, "lon": 13.2395, "default_roof": "outdoors"},
    "MAD01": {"venue_name": "Santiago Bernabeu Stadium", "city": "Madrid", "state": "", "country": "Spain", "lat": 40.4531, "lon": -3.6883, "default_roof": "closed"},
    "PAR00": {"venue_name": "Stade de France", "city": "Saint-Denis", "state": "", "country": "France", "lat": 48.9245, "lon": 2.3602, "default_roof": "outdoors"},
    "SAO00": {"venue_name": "Neo Quimica Arena", "city": "Sao Paulo", "state": "", "country": "Brazil", "lat": -23.5453, "lon": -46.4742, "default_roof": "outdoors"},
    "RIO00": {"venue_name": "Maracana Stadium", "city": "Rio de Janeiro", "state": "", "country": "Brazil", "lat": -22.9121, "lon": -43.2302, "default_roof": "outdoors"},
    "MEX00": {"venue_name": "Estadio Azteca", "city": "Mexico City", "state": "", "country": "Mexico", "lat": 19.3029, "lon": -99.1505, "default_roof": "outdoors"},
    "MEL00": {"venue_name": "Melbourne Cricket Ground", "city": "Melbourne", "state": "", "country": "Australia", "lat": -37.8200, "lon": 144.9834, "default_roof": "outdoors"},
    "CAN00": {"venue_name": "Tom Benson Hall of Fame Stadium", "city": "Canton", "state": "OH", "country": "USA", "lat": 40.8200, "lon": -81.3976, "default_roof": "outdoors"},
    "DUB00": {"venue_name": "Croke Park", "city": "Dublin", "state": "", "country": "Ireland", "lat": 53.3607, "lon": -6.2514, "default_roof": "outdoors"},
}

HOME_TEAM_DEFAULT_STADIUM = {
    "ARI": "PHO00", "ATL": "ATL97", "BAL": "BAL00", "BUF": "BUF00",
    "CAR": "CAR00", "CHI": "CHI98", "CIN": "CIN00", "CLE": "CLE00",
    "DAL": "DAL00", "DEN": "DEN00", "DET": "DET00", "GB": "GNB00",
    "HOU": "HOU00", "IND": "IND00", "JAX": "JAX00", "KC": "KAN00",
    "LAC": "LAX01", "LAR": "LAX01", "LV": "VEG00", "MIA": "MIA00",
    "MIN": "MIN01", "NE": "BOS00", "NO": "NOR00", "NYG": "NYC01",
    "NYJ": "NYC01", "PHI": "PHI00", "PIT": "PIT00", "SEA": "SEA00",
    "SF": "SFO01", "TB": "TAM00", "TEN": "NAS00", "WAS": "WAS00",
}

VENUE_NAME_TO_STADIUM_ID = {
    "mercedes-benz stadium": "ATL97",
    "m&t bank stadium": "BAL00",
    "gillette stadium": "BOS00",
    "highmark stadium": "BUF00",
    "new era field": "BUF00",
    "bank of america stadium": "CAR00",
    "soldier field": "CHI98",
    "paycor stadium": "CIN00",
    "paul brown stadium": "CIN00",
    "firstenergy stadium": "CLE00",
    "huntington bank field": "CLE00",
    "cleveland browns stadium": "CLE00",
    "at&t stadium": "DAL00",
    "empower field at mile high": "DEN00",
    "ford field": "DET00",
    "lambeau field": "GNB00",
    "nrg stadium": "HOU00",
    "reliant stadium": "HOU00",
    "lucas oil stadium": "IND00",
    "everbank stadium": "JAX00",
    "tiaa bank field": "JAX00",
    "tiaa bank stadium": "JAX00",
    "geha field at arrowhead stadium": "KAN00",
    "arrowhead stadium": "KAN00",
    "sofi stadium": "LAX01",
    "hard rock stadium": "MIA00",
    "u.s. bank stadium": "MIN01",
    "nissan stadium": "NAS00",
    "caesars superdome": "NOR00",
    "mercedes-benz superdome": "NOR00",
    "metlife stadium": "NYC01",
    "lincoln financial field": "PHI00",
    "state farm stadium": "PHO00",
    "acrisure stadium": "PIT00",
    "heinz field": "PIT00",
    "lumen field": "SEA00",
    "centurylink field": "SEA00",
    "levi's stadium": "SFO01",
    "raymond james stadium": "TAM00",
    "allegiant stadium": "VEG00",
    "northwest stadium": "WAS00",
    "commanders field": "WAS00",
    "fedexfield": "WAS00",
    "wembley stadium": "LON00",
    "tottenham hotspur stadium": "LON02",
    "tottenham stadium": "LON02",
    "allianz arena": "GER00",
    "fc bayern munich stadium": "GER00",
    "deutsche bank park": "FRA00",
    "olympiastadion": "BER00",
    "bernabeu": "MAD01",
    "santiago bernabeu": "MAD01",
    "santiago bernabéu": "MAD01",
    "stade de france": "PAR00",
    "arena corinthians": "SAO00",
    "neo quimica arena": "SAO00",
    "neo química arena": "SAO00",
    "maracana": "RIO00",
    "maracanã": "RIO00",
    "maracana stadium": "RIO00",
    "estadio banorte": "MEX00",
    "estadio azteca": "MEX00",
    "melbourne cricket ground": "MEL00",
    "tom benson hall of fame stadium": "CAN00",
    "croke park": "DUB00",
}


def norm_team(abbr):
    if abbr is None:
        return ""
    s = str(abbr).strip().upper()
    return TEAM_NORM.get(s, s)


def resolve_venue(venue_name=None, home_team=None, explicit_roof=None):
    """
    Resolve stadium metadata (stadium_id, venue_name, lat, lon, roof_type, indoor_outdoor).
    Prioritizes venue_name match (to capture international/neutral sites), falling back to home_team.
    """
    sid = None
    if venue_name:
        key = str(venue_name).strip().lower()
        sid = VENUE_NAME_TO_STADIUM_ID.get(key)
        if not sid:
            for k, v in VENUE_NAME_TO_STADIUM_ID.items():
                if k in key or key in k:
                    sid = v
                    break
    if not sid and home_team:
        sid = HOME_TEAM_DEFAULT_STADIUM.get(norm_team(home_team))

    info = STADIUM_COORDS_BY_ID.get(sid) if sid else None
    roof = (explicit_roof or (info["default_roof"] if info else "outdoors")).strip().lower()
    indoor_outdoor = "Indoors" if roof in ("dome", "closed") else "Outdoors"
    return {
        "stadium_id": sid or "",
        "venue_name": (info["venue_name"] if info else (venue_name or "")),
        "venue_lat": info["lat"] if info else None,
        "venue_lon": info["lon"] if info else None,
        "roof_type": roof,
        "indoor_outdoor": indoor_outdoor,
    }


def sportsbook_display_name(slug):
    return MI_SPORTSBOOKS.get(str(slug).lower(), str(slug))


SPORTSBOOK_ALIASES = {
    **{k.lower(): k for k in MI_SPORTSBOOKS},
    **{v.lower(): k for k, v in MI_SPORTSBOOKS.items()},
    "betrivers": "bet_rivers_co",
    "bet rivers": "bet_rivers_co",
    "hard rock": "hardrock",
    "hard rock bet": "hardrock",
}


def norm_sportsbook(name):
    if name is None:
        return None
    return SPORTSBOOK_ALIASES.get(str(name).strip().lower())
