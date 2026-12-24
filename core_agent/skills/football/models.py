"""Data models for Strike Tips football value analysis and alerts."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Optional, Tuple


class FootballLeague(str, Enum):
    """Supported football competitions (SA PSL + major UK/EU leagues)."""

    EPL = "EPL"
    PSL = "PSL"
    CHAMPIONSHIP = "CHAMPIONSHIP"
    LA_LIGA = "LA_LIGA"
    BUNDESLIGA = "BUNDESLIGA"
    SERIE_A = "SERIE_A"
    LIGUE_1 = "LIGUE_1"
    UCL = "UCL"


class FootballMarket(str, Enum):
    """Core pre-match and in-play football betting markets."""

    HOME_WIN = "HOME_WIN"
    DRAW = "DRAW"
    AWAY_WIN = "AWAY_WIN"
    DC_1X = "DC_1X"
    DC_12 = "DC_12"
    DC_X2 = "DC_X2"
    DNB_HOME = "DNB_HOME"
    DNB_AWAY = "DNB_AWAY"
    OVER_15 = "OVER_15"
    UNDER_15 = "UNDER_15"
    OVER_25 = "OVER_25"
    UNDER_25 = "UNDER_25"
    OVER_35 = "OVER_35"
    UNDER_35 = "UNDER_35"
    BTTS_YES = "BTTS_YES"
    BTTS_NO = "BTTS_NO"
    HOME_CS = "HOME_CS"
    AWAY_CS = "AWAY_CS"
    HOME_WTN = "HOME_WTN"
    AWAY_WTN = "AWAY_WTN"
    HOME_BTTS_Y = "HOME_BTTS_Y"
    HOME_BTTS_N = "HOME_BTTS_N"
    DRAW_BTTS_Y = "DRAW_BTTS_Y"
    DRAW_BTTS_N = "DRAW_BTTS_N"
    AWAY_BTTS_Y = "AWAY_BTTS_Y"
    AWAY_BTTS_N = "AWAY_BTTS_N"
    HOME_O25 = "HOME_O25"
    HOME_U25 = "HOME_U25"
    DRAW_O25 = "DRAW_O25"
    DRAW_U25 = "DRAW_U25"
    AWAY_O25 = "AWAY_O25"
    AWAY_U25 = "AWAY_U25"


class EdgeConfidence(str, Enum):
    """Value classification mirroring Strike Tips racing tiers."""

    STRONG_VALUE = "STRONG_VALUE"
    VALUE = "VALUE"
    MARGINAL = "MARGINAL"
    NO_EDGE = "NO_EDGE"


@dataclass(frozen=True)
class TeamStrength:
    """Normalized attack/defense strength relative to league average (1.0 = avg)."""

    attack: float
    defense: float

    def __post_init__(self) -> None:
        if self.attack <= 0 or self.defense <= 0:
            raise ValueError("attack and defense strengths must be > 0")


@dataclass(frozen=True)
class Fixture:
    """Upcoming or live football fixture with optional in-play telemetry."""

    fixture_id: str
    league: FootballLeague
    home_team: str
    away_team: str
    kickoff_iso: str
    home_strength: TeamStrength
    away_strength: TeamStrength
    league_avg_goals: float = 2.65
    home_advantage: float = 1.18
    dixon_coles_rho: float = -0.05
    is_live: bool = False
    minute: int = 0
    home_score: int = 0
    away_score: int = 0
    shots_on_target_home: int = 0
    shots_on_target_away: int = 0


@dataclass(frozen=True)
class MarketOdds:
    """Decimal bookmaker prices keyed by market."""

    prices: Dict[FootballMarket, float] = field(default_factory=dict)
    bookmaker: str = "consensus"

    def price_for(self, market: FootballMarket) -> Optional[float]:
        """Return valid decimal odds (> 1.0) for a market, else None."""
        raw = self.prices.get(market)
        if raw is None or raw <= 1.0:
            return None
        return float(raw)


@dataclass(frozen=True)
class MarketEvaluation:
    """Value edge and Half-Kelly stake recommendation for one market."""

    fixture_id: str
    market: FootballMarket
    bookmaker: str
    book_odds: float
    fair_odds: float
    fair_prob: float
    implied_prob: float
    edge: float
    expected_value: float
    kelly_fraction: float
    confidence: EdgeConfidence


@dataclass(frozen=True)
class AlertRule:
    """Touchline-style rule for pre-match value or live match alerts."""

    rule_id: str
    name: str
    min_edge_pct: float = 5.0
    min_minute: int = 0
    max_minute: int = 95
    require_tied: bool = False
    min_total_shots_on_target: int = 0
    markets: Tuple[FootballMarket, ...] = ()
    leagues: Tuple[FootballLeague, ...] = ()


@dataclass(frozen=True)
class TriggeredAlert:
    """Alert payload emitted when a fixture satisfies an AlertRule."""

    rule_id: str
    rule_name: str
    fixture_id: str
    match_label: str
    league: FootballLeague
    reason: str
    market: Optional[FootballMarket] = None
    edge_pct: Optional[float] = None
