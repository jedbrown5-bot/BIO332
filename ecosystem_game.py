"""
ECOSYSTEM MANAGEMENT: STATE-AND-TRANSITION ADVENTURE
====================================================

An educational simulation of grassland-shrubland dynamics for teaching:
  * State-and-transition models and threshold dynamics
  * Grass-fire feedback loops
  * Biomass accumulation and dominance effects on diversity
  * Grazing responses that depend on evolutionary history
  * Invasion ecology under disturbance
  * Adaptive management with budget constraints

The model distinguishes grass COVER (structural) from grass BIOMASS
(standing crop + litter) and grass DIVERSITY (community richness). This
allows the system to express several real phenomena:

  * Productive but species-poor grasslands (high cover, high biomass,
    low diversity) - unburnt thatch or a dominant tussock grass crowds
    out smaller species.
  * Light-moderate grazing opens up biomass-rich grass and lifts diversity
    where the grasses have a long history with large grazing animals.
  * Fire-mediated diversity recovery via thatch removal.
  * Overgrazing - heavy grazing opens bare ground, which shrubs fill.

The player begins in a degraded, shrub-encroached state and has 30 years
to restore (or maintain) a functional grassland.
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass
from enum import Enum
from typing import Callable, NamedTuple, Optional


# =====================================================================
# Domain types
# =====================================================================

class State(Enum):
    GRASSLAND = "GRASSLAND"
    TRANSITION = "TRANSITION"
    SHRUBLAND = "SHRUBLAND"


class Option(NamedTuple):
    """One menu entry. `choice` is a fixed id, not the position in the list."""
    choice: int
    label: str
    cost: int
    note: str


@dataclass
class Invasive:
    """A single invasive species population."""
    name: str
    effect: str          # unpalatable_competitor | gap_filler
                         # | canopy_shade | rapid_growth | shade_creator
    strength: float      # 0.0 - 0.5


INVASIVE_POOL: list[tuple[str, str, tuple[float, float]]] = [
    ("African lovegrass", "unpalatable_competitor", (0.10, 0.30)),
    ("Fireweed",          "gap_filler",       (0.10, 0.30)),
    ("African Olive",     "canopy_shade",     (0.10, 0.30)),
    ("Buffel grass",      "rapid_growth",     (0.20, 0.40)),
    ("Blackberry",        "shade_creator",    (0.10, 0.25)),
]

# Weeds that goats and sheep will eat.
GRAZABLE_INVASIVE_EFFECTS: set[str] = {
    "rapid_growth",
    "gap_filler",
    "shade_creator",
}

# Weeds a well-timed burn can set back. African lovegrass and Buffel grass
# are left out: they resprout from the base and can carry more fire.
FIRE_SUSCEPTIBLE_EFFECTS: set[str] = {
    "gap_filler",
    "canopy_shade",
    "shade_creator",
}


# The last number is the share of events; the shares sum to 1.0.
EVENT_TABLE: list[tuple[str, str, dict, float]] = [
    ("Drought",
     "A severe drought has affected the region.",
     {"grass": -15, "shrubs": -5, "productivity": -10, "hydrology": -8}, 0.28),
    ("Wet Year",
     "Unusually high rainfall has created favourable growing conditions.",
     {"grass": 15, "shrubs": 10, "productivity": 10, "hydrology": 12}, 0.20),
    ("Lightning Fire",
     "Lightning has started a wildfire.",
     {"grass": -20, "shrubs": -25, "productivity": 5, "soil": -4,
      "fire_reset": True}, 0.14),
    ("Disease Outbreak",
     "A plant pathogen is affecting vegetation in the ecosystem.",
     {"grass": -10, "shrubs": -10, "productivity": -10, "soil": -5}, 0.12),
    ("Insect Outbreak",
     "An outbreak of plant-eating insects is affecting the ecosystem.",
     {"grass": -5, "shrubs": -15, "productivity": -10}, 0.13),
    ("Native Pollinator Boom",
     "Native pollinators are thriving, benefiting the ecosystem.",
     {"grass": 5, "shrubs": 5, "productivity": 10, "soil": 5}, 0.13),
]


# Plain-language reasons for a year's change, by (measure, process).
CAUSES: dict[tuple[str, str], str] = {
    ("grass_cover", "grazing"):    "stock ate more than the grass could replace",
    ("grass_cover", "shrubs"):     "shrubs took the light, water and space",
    ("grass_cover", "function"):   "poor soil and water function held grass back",
    ("grass_cover", "thatch"):     "old unburnt tussocks died under their own thatch",
    ("grass_cover", "regrowth"):   "grass spread into open ground",
    ("grass_cover", "resprout"):   "burnt grass resprouted from its base",
    ("grass_cover", "weeds"):      "weeds changed the ground cover",
    ("shrub_density", "growth"):   "shrubs grew and spread into open ground",
    ("shrub_density", "resprout"): "cut shrubs resprouted from their roots",
    ("shrub_density", "crowding"): "dense grass and shrubs competed for space",
    ("shrub_density", "weeds"):    "woody weeds thickened",
    ("grass_diversity", "grazing"):  "of the grazing level",
    ("grass_diversity", "thatch"):   "thatch shaded out smaller plants",
    ("grass_diversity", "recovery"): "native species recolonised open grass",
    ("grass_diversity", "unburnt"):  "small plants found too few gaps without fire",
    ("grass_diversity", "weeds"):    "weeds crowded out native species",
    ("grass_diversity", "cover"):    "there was too little grass cover to hold native species",
}

MEASURE_NAMES: dict[str, str] = {
    "grass_cover":        "grass cover",
    "grass_biomass":      "grass biomass",
    "grass_diversity":    "grass diversity",
    "shrub_density":      "shrubs",
    "fn_productivity":    "productivity",
    "fn_soil":            "soil",
    "fn_hydrology":       "hydrology",
    "ecosystem_function": "ecosystem function",
}


def interpolate(points: tuple[tuple[float, float], ...], x: float) -> float:
    """Straight-line interpolation through (x, y) points sorted by x."""
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


class EcosystemAdventure:

    GRASS_THRESHOLD = 40
    SHRUB_THRESHOLD = 60
    MAX_INVASIVES = 4
    GAME_LENGTH = 30

    # ------------------------------------------------------------------
    # Tunable constants
    # The directions follow the ecological literature. The magnitudes are
    # teaching assumptions chosen so that a 30-year game is playable; they
    # are not published effect sizes. Shrub spread in particular is several
    # times faster than field rates.
    # ------------------------------------------------------------------
    STARTING_BUDGET = 50
    ANNUAL_BUDGET = 20
    BURN_COST = 30
    CULTURAL_BURN_COST = 15
    CULTURAL_INVEST_COST = 20
    CULTURAL_YEARS_NEEDED = 3

    # Grass regrowth: share of open ground filled per year, and the cover at
    # which regrowth reaches half speed (few surviving tussocks = little spread).
    REGROWTH_RATE = {"long": 0.16, "short": 0.14}
    REGROWTH_HALF_COVER = {"long": 20, "short": 35}
    REGROWTH_GRAZING_LIMIT = {"long": 90, "short": 70}  # grazing % that stops regrowth
    REGROWTH_FULL_SOIL = 40          # soil function needed for full regrowth
    RESPROUT_RATE = 0.6              # share of burnt cover returning per year

    # Grazing: cover lost = factor x (pressure above 20%) squared.
    GRAZING_COVER_LOSS = {"long": 0.0035, "short": 0.0045}
    GRAZING_DIVERSITY = {
        "long":  ((0, 0.0), (20, 1.2), (45, 1.2), (60, -1.0), (80, -3.0)),
        "short": ((0, 0.0), (25, 0.0), (40, -0.7), (60, -1.8), (80, -3.5)),
    }
    DIVERSITY_RECOVERY = {"long": (0.4, 1.1), "short": (0.1, 0.6)}
    # Small plants need gaps to establish. Without recent fire the yearly gains
    # stop at a lower level, and diversity above that level (from seeding, for
    # example) fades by UNBURNT_FADE a year; long-history grazing halves this.
    DIVERSITY_POTENTIAL = {"burnt": 95, "unburnt": 45}
    UNBURNT_FADE = 0.15
    GAP_YEARS = 6                    # years a burn keeps gaps open
    GRAZING_SOIL_GAIN = 0.25         # long history, 15-45% grazing: faster nutrient cycling

    SHRUB_GROWTH_SCALE = 0.7
    SHORT_HISTORY_SHRUB_BOOST = 1.4
    OVERFLOW_FROM_GRASS = 0.9        # share of crowding above 100% taken from grass

    THATCH_BIOMASS = 60              # biomass above which thatch smothers plants
    THATCH_DIVERSITY_LOSS = {"long": 0.8, "short": 1.2}
    THATCH_COVER_LOSS = {"long": 1.4, "short": 1.6}
    THATCH_COLLAPSE_YEARS = 6        # years unburnt before old tussocks die back

    # Fire. Kill ranges are cut by _fire_shrub_density_factor().
    BEST_FIRE_INTERVAL = (3, 5)      # years between fires
    TIMELY_BURN_BONUS = 1.25         # shrub kill inside the best interval
    BURN_SHRUB_KILL = {"good": (20, 40), "partial": (10, 25), "patchy": (2, 6)}
    TRANSITION_BURN_BONUS = 1.3      # prescribed burns on saplings with enough fuel
    BURN_SOIL_CHANGE = (-3.0, 0.0)
    BURN_DIVERSITY_GAIN = (2, 6)
    CULTURAL_SHRUB_KILL = (12, 28)
    CULTURAL_DIVERSITY_GAIN = {"fair": (9, 14), "poor": (4, 7)}
    CULTURAL_SOIL_CHANGE = (0.0, 1.5)
    CULTURAL_HYDROLOGY_CHANGE = (0.0, 1.0)
    CULTURAL_MIN_FUEL = 15
    CULTURAL_MIN_YEARS = 3
    FIRE_WEED_WEAKENING = 0.6
    POOR_GROUND_WEED_CHANCE = 0.18
    POOR_GROUND = 30                 # cover or diversity below this is poor condition

    # ------------------------------------------------------------------
    # Menus (every interface renders from these)
    # ------------------------------------------------------------------
    GRAZING_OPTIONS: list[Option] = [
        Option(1, "Remove all livestock (0%)", 0,
               "Fastest grass recovery; thatch then builds up unless you burn."),
        Option(2, "Light grazing (20%)", 0,
               "Trims thatch with little loss of cover; slightly slower recovery."),
        Option(3, "Moderate grazing (40%)", 0,
               "Costs grass cover. Lifts diversity on long-history land, lowers it on short."),
        Option(6, "Rotational grazing with long rest (30%)", 15,
               "Adds a little ground cover this year; stocking rate still matters most."),
    ]
    GRAZING_LEVEL = {1: 0, 2: 20, 3: 40, 6: 30}
    SHRUB_OPTIONS: list[Option] = [
        Option(1, "Hand removal", 10,
               "Up to 15 points of small shrubs, no damage; little use in dense stands."),
        Option(2, "Mechanical clearing", 25,
               "30 points, but a fifth resprouts; costs soil and grass, worse after four passes."),
        Option(3, "Herbicide on cut stumps", 35,
               "40 points with no resprouting; soil -10, some native plants killed."),
    ]
    RESEED_OPTIONS: list[Option] = [
        Option(2, "Standard seeding", 30,
               "Good cover on open ground, little under shrubs; heavy grazing wastes seed."),
        Option(4, "Diverse native seed mix", 40,
               "Less certain cover, but adds the most diversity; also needs open ground."),
    ]
    INVASIVE_OPTIONS: list[Option] = [
        Option(1, "Targeted removal", 25,
               "75% chance of removing one weed you choose."),
        Option(4, "Goat and sheep grazing", 20,
               "Weakens all Fireweed, Buffel grass and Blackberry; not lovegrass or olive."),
    ]

    # Seeding on fully open ground: cover gain range, diversity per point of cover.
    SEED_GAIN = {2: (35, 35), 4: (15, 45)}
    SEED_DIVERSITY = {2: 0.4, 4: 0.8}
    SEED_SPACE_FACTOR = 1.25         # full gain once 80% of the ground is open
    SEED_OPEN_GROUND = 40            # % open ground below which most seed fails

    HAND_REMOVAL = 15
    MECHANICAL_REMOVAL = 30
    MECHANICAL_RESPROUT = 0.2        # share of cut shrubs back the next year
    MECHANICAL_SOIL_LOSS = (2, 4)
    MECHANICAL_SAFE_PASSES = 4       # passes before compaction builds up
    MECHANICAL_REPEAT_LOSS = 1.0     # extra soil lost for each pass beyond that
    MECHANICAL_COVER_LOSS = 0.10     # share of standing grass cover driven over
    HERBICIDE_REMOVAL = 40
    HERBICIDE_SOIL_LOSS = 10
    HERBICIDE_PLANT_LOSS = (3, 6)
    TARGETED_SUCCESS = 0.75

    # Yearly chance of a new weed. A dense, diverse sward resists weeds, as
    # shown for kangaroo grass and annual weeds (Prober & Lunt 2009).
    WEED_ARRIVAL = {"long": 0.10, "short": 0.25}
    DENSE_SWARD_WEED_FACTOR = 0.4

    def __init__(self) -> None:
        self.grass_cover: float = random.uniform(10, 25)
        self.shrub_density: float = random.uniform(60, 85)
        self.grazing_pressure: float = random.uniform(60, 80)

        self.grass_biomass: float = self.grass_cover * random.uniform(0.6, 1.2)
        self.grass_diversity: float = min(
            60.0, self.grass_cover + random.uniform(20, 35)
        )

        # Sub-functions of ecosystem function (each 0–100)
        # Start degraded: shrubland suppresses productivity and hydrology;
        # soil retains moderate function because shrub roots still cycle nutrients.
        self.fn_productivity: float = random.uniform(20, 35)
        self.fn_soil: float       = random.uniform(35, 55)
        self.fn_hydrology: float  = random.uniform(20, 40)
        self.ecosystem_function: float = self._compute_fn()

        self.current_state: State = State.SHRUBLAND
        self.year: int = 1
        self.years_since_fire: int = 2
        # Cover top-killed by fire that can still resprout from the base.
        self.resprouting_cover: float = 0.0
        # Shrubs cut by machine whose rootstocks will resprout next year.
        self.resprouting_shrubs: float = 0.0
        self.budget: int = self.STARTING_BUDGET
        self.invasive_species: list[Invasive] = []
        self.history: list[str] = []
        self.game_over: bool = False

        self.hard_mode: bool = False
        # Evolutionary grazing history — controls resilience and reversibility.
        # "long"  = grasses evolved with large hoofed grazers (Eurasian
        #           steppe, North American Great Plains); moderate overgrazing
        #           reverses with early rest and fire, lower invasion risk.
        #           African savanna also fits, but most of the weeds modelled
        #           here are native to Africa.
        # "short" = no hard-hoofed livestock until recently, though kangaroos
        #           grazed Australia (Australia, New Zealand, North American
        #           Great Basin); changes need active restoration, soil is
        #           tightly coupled to cover, higher invasion risk.
        # After Cingolani et al. (2005).
        self.grazing_history: str = "short"
        # Years of support given to the Traditional Owner-led fire program.
        # Three years establishes it.
        self.cultural_burn_years: int = 0
        # Headless mode: suppress input() and print(); collect output in messages.
        self.headless: bool = False
        self.messages: list[str] = []
        self.headlines: list[str] = []
        # True when the chosen action did not happen, so the turn loop knows
        # that no money was taken and the year should not advance.
        self.action_refused: bool = False
        self.action_log: list[dict] = []
        self.fire_years: list[tuple[int, str]] = []
        # Net change by (measure, process), for this year and the whole game.
        self._year_causes: dict[tuple[str, str], float] = {}
        self._game_causes: dict[tuple[str, str], float] = {}
        self._year_event: str = ""

    @property
    def _long_history(self) -> bool:
        return self.grazing_history == "long"

    @property
    def _cultural_burn_ready(self) -> bool:
        return self.cultural_burn_years >= self.CULTURAL_YEARS_NEEDED

    @property
    def optimal_fire_interval(self) -> str:
        """The best years between fires, as text for the end screen."""
        return "{}-{}".format(*self.BEST_FIRE_INTERVAL)

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------
    def _compute_fn(self) -> float:
        """Weighted composite of the three ecological sub-functions.

        Soil function is weighted highest because it's the slow-building
        substrate everything else depends on — degraded soil cannot support
        high productivity or good hydrology in the long run.
        """
        return self.clamp(
            0.30 * self.fn_productivity
            + 0.40 * self.fn_soil
            + 0.30 * self.fn_hydrology
        )

    def _recompute_ecosystem_function(self) -> None:
        self.fn_productivity     = self.clamp(self.fn_productivity)
        self.fn_soil             = self.clamp(self.fn_soil)
        self.fn_hydrology        = self.clamp(self.fn_hydrology)
        self.ecosystem_function  = self._compute_fn()

    def clear_screen(self) -> None:
        if not self.headless:
            os.system("cls" if os.name == "nt" else "clear")

    def pause(self, prompt: str = "\nPress Enter to continue...") -> None:
        if not self.headless:
            input(prompt)

    @staticmethod
    def clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
        return max(lo, min(hi, x))

    def _log(self, *args, sep: str = " ") -> None:
        """Collect output. In terminal mode also prints immediately."""
        msg = sep.join(str(a) for a in args)
        self.messages.append(msg)
        if not self.headless:
            print(msg)

    def _headline(self, text: str) -> None:
        """Log a line and also show it in the short summary of the turn."""
        self.headlines.append(text)
        self._log(text)

    def begin_turn(self) -> None:
        """Clear last turn's output. Call before each action."""
        self.messages.clear()
        self.headlines.clear()
        self.action_refused = False

    def _refuse(self, reason: str) -> None:
        """Explain why an action did not happen; nothing is charged."""
        self.action_refused = True
        self._log(reason)

    def spend(self, amount: int) -> bool:
        if not self.hard_mode:
            return True
        if self.budget < amount:
            self._refuse(f"🚫 Not enough budget. Need ${amount}, have ${self.budget}.")
            return False
        self.budget -= amount
        return True

    def _snapshot(self) -> dict[str, float]:
        return {attr: getattr(self, attr) for attr in MEASURE_NAMES}

    def _finish_action(self, name: str, cost: int, before: dict[str, float]) -> None:
        """Record an action and report what it really changed."""
        self._recompute_ecosystem_function()
        self.action_log.append({
            "year": self.year,
            "action": name,
            "cost": cost if self.hard_mode else 0,
        })
        changes = [
            f"{label} {getattr(self, attr) - before[attr]:+.1f}"
            for attr, label in MEASURE_NAMES.items()
            if abs(getattr(self, attr) - before[attr]) >= 0.05
        ]
        self._headline(f"{name}: {', '.join(changes) or 'no immediate change'}.")

    def _shift(self, attr: str, delta: float, cause: str) -> float:
        """Change a measure during the year and remember which process did it."""
        old = getattr(self, attr)
        new = self.clamp(old + delta)
        setattr(self, attr, new)
        key = (attr, cause)
        self._year_causes[key] = self._year_causes.get(key, 0.0) + new - old
        self._game_causes[key] = self._game_causes.get(key, 0.0) + new - old
        return new - old

    @staticmethod
    def prompt_int(prompt: str, valid: range) -> Optional[int]:
        try:
            value = int(input(prompt))
        except ValueError:
            return None
        return value if value in valid else None

    def _pick_option(
        self, title: str, options: list[Option], choice: Optional[int],
    ) -> Optional[Option]:
        """Return the chosen option, asking in the terminal if none was given."""
        if choice is None:
            self._log(f"\n=== {title} ===")
            for i, opt in enumerate(options, 1):
                price = f" - ${opt.cost}" if self.hard_mode and opt.cost else ""
                self._log(f"{i}. {opt.label}{price}\n     {opt.note}")
            cancel = len(options) + 1
            self._log(f"{cancel}. Cancel")
            picked = self.prompt_int(
                f"\nEnter your choice (1-{cancel}): ", range(1, cancel)
            )
            if picked is None:
                self._refuse("No changes made.")
                return None
            return options[picked - 1]

        for opt in options:
            if opt.choice == choice:
                return opt
        self._refuse("That option is not available.")
        return None

    # ------------------------------------------------------------------
    # Terminal interface
    # ------------------------------------------------------------------
    def run_game(self) -> None:
        self._show_intro()

        while not self.game_over:
            self.display_status()
            advance = self.show_menu()
            if advance and not self.game_over:
                self.simulate_year()
                self._check_end_conditions()
                self._log("\nThis year in brief:")
                for line in self.headlines:
                    self._log(f"  • {line}")
                self.pause()

        self._show_final_summary()

    def _show_intro(self) -> None:
        self.clear_screen()
        self._log("=" * 60)
        self._log("ECOSYSTEM MANAGEMENT: STATE AND TRANSITION ADVENTURE")
        self._log("=" * 60)
        self._log("\nWelcome! You are managing a degraded grassland that shrubs")
        self._log("have taken over. You have 30 years to restore the grassland.")
        self._log("\nThe land can sit in different states that are hard to reverse:")
        self._log("  • GRASSLAND  - grass-dominated, frequent fires")
        self._log("  • TRANSITION - mixed and unstable")
        self._log("  • SHRUBLAND  - shrub-dominated, infrequent fires")
        self._log("\nGrass is tracked in three ways:")
        self._log("  • COVER     - how much ground is occupied by grass")
        self._log("  • BIOMASS   - standing crop + litter (the fuel load)")
        self._log("  • DIVERSITY - richness of the grass community")
        self._log("\nWithout fire, thatch builds up, smaller species are shaded out")
        self._log("and shrubs return. Light grazing thins the thatch but does not")
        self._log("stop the shrubs.")

        self._choose_grazing_history()
        self._choose_difficulty()
        self.pause("\nPress Enter to begin your adventure...")

    def _choose_grazing_history(self) -> None:
        self._log("\n" + "-" * 60)
        self._log("What is this ecosystem's evolutionary grazing history?")
        self._log("\n  1. LONG history — grasses evolved with large hoofed grazers")
        self._log("     (Eurasian steppe, North American Great Plains).")
        self._log("     Light to moderate grazing can lift diversity.")
        self._log("     Land recovers from moderate overgrazing if it is rested")
        self._log("     early and burnt regularly. Lower weed risk.")
        self._log("\n  2. SHORT history — no hard-hoofed livestock until recently")
        self._log("     (Australia, New Zealand, North American Great Basin).")
        self._log("     Australia's grasses did evolve with kangaroos, but have few")
        self._log("     defences against sustained heavy stocking. Changes do not")
        self._log("     reverse just by removing livestock: they need active")
        self._log("     restoration. Higher weed risk.")
        self._log("\n  Rainfall matters too: this site is moderately wet. In dry")
        self._log("  country, recovery is slower and light grazing helps less.")
        while True:
            choice = input("\nEnter 1 or 2: ").strip()
            if choice == "1":
                self.grazing_history = "long"
                self._log("\nLONG history: early rest plus fire works; late rest does not.")
                return
            if choice == "2":
                self.grazing_history = "short"
                self._log("\nSHORT history: rest alone will not restore this land.")
                return
            self._log("Please enter 1 or 2.")

    def _choose_difficulty(self) -> None:
        self._log("\n" + "-" * 60)
        self._log("Choose difficulty:")
        self._log("  1. EASY - field observations and ecologist tips appear,")
        self._log("           and budget is not a constraint. Focus on the ecology.")
        self._log("  2. HARD - no hints, and you have a tight management budget")
        self._log(f"           (start: ${self.STARTING_BUDGET}, annual top-up: "
              f"${self.ANNUAL_BUDGET}). Spend carefully. Hard mode is much")
        self._log("           tougher on short-history land than on long-history land.")
        while True:
            choice = input("\nEnter 1 or 2: ").strip()
            if choice == "1":
                self.hard_mode = False
                self._log("\nEASY MODE: hints will appear, money is no object.")
                return
            if choice == "2":
                self.hard_mode = True
                self._log("\nHARD MODE: no hints, and resources are limited.")
                return
            self._log("Please enter 1 or 2.")

    def _check_end_conditions(self) -> None:
        if self.ecosystem_function <= 0:
            self._headline("💀 ECOSYSTEM COLLAPSE: ecosystem function has reached zero.")
            self.game_over = True
        elif self.year >= self.GAME_LENGTH:
            self.game_over = True

    def display_status(self) -> None:
        self.clear_screen()
        self._log("\n===== ECOSYSTEM STATUS =====")
        self._log(f"Year: {self.year} / {self.GAME_LENGTH}")
        self._log(f"Current State: {self.current_state.value}")

        bars = [
            ("Grass Cover       ", self.grass_cover,        "🌿",  5),
            ("Grass Biomass     ", self.grass_biomass,      "🌾",  5),
            ("Grass Diversity   ", self.grass_diversity,    "🌼", 10),
            ("Shrub Density     ", self.shrub_density,      "🌳",  5),
            ("Ecosystem Function", self.ecosystem_function, "🌱", 10),
            ("Grazing Pressure  ", self.grazing_pressure,   "🐄", 10),
        ]
        for label, value, emoji, divisor in bars:
            self._log(f"{label}: {value:5.1f}%  {emoji * int(value / divisor)}")

        self._log(f"Years since last fire: {self.years_since_fire}")
        if self.hard_mode:
            self._log(f"Budget: ${self.budget}")

        descriptions = {
            State.GRASSLAND:  "Grass feeds fire, and fire keeps shrubs small.",
            State.TRANSITION: "Shifting between grass and shrub dominance — careful management is needed.",
            State.SHRUBLAND:  "Shrubs shade out grass, so there is little fuel and fire is weak.",
        }
        self._log(f"\n{descriptions[self.current_state]}")

        if not self.hard_mode:
            hints = self._diagnostic_hints()
            if hints:
                self._log("\nField observations:")
                for hint in hints:
                    self._log(f"  • {hint}")

        if self.invasive_species:
            self._log("\n⚠️ ACTIVE INVASIVE SPECIES:")
            for i, sp in enumerate(self.invasive_species, 1):
                self._log(f"  {i}. {sp.name} — Impact: {int(sp.strength * 100)}%")

    def _diagnostic_hints(self) -> list[str]:
        hints: list[str] = []
        if self.grazing_pressure > 45:
            hints.append("Grazing is heavy — grass cannot regrow, and bare ground lets shrubs in.")
        if self.shrub_density > self.SHRUB_THRESHOLD:
            hints.append("Shrubs are well established and resprout after fire. "
                         "Clear them first, then use fire to keep them down.")
        elif self.shrub_density > 40:
            hints.append("Shrubs are still thick enough to resprout after fire and to shade "
                         "out seedlings. Clear them again before you seed or burn.")
        elif (self.shrub_density > 10 and self.grass_biomass >= 40
              and self.years_since_fire >= self.BEST_FIRE_INTERVAL[0]):
            hints.append("Shrubs are small, and there is enough fuel for a prescribed burn "
                         "to kill many of them.")
        if (self._open_ground() >= self.SEED_OPEN_GROUND and self.grass_cover < 50
                and self.grazing_pressure <= 40):
            hints.append("There is open ground but little grass, so seed has room to establish.")
        if self.grass_biomass > 70 and self.years_since_fire >= self.BEST_FIRE_INTERVAL[0]:
            hints.append("Grass thatch is heavy — fire would open it up"
                         + (", and so would light grazing." if self._long_history else "."))
        if self.grass_diversity < 30 and self.grass_cover >= 50:
            hints.append("Grass cover is good but few species are present.")
        if self.grass_biomass < 25 and self.years_since_fire >= 3:
            hints.append("Fuel is too low for an effective burn — let grass build up first.")

        if self.grass_biomass > 45 and any(
            sp.effect in GRAZABLE_INVASIVE_EFFECTS for sp in self.invasive_species
        ):
            hints.append("Goats and sheep would eat some of the weeds present.")

        if self.fn_soil < 30:
            hints.append("Soil function is degraded — this slows grass regrowth and limits "
                         "productivity and hydrology. Avoid herbicide and machinery.")
        elif self.fn_soil < 45 and self.fn_productivity > self.fn_soil + 15:
            hints.append("Productivity is running ahead of soil health — gains will "
                         "stall unless soil recovers under good grass cover.")
        if self.fn_hydrology < 30 and self.grass_cover < 50:
            hints.append("Hydrology is poor — more grass cover would help water soak in.")
        return hints

    def show_menu(self) -> bool:
        price = lambda cost: f" - ${cost}" if self.hard_mode else ""
        if self._cultural_burn_ready:
            cb_label = ("Invite the Traditional Owner team to burn"
                        + price(self.CULTURAL_BURN_COST))
        else:
            cb_label = (f"Support a Traditional Owner-led fire program "
                        f"[{self.cultural_burn_years}/{self.CULTURAL_YEARS_NEEDED} yrs]"
                        + price(self.CULTURAL_INVEST_COST))
        actions: dict[str, tuple[str, Callable[[], None], bool]] = {
            "1": ("Conduct prescribed burn" + price(self.BURN_COST),
                  self.conduct_prescribed_burn, True),
            "2": (cb_label,                         self._cultural_burn_action,    True),
            "3": ("Adjust grazing pressure",        self.adjust_grazing,           True),
            "4": ("Remove shrubs",                  self.remove_shrubs,            True),
            "5": ("Reseed native grasses",          self.reseed_grasses,           True),
            "6": ("Manage invasive species",        self.manage_invasive_species,  True),
            "7": ("Rest and monitor (advance one year)", self.do_nothing,          True),
            "8": ("View ecosystem state history",   self.display_history,          False),
            "9": ("Exit game",                      self.exit_game,                False),
        }

        self._log("\n=== MANAGEMENT OPTIONS ===")
        for key, (label, _, _) in actions.items():
            self._log(f"{key}. {label}")

        choice = input("\nWhat would you like to do? ").strip()
        if choice in actions:
            _, handler, advances = actions[choice]
            self.begin_turn()
            handler()
            if self.action_refused:
                self.pause()
            return advances and not self.game_over and not self.action_refused

        self._log("Invalid choice. Please try again.")
        self.pause()
        return False

    def exit_game(self) -> None:
        self._log("\nExiting game. Thanks for playing!")
        self.game_over = True

    def display_history(self) -> None:
        self._log("\n=== ECOSYSTEM STATE HISTORY ===")
        if not self.history:
            self._log("No state transitions have occurred yet.")
        else:
            for event in self.history:
                self._log(event)
        self.pause()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def do_nothing(self) -> None:
        """Rest and monitor: an ordinary year with no intervention or cost."""
        self._finish_action("Rest and monitor", 0, self._snapshot())

    def _cultural_burn_action(self) -> None:
        """Dispatch: support the program until established, then request a burn."""
        if self._cultural_burn_ready:
            self.conduct_cultural_burn()
        else:
            self.invest_cultural_burning()

    def _fire_shrub_density_factor(self) -> tuple[float, str]:
        if self.shrub_density < self.GRASS_THRESHOLD:
            return 1.0, ""
        if self.shrub_density < self.SHRUB_THRESHOLD:
            return 0.5, ("  Larger shrubs resprouted from lignotubers — "
                         "fire mainly killed seedlings and saplings.")
        return 0.2, ("  Mature shrubs survived by resprouting from "
                     "lignotubers and epicormic buds. Fire alone won't "
                     "reverse established shrubland.")

    def _burn_vegetation(self, kind: str, shrub_kill: float,
                         cover_loss: float, biomass_left: float) -> None:
        """Effects shared by every fire: resprouting shrubs, burnt grass, clock."""
        factor, message = self._fire_shrub_density_factor()
        self.shrub_density = self.clamp(self.shrub_density - shrub_kill * factor)
        if message:
            self._log(message)
        burnt = min(self.grass_cover, cover_loss)
        self.grass_cover -= burnt
        self.resprouting_cover += burnt
        self.grass_biomass *= biomass_left
        self.years_since_fire = 0
        self.fire_years.append((self.year, kind))

    def _years_off_best_interval(self) -> int:
        """0 if a burn now is well timed; negative if too early, positive if late."""
        earliest, latest = self.BEST_FIRE_INTERVAL
        return min(0, self.years_since_fire - earliest) + max(0, self.years_since_fire - latest)

    def _burn_weed_response(self, good_timing: bool) -> None:
        """Fire can set one weed back but never removes it; poor ground gains weeds."""
        susceptible = [sp for sp in self.invasive_species
                       if sp.effect in FIRE_SUSCEPTIBLE_EFFECTS]
        if good_timing and susceptible:
            target = random.choice(susceptible)
            target.strength *= self.FIRE_WEED_WEAKENING
            self._log(f"  The burn set back {target.name}. It is still present and "
                      f"needs follow-up.")
        if (min(self.grass_cover, self.grass_diversity) < self.POOR_GROUND
                and random.random() < self.POOR_GROUND_WEED_CHANCE):
            self.introduce_invasive_species(
                "It germinated on bare, burnt ground; follow-up is needed."
                if self.grass_cover < self.POOR_GROUND else
                "With few native species present, it took hold after the burn; "
                "follow-up is needed."
            )

    def conduct_prescribed_burn(self) -> None:
        if not self.spend(self.BURN_COST):
            return
        before = self._snapshot()
        self._log("\n🔥 Conducting prescribed burn...")

        fuel = self.grass_biomass
        timing = self._years_off_best_interval()

        if fuel < 25:
            self._log("The burn was patchy — insufficient fuel to carry fire.")
            self.shrub_density = self.clamp(
                self.shrub_density
                - random.uniform(*self.BURN_SHRUB_KILL["patchy"])
                * self._fire_shrub_density_factor()[0]
            )
            self.grass_biomass *= 0.6
            self._finish_action("Prescribed burn (patchy)", self.BURN_COST, before)
            return

        carried = self.years_since_fire >= 2
        if not carried:
            self._log("Weak burn — fuel hadn't built up since the last fire.")
            quality, productivity = "partial", random.uniform(-10, 0)
        elif random.random() < min(0.95, 0.3 + fuel / 100):
            self._log("The burn carried well.")
            quality, productivity = "good", random.uniform(5, 12)
        else:
            self._log("The burn was only partially successful.")
            quality, productivity = "partial", random.uniform(-3, 7)
        shrub_kill = random.uniform(*self.BURN_SHRUB_KILL[quality])

        if carried and self.current_state is State.TRANSITION and fuel >= 40:
            shrub_kill *= self.TRANSITION_BURN_BONUS
            self._log("There was enough fuel for a hot burn that killed many saplings.")

        if timing == 0:
            self._log("✨ Good timing: fuel had built up since the last fire.")
            shrub_kill *= self.TIMELY_BURN_BONUS
            productivity += 3
        elif timing >= 3:
            self._log("The burn was overdue, and many shrubs had grown too big to kill.")
            shrub_kill *= 0.7
            productivity -= 5

        self._burn_vegetation("prescribed", shrub_kill, random.uniform(5, 10), 0.15)
        self.fn_productivity += productivity
        self.fn_soil += random.uniform(*self.BURN_SOIL_CHANGE)

        if timing < 0:
            self.grass_diversity = self.clamp(self.grass_diversity - random.uniform(1, 3))
            self._log("  Native plants had too little time to recover since the last fire.")
        elif fuel > self.THATCH_BIOMASS:
            self.grass_diversity = self.clamp(
                self.grass_diversity + random.uniform(*self.BURN_DIVERSITY_GAIN)
            )
            self._log("  The fire removed thatch and let light reach smaller plants.")
        elif fuel < 30:
            self.grass_diversity = self.clamp(self.grass_diversity - random.uniform(1, 4))
            self._log("  Burning sparse grass cost some diversity.")

        self._finish_action("Prescribed burn", self.BURN_COST, before)
        self._burn_weed_response(timing == 0)

        if not self.hard_mode and timing:
            direction = "sooner" if timing > 0 else "later"
            self._headline(f"Ecologist's tip: this burn would have helped more if it "
                           f"had come {direction}.")

    def invest_cultural_burning(self) -> None:
        """Support a Traditional Owner-led fire program for one year.

        The payment covers ranger wages, access agreements, training and
        follow-up. The knowledge stays with the Traditional Owners. Three years
        of support, not necessarily in a row, establish the program.
        """
        if self._cultural_burn_ready:
            self._refuse("The Traditional Owner-led fire program is already established.")
            return
        if not self.spend(self.CULTURAL_INVEST_COST):
            return

        before = self._snapshot()
        self.cultural_burn_years += 1
        remaining = self.CULTURAL_YEARS_NEEDED - self.cultural_burn_years

        self._log("\n🤝 Supporting a Traditional Owner-led fire program.")
        self._log({
            1: "  Your support pays for meetings, access agreements and ranger wages.",
            2: "  Your support pays for ranger wages, training and site visits.",
        }.get(self.cultural_burn_years,
              "  The program is established. Its team will assess this site, lead "
              "burns, or advise waiting at no cost."))
        if remaining > 0:
            self._log(f"  {remaining} more year{'s' if remaining > 1 else ''} of "
                      f"support needed before burns begin.")
        self._finish_action(
            f"Fire program support, year {self.cultural_burn_years} of "
            f"{self.CULTURAL_YEARS_NEEDED}", self.CULTURAL_INVEST_COST, before)

    def cultural_burn_block_reason(self) -> Optional[str]:
        """Why the Traditional Owner team would not burn this season, or None."""
        if self.years_since_fire < self.CULTURAL_MIN_YEARS:
            return "This site burned too recently."
        if self.grass_biomass < self.CULTURAL_MIN_FUEL:
            return "There is too little grass fuel to carry a burn."
        return None

    def conduct_cultural_burn(self) -> None:
        """The Traditional Owner team assesses the site and leads a burn.

        Modelled as a cooler, patchier fire than a prescribed burn: it kills no
        more shrubs, but burns less grass and gains more diversity where the
        site is in fair condition. Published results vary with site condition,
        and the numbers here are teaching assumptions.
        """
        if not self._cultural_burn_ready:
            self._refuse("The Traditional Owner-led fire program needs "
                         f"{self.CULTURAL_YEARS_NEEDED} years of support first.")
            return
        reason = self.cultural_burn_block_reason()
        if reason:
            self._refuse(f"The Traditional Owner team advises waiting. {reason} "
                         f"There is no charge.")
            return
        if not self.spend(self.CULTURAL_BURN_COST):
            return

        before = self._snapshot()
        timely = self._years_off_best_interval() == 0
        self._log("\n🌀 The Traditional Owner team assesses the site and leads the burn.")

        shrub_kill = random.uniform(*self.CULTURAL_SHRUB_KILL)
        if timely:
            shrub_kill *= self.TIMELY_BURN_BONUS

        fair = self.grass_cover > 40 and self.grass_diversity > self.POOR_GROUND
        gain = random.uniform(*self.CULTURAL_DIVERSITY_GAIN["fair" if fair else "poor"])
        gain *= min(1.0, (100 - self.grass_diversity) / 30)

        self._burn_vegetation("Traditional Owner-led", shrub_kill,
                              random.uniform(2, 5), random.uniform(0.35, 0.50))
        self.grass_diversity = self.clamp(self.grass_diversity + gain)
        self.fn_soil += random.uniform(*self.CULTURAL_SOIL_CHANGE)
        self.fn_hydrology += random.uniform(*self.CULTURAL_HYDROLOGY_CHANGE)
        self.fn_productivity += random.uniform(6, 14)

        self._log("  Burnt and unburnt patches gave different plants room to grow."
                  if fair else
                  "  The site is in poor condition, so few native species responded.")
        self._finish_action("Traditional Owner-led burn", self.CULTURAL_BURN_COST, before)
        self._burn_weed_response(timely)

    def adjust_grazing(self, choice: Optional[int] = None) -> None:
        if choice is None:
            self._log(f"\nCurrent grazing pressure: {self.grazing_pressure:.1f}%")
        opt = self._pick_option("ADJUST GRAZING PRESSURE", self.GRAZING_OPTIONS, choice)
        if opt is None or not self.spend(opt.cost):
            return

        before = self._snapshot()
        old_pressure = self.grazing_pressure
        self.grazing_pressure = self.GRAZING_LEVEL[opt.choice]

        # Long rest is best supported for ground cover, not for diversity or
        # total production, so that is the only bonus.
        if opt.choice == 6 or self.grazing_pressure == 0 < old_pressure:
            self.grass_cover += min(random.uniform(2, 5), self._open_ground())

        self._finish_action(opt.label, opt.cost, before)
        if old_pressure == self.grazing_pressure:
            self._log("Stocking was already at this level.")
        else:
            self._log(f"Grazing pressure: {old_pressure:.0f}% → {self.grazing_pressure:.0f}%.")

    def _open_ground(self) -> float:
        """Percentage of ground not covered by grass or shrubs."""
        return max(0.0, 100 - self.grass_cover - self.shrub_density)

    def remove_shrubs(self, choice: Optional[int] = None) -> None:
        opt = self._pick_option("REMOVE SHRUBS", self.SHRUB_OPTIONS, choice)
        if opt is None:
            return
        if self.shrub_density < 1:
            self._refuse("There are no shrubs left to remove.")
            return
        if not self.spend(opt.cost):
            return

        before = self._snapshot()
        weed_reason = ""
        if opt.choice == 1:
            # Hand tools only shift small plants, the same ones fire can kill.
            factor, _ = self._fire_shrub_density_factor()
            removed = self.HAND_REMOVAL * factor
            if factor < 1:
                self._log("Most of these shrubs are too big to pull or cut by hand.")
        elif opt.choice == 2:
            removed = min(self.shrub_density, self.MECHANICAL_REMOVAL)
            self.resprouting_shrubs += removed * self.MECHANICAL_RESPROUT
            self.fn_soil -= random.uniform(*self.MECHANICAL_SOIL_LOSS)
            passes = 1 + sum(entry["action"] == opt.label for entry in self.action_log)
            if passes > self.MECHANICAL_SAFE_PASSES:
                self.fn_soil -= self.MECHANICAL_REPEAT_LOSS * (passes - self.MECHANICAL_SAFE_PASSES)
                self._log(f"This was machine pass number {passes}, and the soil is compacting. "
                          f"Each further pass does more harm.")
            self.grass_cover *= 1 - self.MECHANICAL_COVER_LOSS
            self._log("Machinery disturbed the soil surface and some grass.")
            if random.random() < 0.15:
                weed_reason = "Weeds came in on the disturbed soil."
        else:
            removed = self.HERBICIDE_REMOVAL
            self.fn_soil -= self.HERBICIDE_SOIL_LOSS
            self.grass_cover = self.clamp(
                self.grass_cover - random.uniform(*self.HERBICIDE_PLANT_LOSS))
            self.grass_diversity = self.clamp(
                self.grass_diversity - random.uniform(*self.HERBICIDE_PLANT_LOSS))
            self._log("Some native plants were killed along with the shrubs.")
            if random.random() < 0.10:
                weed_reason = "Weeds came in where plants had been killed."

        self.shrub_density = self.clamp(self.shrub_density - removed)
        self._finish_action(opt.label, opt.cost, before)
        if weed_reason:
            self.introduce_invasive_species(weed_reason)

    def reseed_grasses(self, choice: Optional[int] = None) -> None:
        opt = self._pick_option("RESEED NATIVE GRASSES", self.RESEED_OPTIONS, choice)
        if opt is None or not self.spend(opt.cost):
            return

        before = self._snapshot()
        open_ground = self._open_ground()
        space = min(1.0, self.SEED_SPACE_FACTOR * open_ground / 100)
        grazing = self.clamp(1 - (self.grazing_pressure - 40) / 50, 0.2, 1.0)
        gain = min(open_ground, random.uniform(*self.SEED_GAIN[opt.choice]) * space * grazing)

        self.grass_cover += gain
        self.grass_diversity = self.clamp(
            self.grass_diversity + gain * self.SEED_DIVERSITY[opt.choice]
        )
        if open_ground < self.SEED_OPEN_GROUND:
            self._log("Little ground was open, so half or more of the seed failed. Seedlings "
                      "need space free of shrubs and grass.")
        if grazing < 1:
            self._log("Stock ate or trampled many of the seedlings.")
        self._finish_action(opt.label, opt.cost, before)

    # ------------------------------------------------------------------
    # Invasive species
    # ------------------------------------------------------------------
    def introduce_invasive_species(self, reason: str = "") -> bool:
        """Add a species not already present. Returns True if one arrived."""
        present = {sp.name for sp in self.invasive_species}
        candidates = [entry for entry in INVASIVE_POOL if entry[0] not in present]
        if len(self.invasive_species) >= self.MAX_INVASIVES or not candidates:
            return False
        name, effect, (lo, hi) = random.choice(candidates)
        self.invasive_species.append(
            Invasive(name=name, effect=effect, strength=random.uniform(lo, hi))
        )
        self._headline(f"⚠️ New weed: {name}. {reason}".rstrip())
        return True

    def apply_invasive_effects(self) -> None:
        effect_handlers = {
            "unpalatable_competitor":  self._effect_unpalatable_competitor,
            "gap_filler":              self._effect_gap_filler,
            "canopy_shade":            self._effect_canopy_shade,
            "rapid_growth":            self._effect_rapid_growth,
            "shade_creator":           self._effect_shade_creator,
        }
        for sp in self.invasive_species:
            effect_handlers[sp.effect](sp)

    def _effect_unpalatable_competitor(self, sp: Invasive) -> None:
        # Stock avoid the mature tussocks, so they build biomass while grazing
        # falls on the natives around them.
        self.grass_biomass = self.clamp(self.grass_biomass + 8 * sp.strength)
        self._shift("grass_diversity", -8 * sp.strength, "weeds")
        if self.grazing_pressure > 30:
            self._shift("grass_diversity", -3 * sp.strength, "weeds")
            self._log(f"  • {sp.name} — stock avoid it once it matures and graze the "
                      f"native grasses instead, which helps it spread.")
        else:
            self._log(f"  • {sp.name} — forms dense tussocks that stock avoid once "
                      f"mature. Grazing will not control it.")

    def _effect_gap_filler(self, sp: Invasive) -> None:
        scale = 4 if self.grass_cover < 60 else 2
        self._shift("grass_diversity", -scale * sp.strength, "weeds")
        self._shift("grass_cover", -scale * sp.strength, "weeds")
        self._log(f"  • {sp.name} — fills bare gaps and is toxic to cattle and horses. "
                  f"It does less harm under dense grass.")

    def _effect_canopy_shade(self, sp: Invasive) -> None:
        self._shift("shrub_density", 6 * sp.strength, "weeds")
        self._shift("grass_cover", -3 * sp.strength, "weeds")
        self._shift("grass_diversity", -8 * sp.strength, "weeds")
        self._log(f"  • {sp.name} — its dense evergreen canopy shades out native grasses.")

    def _effect_rapid_growth(self, sp: Invasive) -> None:
        self._shift("grass_cover", 2 * sp.strength, "weeds")
        self.grass_biomass = self.clamp(self.grass_biomass + 8 * sp.strength)
        self._shift("grass_diversity", -8 * sp.strength, "weeds")
        self.fn_hydrology -= 3 * sp.strength
        self._log(f"  • {sp.name} — spreads sideways, adds fuel and crowds out natives.")

    def _effect_shade_creator(self, sp: Invasive) -> None:
        self._shift("shrub_density", 8 * sp.strength, "weeds")
        self._shift("grass_cover", -5 * sp.strength, "weeds")
        self._shift("grass_diversity", -5 * sp.strength, "weeds")
        self._log(f"  • {sp.name} — forms dense thickets that replace grass.")

    def manage_invasive_species(
        self,
        choice: Optional[int] = None,
        target_idx: Optional[int] = None,
    ) -> None:
        if not self.invasive_species:
            self._refuse("There are currently no invasive species to treat.")
            return
        opt = self._pick_option("MANAGE INVASIVE SPECIES", self.INVASIVE_OPTIONS, choice)
        if opt is None:
            return

        if opt.choice == 1:
            target_idx = self._pick_target(target_idx)
            if target_idx is None:
                self._refuse("No changes made.")
                return
        if opt.choice == 4 and not any(
            sp.effect in GRAZABLE_INVASIVE_EFFECTS for sp in self.invasive_species
        ):
            self._refuse("Goats and sheep will not control the weeds present "
                         "(African lovegrass or African Olive).")
            return
        if not self.spend(opt.cost):
            return

        before = self._snapshot()
        if opt.choice == 1:
            self._targeted_removal(target_idx)
        else:
            self._targeted_grazing()
        self._finish_action(opt.label, opt.cost, before)

    def _pick_target(self, target_idx: Optional[int]) -> Optional[int]:
        """1-based index of the weed to treat; the worst one if headless."""
        valid = range(1, len(self.invasive_species) + 1)
        if target_idx is not None:
            return target_idx if target_idx in valid else None
        if self.headless:
            return max(valid, key=lambda i: self.invasive_species[i - 1].strength)
        for i, sp in enumerate(self.invasive_species, 1):
            self._log(f"  {i}. {sp.name} — Impact: {int(sp.strength * 100)}%")
        return self.prompt_int(f"Which species? (1-{len(valid)}): ", valid)

    def _targeted_removal(self, target_idx: int) -> None:
        target = self.invasive_species[target_idx - 1]
        if random.random() < self.TARGETED_SUCCESS:
            self.invasive_species.pop(target_idx - 1)
            self._headline(f"{target.name} was removed.")
            self.fn_productivity += random.uniform(3, 7)
        else:
            self._headline(f"{target.name} survived treatment.")

    def _targeted_grazing(self) -> None:
        type_effectiveness = {
            "rapid_growth":     (0.30, 0.50),
            "gap_filler":       (0.20, 0.35),
            "shade_creator":    (0.30, 0.50),
        }
        self._log("Goats and sheep were brought in. Cattle would avoid Fireweed, "
                  "which is toxic to them.")
        for sp in list(self.invasive_species):
            if sp.effect not in GRAZABLE_INVASIVE_EFFECTS:
                self._log(f"  Unaffected: {sp.name}.")
                continue
            old_strength = sp.strength
            sp.strength *= 1 - random.uniform(*type_effectiveness[sp.effect])
            self._log(f"  • {sp.name}: impact {int(old_strength * 100)}% "
                      f"→ {int(sp.strength * 100)}%")
            if sp.strength < 0.05:
                self.invasive_species.remove(sp)
                self._headline(f"{sp.name} was grazed out.")

        self.grass_biomass = self.clamp(self.grass_biomass - random.uniform(8, 18))
        if self.grass_cover > 30 and self.grass_diversity > 25:
            self.grass_diversity = self.clamp(self.grass_diversity + random.uniform(2, 5))

    # ------------------------------------------------------------------
    # Yearly dynamics
    # ------------------------------------------------------------------
    def simulate_year(self) -> None:
        self.year += 1
        self.years_since_fire += 1
        if self.hard_mode:
            self.budget += self.ANNUAL_BUDGET
        self._year_causes = {}
        self._year_event = ""
        before = self._snapshot()

        self._apply_grazing_impact()
        self._apply_competition()
        self._apply_shrub_growth()
        self._apply_function_feedback()
        self._apply_grass_regrowth()

        if self.invasive_species:
            self.apply_invasive_effects()

        self._normalise_cover()
        self._apply_biomass_dynamics()
        self._apply_diversity_dynamics()
        self._update_sub_functions()

        self._maybe_introduce_invasive()
        self._random_event()
        self._update_state()
        self._report_year(before)

    def _report_year(self, before: dict[str, float]) -> None:
        self._log(f"\nYear {self.year} changes:")
        for attr, label in MEASURE_NAMES.items():
            self._log(f"  {label.capitalize():<18}: {before[attr]:5.1f}% → "
                      f"{getattr(self, attr):5.1f}%")
        self._log(f"  Years since fire:   {self.years_since_fire}")
        if self.hard_mode:
            self._log(f"  (Annual budget +${self.ANNUAL_BUDGET}, now ${self.budget})")

        attr = max(("grass_cover", "shrub_density", "grass_diversity"),
                   key=lambda a: abs(getattr(self, a) - before[a]))
        change = getattr(self, attr) - before[attr]
        if abs(change) < 1:
            self._headline("Little changed over the rest of the year.")
            return
        # The main driver is the process that pushed hardest in the same direction.
        causes = {cause: amount for (a, cause), amount in self._year_causes.items()
                  if a == attr}
        driver = max(causes, key=lambda c: causes[c] * change)
        reason = (f"of the {self._year_event.lower()}" if driver == "event"
                  else CAUSES[attr, driver])
        self._headline(f"Over the year {MEASURE_NAMES[attr]} went from {before[attr]:.0f}% "
                       f"to {getattr(self, attr):.0f}%, mainly because "
                       f"{reason}.")

    def _apply_grazing_impact(self) -> None:
        p = self.grazing_pressure
        self.grass_biomass = self.clamp(self.grass_biomass - 0.35 * p)
        loss = self.GRAZING_COVER_LOSS[self.grazing_history] * max(0, p - 20) ** 2
        self._shift("grass_cover", -loss, "grazing")

        # Grazing-diversity response, after Cingolani et al. (2005). Long history:
        # a hump, because grazing-tolerant species fill gaps between the tall
        # grasses. Short history: a steady decline above light grazing.
        if self.grass_cover > 25 or p > 45:
            change = interpolate(self.GRAZING_DIVERSITY[self.grazing_history], p)
            if change > 0:
                change *= self._diversity_room()
            self._shift("grass_diversity", change * random.uniform(0.7, 1.3), "grazing")

    def _diversity_room(self) -> float:
        """Share of the usual yearly diversity gain still possible (0-1)."""
        potential = self.DIVERSITY_POTENTIAL[
            "burnt" if self.years_since_fire <= self.GAP_YEARS else "unburnt"]
        return self.clamp((potential - self.grass_diversity) / 20, 0, 1)

    def _apply_grass_regrowth(self) -> None:
        """Surviving tussocks spread into open ground; burnt ones resprout."""
        p = self.grazing_pressure
        vigour = self.clamp(1 - p / self.REGROWTH_GRAZING_LIMIT[self.grazing_history], 0, 1)

        returning = self.resprouting_cover * self.RESPROUT_RATE
        self.resprouting_cover -= returning
        self._shift("grass_cover", min(returning * vigour, self._open_ground()), "resprout")

        half = self.REGROWTH_HALF_COVER[self.grazing_history]
        survivors = self.grass_cover ** 2 / (self.grass_cover ** 2 + half ** 2)
        soil = self.clamp(self.fn_soil / self.REGROWTH_FULL_SOIL, 0.1, 1.0)
        self._shift("grass_cover",
                    self.REGROWTH_RATE[self.grazing_history] * self._open_ground()
                    * survivors * soil * vigour, "regrowth")

    def _apply_biomass_dynamics(self) -> None:
        ceiling = min(100, self.grass_cover * 1.2)
        if self.grass_biomass < ceiling:
            gap = ceiling - self.grass_biomass
            self.grass_biomass += 0.4 * gap
        else:
            excess = self.grass_biomass - ceiling
            self.grass_biomass -= 0.6 * excess
        self.grass_biomass = self.clamp(self.grass_biomass)

    def _apply_diversity_dynamics(self) -> None:
        # Unburnt thatch shades out light-demanding species, then old tussocks
        # die back. Grazing-tolerant short grasses soften this in long history.
        if self.grass_biomass > self.THATCH_BIOMASS and self.years_since_fire > 2:
            depth = (self.grass_biomass - self.THATCH_BIOMASS) / 25
            years_factor = min(2.0, self.years_since_fire / 4)
            self._shift("grass_diversity",
                        -self.THATCH_DIVERSITY_LOSS[self.grazing_history]
                        * depth * years_factor, "thatch")
            if self.years_since_fire > self.THATCH_COLLAPSE_YEARS:
                self._shift("grass_cover",
                            -self.THATCH_COVER_LOSS[self.grazing_history] * depth
                            * years_factor, "thatch")

        excess = self.grass_diversity - self.DIVERSITY_POTENTIAL["unburnt"]
        if self.years_since_fire > self.GAP_YEARS and excess > 0:
            opened = self._long_history and 15 <= self.grazing_pressure <= 45
            self._shift("grass_diversity",
                        -excess * self.UNBURNT_FADE * (0.5 if opened else 1), "unburnt")

        # Passive recovery is faster in long history, where more root crowns
        # survive. In Themeda grassland most native perennials have only a
        # transient seed bank (Morgan 1998), so lost species return slowly.
        if 20 <= self.grass_cover and self.grass_biomass < 80:
            fade_from, fade_to = (45, 60) if self._long_history else (25, 50)
            recovery = random.uniform(*self.DIVERSITY_RECOVERY[self.grazing_history])
            recovery *= self.clamp((fade_to - self.grazing_pressure)
                                   / (fade_to - fade_from), 0, 1)
            self._shift("grass_diversity", recovery * self._diversity_room(), "recovery")

        invasive_load = sum(sp.strength for sp in self.invasive_species)
        if invasive_load > 0.3:
            inv_multiplier = 1.0 if self._long_history else 1.8
            self._shift("grass_diversity", -invasive_load * 1.5 * inv_multiplier, "weeds")

        # Expressed diversity cannot be maintained without plants to express it:
        # at 50%+ cover there is no limit, at 0% only a small soil seed bank is left.
        seed_bank = (12 if self._long_history else 5) * self.fn_soil / 100
        diversity_ceiling = min(100.0, self.grass_cover * 2.0 + seed_bank)
        if self.grass_diversity > diversity_ceiling:
            gap  = self.grass_diversity - diversity_ceiling
            rate = max(2.5, gap * (0.6 if self.grass_cover < 10 else 0.3))
            self._shift("grass_diversity", -min(gap, rate), "cover")

    def _apply_competition(self) -> None:
        if self.shrub_density > 40:
            factor = (self.shrub_density - 30) / 100
            self._shift("grass_cover", -5 * factor, "shrubs")

    def _apply_shrub_growth(self) -> None:
        growth = 2 + self._open_ground() / 20
        if self.shrub_density > 30:
            growth += self.shrub_density / 10
        # Thin grass carries little fire and leaves gaps for shrub seedlings.
        if not self._long_history and self.grass_cover < 50:
            growth *= self.SHORT_HISTORY_SHRUB_BOOST
        self._shift("shrub_density", growth * self.SHRUB_GROWTH_SCALE, "growth")
        self._shift("shrub_density", self.resprouting_shrubs, "resprout")
        self.resprouting_shrubs = 0.0

    def _apply_function_feedback(self) -> None:
        if self.ecosystem_function < 50:
            loss = min(1.5, (50 - self.ecosystem_function) / 20)
            self._shift("grass_cover", -loss, "function")

    def _normalise_cover(self) -> None:
        """Crowding above 100% falls mainly on grass; mature shrubs hold their space."""
        excess = self.grass_cover + self.shrub_density - 100
        if excess > 0:
            taken = -self._shift("grass_cover", -excess * self.OVERFLOW_FROM_GRASS, "shrubs")
            self._shift("shrub_density", taken - excess, "crowding")

    def _update_sub_functions(self) -> None:
        """Update fn_productivity, fn_soil, fn_hydrology then recompute ecosystem_function.

        Soil function constrains the ceilings of productivity and hydrology:
        degraded soils cannot sustain high primary production or good
        infiltration, no matter how much above-ground vegetation you have.
        """

        # Soil-driven ceilings (ecological constraint)
        prod_ceiling  = 50.0 + self.fn_soil * 0.5      # soil=0 → 50; soil=100 → 100
        hydro_ceiling = 40.0 + self.fn_soil * 0.6      # soil=0 → 40; soil=100 → 100

        # ── Productivity ──────────────────────────────────────────────
        # Driven by grass cover + moderate biomass + diversity.
        # Penalised by overgrazing and excessive biomass accumulation.
        diversity_signal = (self.grass_diversity - 50) / 25
        biomass_penalty  = max(0.0, self.grass_biomass - 70) / 15

        if self.grass_cover > 40 and self.shrub_density < 40 and self.grazing_pressure < 60:
            prod_base = 1.2
        elif self.grass_cover < 15 or self.shrub_density > 70:
            prod_base = -1.2
        else:
            prod_base = -0.2

        prod_delta = prod_base + 0.5 * diversity_signal - biomass_penalty
        prod_delta += random.uniform(-0.3, 0.3)
        self.fn_productivity += prod_delta
        # Drag back toward soil-imposed ceiling
        if self.fn_productivity > prod_ceiling:
            self.fn_productivity -= 0.4 * (self.fn_productivity - prod_ceiling)

        # ── Soil function ─────────────────────────────────────────────
        # Slow builder — organic matter from grass litter and root turnover.
        # Degrades under bare ground; compaction from heavy grazing. Soil is
        # better buffered against cover loss in long-history systems (after
        # Cingolani et al. 2005); in short-history systems losing cover
        # triggers faster erosion and loss of the biological soil crust.
        # Dense shrubs without heavy stock also hold soil: encroachment by
        # itself need not degrade it (Eldridge et al. 2011, 2013).
        shrub_held = (self.grass_cover < 15 and self.shrub_density > 50
                      and self.grazing_pressure <= 30)
        if self.grass_cover > 30 and self.grass_biomass > 20:
            soil_delta = random.uniform(0.3, 0.7)   # slow organic-matter build
        elif self.grass_cover < 10 and not shrub_held:
            if self._long_history:
                soil_delta = random.uniform(-0.5, -0.2)  # buffered by reserves
            else:
                soil_delta = random.uniform(-1.4, -0.7)  # rapid erosion spiral
        else:
            soil_delta = random.uniform(-0.2, 0.2)   # neutral

        if self.grazing_pressure > 60:
            # Compaction; stronger where soils have no history of hard hooves
            soil_delta -= 0.5 if not self._long_history else 0.3
        elif self._long_history and 15 <= self.grazing_pressure <= 45:
            soil_delta += self.GRAZING_SOIL_GAIN
        soil_delta += random.uniform(-0.1, 0.1)
        self.fn_soil += soil_delta

        # ── Hydrology ────────────────────────────────────────────────
        # Grass roots maintain soil structure for infiltration. Bare ground
        # sheds water; dense shrubs use more of it.
        if self.grass_cover > 50 and self.shrub_density < 40:
            hydro_delta = random.uniform(0.6, 1.2)
        elif self.grass_cover > 30:
            hydro_delta = random.uniform(0.1, 0.4)
        elif shrub_held:
            hydro_delta = random.uniform(-0.3, 0.2)
        elif self.shrub_density > 50 or self.grass_cover < 15:
            hydro_delta = random.uniform(-1.2, -0.5)
        else:
            hydro_delta = random.uniform(-0.3, 0.2)
        hydro_delta += random.uniform(-0.15, 0.15)
        self.fn_hydrology += hydro_delta
        # Drag back toward soil-imposed ceiling
        if self.fn_hydrology > hydro_ceiling:
            self.fn_hydrology -= 0.4 * (self.fn_hydrology - hydro_ceiling)

        self._recompute_ecosystem_function()

    def _maybe_introduce_invasive(self) -> None:
        # Many pasture weeds evolved with hoofed livestock, so short-history
        # natives compete with them poorly and the invasion window is wider.
        chance = self.WEED_ARRIVAL[self.grazing_history]
        if self.grass_cover > 60 and self.grass_diversity > 50:
            chance *= self.DENSE_SWARD_WEED_FACTOR
        if random.random() < chance:
            self.introduce_invasive_species()

    def _random_event(self) -> None:
        if random.random() > 0.2:
            return

        name, desc, effects, _ = random.choices(
            EVENT_TABLE, weights=[event[3] for event in EVENT_TABLE]
        )[0]
        self._log(f"\n⚠️ ECOLOGICAL EVENT: {name} ⚠️")
        self._log(desc)
        self._year_event = name
        before = self._snapshot()

        if effects.get("fire_reset"):
            shrubs, grass = self.shrub_density, self.grass_cover
            self._burn_vegetation("lightning", -effects["shrubs"], -effects["grass"], 0.2)
            for attr, old in (("shrub_density", shrubs), ("grass_cover", grass)):
                change = getattr(self, attr) - old
                setattr(self, attr, old)
                self._shift(attr, change, "event")
        else:
            self._shift("grass_cover", effects.get("grass", 0), "event")
            self._shift("shrub_density", effects.get("shrubs", 0), "event")
            self._normalise_cover()

        self.fn_productivity += effects.get("productivity", 0)
        self.fn_soil += effects.get("soil", 0)
        self.fn_hydrology += effects.get("hydrology", 0)
        self._recompute_ecosystem_function()

        if name == "Drought":
            self.grass_biomass = self.clamp(self.grass_biomass - random.uniform(10, 20))
        elif name == "Wet Year":
            self.grass_biomass = self.clamp(self.grass_biomass + random.uniform(8, 15))

        self._headline(
            f"{name}: grass cover {self.grass_cover - before['grass_cover']:+.0f}, "
            f"shrubs {self.shrub_density - before['shrub_density']:+.0f}, "
            f"function {self.ecosystem_function - before['ecosystem_function']:+.1f}."
        )

        if name == "Drought" and random.random() < 0.3:
            self.introduce_invasive_species("It took hold in ground opened by drought.")
        elif name == "Wet Year" and self.invasive_species and random.random() < 0.3:
            target = random.choice(self.invasive_species)
            target.strength = min(0.5, target.strength * 1.3)
            self._log(f"The wet conditions strengthened {target.name}.")

    def _update_state(self) -> None:
        previous = self.current_state

        if self.grass_cover < self.GRASS_THRESHOLD and self.shrub_density > self.SHRUB_THRESHOLD:
            self.current_state = State.SHRUBLAND
        elif self.grass_cover > 60 and self.shrub_density < 30:
            self.current_state = State.GRASSLAND
        elif self.grass_cover < self.GRASS_THRESHOLD or self.shrub_density > 40:
            self.current_state = State.TRANSITION

        if previous is not self.current_state:
            self.history.append(
                f"Year {self.year}: Transition from {previous.value} to {self.current_state.value}"
            )
            self._headline({
                State.SHRUBLAND:  "🌳 Threshold crossed: shrubs now dominate. Rest alone "
                                  "will not reverse this.",
                State.GRASSLAND:  "🌿 Threshold crossed: the land is grassland again.",
                State.TRANSITION: f"Threshold crossed: {self._transition_text()}",
            }[self.current_state])

    def _transition_text(self) -> str:
        """What a site in transition looks like, from its actual cover values."""
        if self.grass_cover < 10:
            return "shrubs do not dominate, but there is almost no grass to replace them."
        if self.shrub_density < 10:
            return "shrubs are scarce, but grass is still too thin for grassland."
        return "grass and shrubs are mixed, and the land could go either way."

    # ------------------------------------------------------------------
    # End of game
    # ------------------------------------------------------------------
    def outcome(self) -> dict:
        """How the game ended: title, detail, success and collapsed."""
        collapsed = self.ecosystem_function <= 0
        success = not collapsed and self.current_state is State.GRASSLAND
        if collapsed:
            title = "Ecosystem collapse"
            detail = ("Ecosystem function reached zero: soil, water and plant growth "
                      "can no longer support the community that lived here.")
        elif success:
            title = "Grassland restored"
            if self._compute_score() < 100:
                title = "Grass is back, but the land is poor"
                detail = (f"Grass dominates again, but the land around it works poorly. The "
                          f"weakest part is {self._weakest_function()}.")
            elif self.grass_diversity < self.POOR_GROUND:
                detail = "Grass dominates again, but few native species have returned."
            elif self._burnt_recently():
                detail = "Grass feeds fire, and fire and careful stocking keep shrubs down."
            else:
                detail = ("Clearing and seeding brought the grass back. No planned burn has "
                          "followed lately, so thatch and shrubs are likely to return.")
        elif self.current_state is State.TRANSITION:
            title = "Still in transition"
            text = self._transition_text()
            detail = text[0].upper() + text[1:]
        else:
            title = "Shrubland persists"
            detail = ("The land has settled in an alternative stable state: shrubs limit "
                      "grass, so there is too little fuel for fire to remove them.")
        if not collapsed and self.year < self.GAME_LENGTH:
            detail += f" You stopped in year {self.year}."
        return {"title": title, "detail": detail,
                "success": success, "collapsed": collapsed}

    def _planned_burns(self) -> list[int]:
        """Years of burns the player arranged, leaving out lightning."""
        return [year for year, kind in self.fire_years if kind != "lightning"]

    def _burnt_recently(self) -> bool:
        burns = self._planned_burns()
        return bool(burns) and self.year - burns[-1] <= self.GAP_YEARS

    def _weakest_function(self) -> str:
        attr = min(("fn_productivity", "fn_soil", "fn_hydrology"),
                   key=lambda a: getattr(self, a))
        return f"{MEASURE_NAMES[attr]}, at {getattr(self, attr):.0f}%"

    def score_breakdown(self) -> list[tuple[str, float, float]]:
        """Score rows (label, points, max points). Their sum is the uncapped score."""
        # The geometric mean of the sub-functions rewards BALANCE: strength in
        # one function does not make up for collapse in another.
        balance = (
            max(0.0, self.fn_productivity)
            * max(0.0, self.fn_soil)
            * max(0.0, self.fn_hydrology)
        ) ** (1.0 / 3.0)
        # Balance across functions: critically low ones cost extra points.
        critical = sum(max(0.0, 25 - sub) * 1.5 for sub in
                       (self.fn_productivity, self.fn_soil, self.fn_hydrology))
        state_points = {State.GRASSLAND: 35.0, State.TRANSITION: 18.0, State.SHRUBLAND: 0.0}
        rows = [
            ("Ecosystem function (soil, water, productivity)", balance * 1.5, 150.0),
            ("Grass diversity",       self.grass_diversity * 0.4,                40.0),
            ("Final state",           state_points[self.current_state],          35.0),
            ("Grass cover",           self.grass_cover * 0.25,                   25.0),
            ("Few shrubs",            (100 - self.shrub_density) * 0.2,          20.0),
            ("Moderate grass biomass", (100 - abs(self.grass_biomass - 50)) * 0.15, 15.0),
            ("Critically low functions", -critical,                              0.0),
            ("Weeds remaining",       -8.0 * len(self.invasive_species),         0.0),
        ]
        if self.ecosystem_function <= 0:
            rows.append(("Ecosystem collapse", -sum(row[1] for row in rows), 0.0))
        return rows

    def _compute_score(self) -> int:
        return int(max(0, min(200, sum(row[1] for row in self.score_breakdown()))))

    def _rating(self, score: int) -> str:
        """Rating line. The top one also needs grassland kept open by recent burns."""
        restored = self.current_state is State.GRASSLAND
        if score >= 160 and restored and self._burnt_recently():
            return "Master Ecologist - Your management was exceptional!"
        healthy = (restored and self.grass_diversity >= self.POOR_GROUND
                   and min(self.fn_productivity, self.fn_soil, self.fn_hydrology) >= 25)
        if score >= 120 and not healthy:
            return ("Skilled Land Manager - Much improved, but grass cover, native diversity "
                    "or ecosystem function is still low.")
        if score >= 120:
            return ("Skilled Land Manager - Your ecosystem is in good condition."
                    if self._burnt_recently() else
                    "Skilled Land Manager - Good condition now, but it needs regular fire to last.")
        if score >= 80 and self.current_state is not State.SHRUBLAND:
            return "Competent Steward - The land has improved but is not yet secure."
        return "Novice Manager - Ecological management is challenging!"

    def debrief(self) -> list[str]:
        """Short plain lines about this run, for the end screen."""
        planned = self._planned_burns()
        interval = ("Burning every {} to {} years works best here: long enough for fuel to "
                    "build, short enough to stop thatch and shrubs."
                    .format(*self.BEST_FIRE_INTERVAL))
        if planned:
            fire = f"Planned burns: year{'s' if len(planned) > 1 else ''} " \
                   f"{', '.join(map(str, planned))}. {interval}"
        else:
            fire = f"You never carried out a planned burn that spread. {interval}"

        # No run comes near full points for function, so it is reported apart.
        lost = {label.lower(): most - points
                for label, points, most in self.score_breakdown()[1:]
                if label != "Ecosystem collapse"}
        worst = max(lost, key=lost.get)
        limit = (f"Most room to improve: {worst} ({lost[worst]:.0f} points lost). "
                 f"Weakest ecosystem function: {self._weakest_function()}.")

        clearings = sum(entry["action"] in [opt.label for opt in self.SHRUB_OPTIONS]
                        for entry in self.action_log)
        if clearings:
            lesson = (f"You cleared shrubs {clearings} time{'s' if clearings > 1 else ''}. "
                      "Clearing alone rarely lasts: it needs follow-up fire and lower grazing.")
        else:
            lesson = ("You never cleared shrubs. Dense shrubs resprout after fire, so they need "
                      "clearing first; clearing then lasts only with fire and lower grazing.")
        lines = [fire, limit, self._main_feedback(), lesson]
        if self.cultural_burn_years:
            lines.append("Published results of cultural burning vary between sites. This game "
                         "models a few ecological effects, not cultural ones, and its numbers "
                         "are teaching assumptions.")
        lines.append("Shrublands elsewhere can be healthy ecosystems. The goal here was grassland.")
        return lines

    def _main_feedback(self) -> str:
        """What kept the grassland, or the feedback that cost most grass cover."""
        if self.current_state is State.GRASSLAND:
            if len(self._planned_burns()) >= 3:
                return ("The grass-fire feedback worked for you: grass supplied fuel, and fire "
                        "kept shrubs small and thatch thin.")
            return ("You restored grass mainly by clearing and seeding. Without regular burns, "
                    "shrubs and thatch keep coming back, so that work never ends.")
        feedbacks = {
            "grazing": "Grazing feedback: stock ate more grass than grew back, and shrubs moved "
                       "into the bare ground.",
            "shrubs":  "Shrub feedback: shrubs shaded out grass, which left less fuel and "
                       "weaker fire, so shrubs kept spreading.",
            "thatch":  "Thatch feedback: without fire, dead grass built up and smothered "
                       "living grass.",
            "function": "Soil feedback: poor soil and water function slowed grass, and thin "
                        "grass kept soil poor.",
        }
        losses = {cause: self._game_causes.get(("grass_cover", cause), 0.0)
                  for cause in feedbacks}
        return feedbacks[min(losses, key=losses.get)]

    def _show_final_summary(self) -> None:
        self.clear_screen()
        result = self.outcome()
        self._log(f"\n{result['title'].upper()}")
        self._log(result["detail"])

        self._log("\nFINAL STATISTICS:")
        self._log(f"  Final grass cover:        {self.grass_cover:.1f}%")
        self._log(f"  Final grass biomass:      {self.grass_biomass:.1f}%")
        self._log(f"  Final grass diversity:    {self.grass_diversity:.1f}%")
        self._log(f"  Final shrub density:      {self.shrub_density:.1f}%")
        self._log(f"  Final ecosystem function: {self.ecosystem_function:.1f}%")
        self._log(f"  State transitions:        {len(self.history)}")
        self._log(f"  Invasive species present: {len(self.invasive_species)}")

        self._log("\nSCORE:")
        for label, points, most in self.score_breakdown():
            out_of = f" / {most:.0f}" if most else ""
            self._log(f"  {label:<47}{points:6.1f}{out_of}")
        score = self._compute_score()
        self._log(f"\nFINAL SCORE: {score}/200 (points above 200 are not counted)")
        if not result["collapsed"]:
            self._log(f"RATING: {self._rating(score)}")

        self._log("\nWHAT HAPPENED:")
        for line in self.debrief():
            self._log(f"  • {line}")
        self._log("\nTHANK YOU FOR PLAYING!")
        self.pause("\nPress Enter to exit...")


if __name__ == "__main__":
    game = EcosystemAdventure()
    game.run_game()
