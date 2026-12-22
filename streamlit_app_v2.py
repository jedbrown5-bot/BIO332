"""Streamlit v2 — Ecosystem Management: immersive themed interface + Plotly charts."""
from __future__ import annotations

import copy
import csv
import html
import io
import math
import random

# Not used directly. Plotly looks at pandas while drawing, and fails if another
# session is still half-way through loading it, so load it before any chart.
import pandas  # noqa: F401
import streamlit as st
import plotly.graph_objects as go

from ecosystem_game import EcosystemAdventure, GRAZABLE_INVASIVE_EFFECTS, Option, State

# ── Page config ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Ecosystem Manager",
    page_icon="🌿",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Theme constants ───────────────────────────────────────────────────────────

STATE_THEME = {
    State.GRASSLAND: {
        "bg":     "#1b4332",
        "mid":    "#2d6a4f",
        "emoji":  "🌿",
        "label":  "Grassland",
    },
    State.TRANSITION: {
        "bg":     "#6b4300",
        "mid":    "#8a5a00",
        "emoji":  "🌾",
        "label":  "Transition",
    },
    State.SHRUBLAND: {
        "bg":     "#5c1e1e",
        "mid":    "#7c2d2d",
        "emoji":  "🌳",
        "label":  "Shrubland",
    },
}

OK, WARN, BAD, NEUTRAL = "#2d8a5f", "#c98200", "#b3321f", "#6d6875"

# (label, attribute, icon, direction that is better: 1 up, -1 down, 0 neither)
METRIC_DEFS = [
    ("Grass Cover",        "grass_cover",        "🌿",  1),
    ("Shrub Density",      "shrub_density",      "🌳", -1),
    ("Grass Diversity",    "grass_diversity",    "🌼",  1),
    ("Grass Biomass",      "grass_biomass",      "🌾",  0),
    ("Ecosystem Function", "ecosystem_function", "🌱",  1),
    ("Grazing Pressure",   "grazing_pressure",   "🐄",  0),
]

SUB_FN_DEFS = [
    ("Productivity",  "fn_productivity", "☀️"),
    ("Soil",          "fn_soil",         "🪱"),
    ("Hydrology",     "fn_hydrology",    "💧"),
]

METRIC_HELP = {
    "grass_cover":        "How much of the ground grass occupies.",
    "shrub_density":      "How much of the ground shrubs occupy.",
    "grass_diversity":    "How rich the grassland is in plant species.",
    "grass_biomass":      "Standing grass and dead litter: the fuel for fire. "
                          "Too much becomes thatch that shades out small plants.",
    "ecosystem_function": "How well the land works overall: productivity 30%, "
                          "soil 40%, hydrology 30%.",
    "grazing_pressure":   "How heavily the land is stocked. You set this.",
    "fn_productivity":    "Plant growth. Limited by poor soil.",
    "fn_soil":            "Organic matter, soil life and structure. "
                          "Slow to build, quick to lose.",
    "fn_hydrology":       "How well water soaks in and stays. Limited by poor soil.",
}

# The state needs more to be reached than to be kept, so it can outlast the goals.
KEEPS_STATE = ("Once restored, the land stays grassland until grass falls below 40% or "
               "shrubs rise above 40%.")

HISTORY_TRACK = [attr for _, attr, _, _ in METRIC_DEFS] + [
    attr for _, attr, _ in SUB_FN_DEFS
]

# (attribute, name, colour, dash, marker): each series differs in all three so
# that it can be told apart without colour vision.
CHART_SERIES = [
    ("grass_cover",        "Grass cover",        "#0a8f62", "solid",   "circle"),
    ("shrub_density",      "Shrubs",             "#a3264f", "dash",    "square"),
    ("grass_diversity",    "Diversity",          "#1f5fbf", "dot",     "diamond"),
    ("ecosystem_function", "Function",           "#c98200", "dashdot", "x"),
]
SUB_FN_SERIES = [
    ("fn_productivity", "Productivity", "#c98200", "solid", "circle"),
    ("fn_soil",         "Soil",         "#8a4b20", "dash",  "square"),
    ("fn_hydrology",    "Hydrology",    "#1f5fbf", "dot",   "diamond"),
]

ACTION_ICONS = {
    "🔥": "prescribed burn",
    "🌀": "Traditional Owner-led burn",
    "🤝": "fire program support",
    "🐄": "grazing change",
    "🪓": "shrub clearing",
    "🌱": "seeding",
    "🚫": "weed control",
}


# ── CSS ───────────────────────────────────────────────────────────────────────

def _inject_css() -> None:
    st.markdown("""
    <style>
    .block-container {
        /* Streamlit's top bar is 60px high; start below it. */
        padding: 3.9rem 2.5rem 2rem !important;
        max-width: 1400px !important;
    }
    [data-testid="stVerticalBlock"] { gap: 0.6rem; }
    /* Streamlit pulls the next element up under each text block; stop that. */
    [data-testid="stMarkdown"] [data-testid="stMarkdownContainer"] { margin-bottom: 0; }

    /* ── Buttons ── */
    .stButton button, .stDownloadButton button {
        border-radius: 10px;
        border: 1.5px solid #d1d5db;
        background: #ffffff;
        color: #1a2e22;
        padding: 8px 14px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.05);
        transition: all 0.15s ease;
    }
    .stButton button p, .stDownloadButton button p {
        font-weight: 600;
        font-size: 0.9rem;
    }
    .stButton button:hover:not(:disabled) {
        border-color: #52b788;
        background: #f0faf4;
        color: #1b4332;
        box-shadow: 0 3px 10px rgba(52,183,120,0.18);
        transform: translateY(-1px);
    }
    .stButton button:disabled, .stButton button:disabled p {
        background: #eceeec;
        color: #5b6470;
    }
    .stButton button:disabled {
        box-shadow: none;
        cursor: not-allowed;
    }
    .stButton button[kind="primary"], .stButton button[kind="primary"] p {
        background: #2d6a4f;
        border-color: #2d6a4f;
        color: #ffffff;
    }
    .stButton button[kind="primary"]:hover,
    .stButton button[kind="primary"]:hover p {
        background: #1b4332;
        color: #ffffff;
    }
    .st-key-start button { padding: 12px 20px; }
    .st-key-start button p { font-size: 1.05rem; }

    /* ── Themed blocks ── */
    .eg-hero {
        border-radius: 16px; padding: 14px 24px; color: #ffffff;
        box-shadow: 0 6px 20px rgba(0,0,0,0.25);
        display: flex; flex-wrap: wrap; gap: 4px 28px;
        align-items: center; justify-content: space-between;
    }
    .eg-hero .eg-small { font-size: 0.85rem; }
    .eg-hero .eg-year { font-size: 0.8rem; text-transform: uppercase; letter-spacing: 1.5px; }
    .eg-hero .eg-state { font-size: 1.8rem; font-weight: 800; line-height: 1.25; }
    .eg-track { flex-basis: 100%; height: 5px; border-radius: 3px; background: rgba(255,255,255,0.25); }
    .eg-track div { height: 100%; border-radius: 3px; background: #ffffff; }
    .eg-title { font-weight: 700; font-size: 1rem; color: #1b4332; margin: 0; }
    .eg-note { font-size: 0.82rem; color: #4b5563; line-height: 1.4; margin: 0; }
    .eg-panel {
        background: #ffffff; border-radius: 10px; padding: 10px 16px;
        box-shadow: 0 1px 4px rgba(0,0,0,0.08); border-left: 5px solid #2d6a4f;
        font-size: 0.9rem; line-height: 1.5;
    }
    .eg-panel ul { margin: 4px 0 0; padding-left: 18px; }
    .eg-panel li { margin: 0; font-size: 0.9rem; }
    .eg-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
    .eg-card {
        background: #ffffff; border-radius: 10px; padding: 8px 12px 10px;
        box-shadow: 0 1px 4px rgba(0,0,0,0.07);
    }
    .eg-card .eg-label { font-size: 0.8rem; font-weight: 600; color: #374151; }
    .eg-card .eg-value { font-size: 1.15rem; font-weight: 800; color: #1f2937; }
    .eg-badge {
        font-size: 0.72rem; font-weight: 700; padding: 1px 6px;
        border-radius: 4px; margin-left: 6px; white-space: nowrap;
    }
    .eg-bar {
        position: relative; background: #e5e7eb; border-radius: 4px;
        height: 7px; margin-top: 4px;
    }
    .eg-bar div { height: 100%; border-radius: 4px; }
    .eg-bar span {
        position: absolute; top: -3px; width: 2px; height: 13px; background: #1f2937;
    }
    .eg-pick { border-radius: 12px; padding: 12px 18px; font-size: 0.86rem;
               color: #374151; line-height: 1.5; }
    .eg-intro_history { min-height: 134px; }  /* lines up the two buttons */
    .eg-pick .eg-name { font-weight: 700; font-size: 1.02rem; }
    .eg-selected {
        float: right; color: #ffffff; font-size: 0.72rem; font-weight: 700;
        padding: 2px 9px; border-radius: 10px;
    }
    .eg-score { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
    .eg-score td, .eg-score th {
        padding: 5px 4px; border: none; border-bottom: 1px solid #e5e7eb; text-align: left;
    }
    .eg-score .eg-num { text-align: right; white-space: nowrap; font-weight: 600; }

    @media (max-width: 640px) {
        .block-container { padding: 3.9rem 1rem 2rem !important; }
        .eg-hero { padding: 12px 16px; }
        .eg-hero .eg-state { font-size: 1.5rem; }
        .eg-grid { grid-template-columns: repeat(2, 1fr); }
        .eg-grid.eg-three { grid-template-columns: repeat(3, 1fr); }
        .eg-three .eg-card { padding: 8px 8px 10px; }
        .eg-badge { margin-left: 2px; padding: 1px 4px; }
        /* Too close together to read here; the list below the chart gives the years. */
        .js-plotly-plot .textpoint { display: none; }
    }
    </style>
    """, unsafe_allow_html=True)


# ── Session state ─────────────────────────────────────────────────────────────

def _init_state() -> None:
    defaults = {
        "game":            None,
        "phase":           "intro",
        "submenu":         None,
        "log":             [],   # full messages of the last completed year
        "prev":            {},
        "undo_stack":      [],   # one snapshot per completed year
        "undos_remaining": None,
        "metric_history":  [],   # list of {"year": int, attr: float, "action": str, ...}
        "replay_rng":      None,
        "scroll_top":      0,    # goes up by one each time the page should scroll up
        "scrolled":        0,
        "celebrated":      False,
        "intro_history":   "short",   # "long" | "short"
        "intro_difficulty": "easy",   # "easy" | "hard"
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

_init_state()
_inject_css()

game: EcosystemAdventure | None = st.session_state.game


# ── Core helpers ──────────────────────────────────────────────────────────────

def _save_prev(g: EcosystemAdventure) -> None:
    """Remember g's metrics as the baseline for the change badges."""
    st.session_state.prev = {attr: getattr(g, attr) for attr in HISTORY_TRACK}


def _delta(attr: str) -> float | None:
    prev = st.session_state.prev.get(attr)
    if prev is None:
        return None
    return getattr(st.session_state.game, attr) - prev


def _record_metrics(action: str = "", icon: str = "", cost: int = 0,
                    headlines: list[str] | None = None) -> None:
    """Add a row: the state at the start of this year and what led to it."""
    g = st.session_state.game
    row: dict = {"year": g.year}
    for attr in HISTORY_TRACK:
        row[attr] = getattr(g, attr)
    row.update(
        state=g.current_state.value,
        weeds=len(g.invasive_species),
        budget=g.budget if g.hard_mode else None,
        action=action, icon=icon, cost=cost, headlines=headlines or [],
    )
    st.session_state.metric_history.append(row)


def _flush() -> list[str]:
    msgs = [m for m in game.messages if m.strip()]
    game.messages.clear()
    return msgs


def _scroll_up() -> None:
    """Ask for the top of the page to be shown on the next run."""
    st.session_state.scroll_top += 1


def _apply_scroll() -> None:
    if st.session_state.scroll_top == st.session_state.scrolled:
        return
    st.session_state.scrolled = st.session_state.scroll_top
    # The page is still filling in when this runs, so repeat it briefly.
    st.html(
        f"<script>(() => {{ /* {st.session_state.scroll_top} */"
        "const up = () => document.querySelector('[data-testid=\"stMain\"]')?.scrollTo(0, 0);"
        "up(); [60, 200, 400].forEach(ms => setTimeout(up, ms)); })();</script>",
        unsafe_allow_javascript=True,
    )


def _run(action_fn, *args, icon: str = "", **kwargs) -> None:
    """Take an action and, if it happened, simulate the year."""
    ss = st.session_state
    snapshot = {"game": copy.deepcopy(game), "prev": dict(ss.prev), "log": list(ss.log)}
    # After an undo, replay the same luck so that undo lets a player try a
    # different decision but not re-roll the same one.
    if ss.replay_rng is not None:
        random.setstate(ss.replay_rng)
    snapshot["rng"] = random.getstate()

    game.begin_turn()
    action_fn(*args, **kwargs)
    if game.action_refused:
        # Nothing happened, so the year, the undo stack and the log stay as they were.
        st.error(_md("\n\n".join(_flush())))
        return
    done = game.action_log[-1]

    ss.replay_rng = None
    ss.undo_stack.append(snapshot)
    _save_prev(snapshot["game"])  # last year's values, so the badges show real change
    if not game.game_over:
        game.simulate_year()
        game._check_end_conditions()
    ss.log = _flush()
    ss.submenu = None
    _record_metrics(done["action"], icon, done["cost"], list(game.headlines))
    ss.phase = "gameover" if game.game_over else "main"
    _scroll_up()
    st.rerun()


# ── Text and HTML building blocks ─────────────────────────────────────────────

def _md(text: str) -> str:
    """Escape prices so Streamlit does not read them as LaTeX."""
    return text.replace("$", "\\$")


def _esc(text: str) -> str:
    """Escape text for use inside an HTML block."""
    return html.escape(text.strip()).replace("$", "&#36;").replace("\n", "<br>")


def _html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


def _title(text: str) -> None:
    _html(f"<div class='eg-title'>{text}</div>")


def _bullets(lines: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{_esc(line)}</li>" for line in lines) + "</ul>"


def _bar(pct: float, colour: str, goal: float | None = None) -> str:
    pct = max(0.0, min(100.0, pct))
    tick = f"<span style='left:{goal}%;'></span>" if goal is not None else ""
    return (f"<div class='eg-bar'><div style='background:{colour};width:{pct:.1f}%;'>"
            f"</div>{tick}</div>")


def _bar_colour_for(attr: str, val: float) -> str:
    if attr == "shrub_density":
        return OK if val < 30 else WARN if val <= 60 else BAD
    if attr == "grass_cover":
        return OK if val > 60 else WARN if val >= 40 else BAD
    if attr == "grass_diversity":
        return BAD if val < 30 else OK
    if attr in ("grass_biomass", "grazing_pressure"):
        return NEUTRAL
    return BAD if val < 25 else WARN if val < 50 else OK


def _delta_badge(d: float | None, better: int) -> str:
    """Change since last year. `better` is 1, -1, or 0 if neither way is good."""
    if d is None:
        return ""
    if abs(d) < 0.05:
        colour, bg, text = "#4b5563", "#f0f1f3", "0.0"
    else:
        text = f"{'▲' if d > 0 else '▼'}&nbsp;{abs(d):.1f}"
        if better == 0:
            colour, bg = "#4b5563", "#f0f1f3"
        elif d * better > 0:
            colour, bg = "#166534", "#dcfce7"
        else:
            colour, bg = "#991b1b", "#fee2e2"
    return f"<span class='eg-badge' style='color:{colour};background:{bg};'>{text}</span>"


GOAL_MARKS = {"grass_cover": 60, "shrub_density": 30}


def _card(label: str, attr: str, icon: str, better: int) -> str:
    val = getattr(st.session_state.game, attr)
    col = _bar_colour_for(attr, val)
    return (
        f"<div class='eg-card' title='{_esc(METRIC_HELP[attr])}' "
        f"style='border-left:4px solid {col};'>"
        f"<div class='eg-label'>{icon}&nbsp;{label}</div>"
        f"<div class='eg-value'>{val:.0f}%{_delta_badge(_delta(attr), better)}</div>"
        f"{_bar(val, col, GOAL_MARKS.get(attr))}</div>"
    )


def _hero_header() -> None:
    g   = st.session_state.game
    th  = STATE_THEME[g.current_state]
    hist_tag = "🌍 Long history" if g._long_history else "🦘 Short history"
    since  = g.years_since_fire
    status = [f"🔥 {since} yr{'' if since == 1 else 's'} since fire"]
    if g.hard_mode:
        status.append(f"💰 &#36;{g.budget} (+&#36;{g.ANNUAL_BUDGET} a year)")
    if g.invasive_species:
        n = len(g.invasive_species)
        status.append(f"🚨 {n} weed{'s' if n > 1 else ''}")

    def goal(name: str, value: float, met: bool, side: str, level: int) -> str:
        # Near the goal, a rounded number could seem to contradict the tick.
        digits = 1 if abs(value - level) < 1 else 0
        return f"{'✅' if met else '⬜'} {name} {value:.{digits}f}% (goal: {side} {level})"

    _html(
        f"<div class='eg-hero' style='background:linear-gradient(135deg,{th['bg']},{th['mid']});'>"
        f"<div><div class='eg-year'>Year {g.year} of {g.GAME_LENGTH} &nbsp;·&nbsp; {hist_tag}</div>"
        f"<div class='eg-state'>{th['emoji']} {th['label']}</div></div>"
        f"<div class='eg-small'>"
        f"{goal('Grass', g.grass_cover, g.grass_cover > 60, 'above', 60)}<br>"
        f"{goal('Shrubs', g.shrub_density, g.shrub_density < 30, 'below', 30)}</div>"
        f"<div class='eg-small'>{' &nbsp; '.join(status)}</div>"
        f"<div class='eg-track'><div style='width:{100 * g.year / g.GAME_LENGTH:.0f}%;'></div></div>"
        f"</div>"
    )


# ── Status panel ──────────────────────────────────────────────────────────────

def _render_cards() -> None:
    main = "".join(_card(*row) for row in METRIC_DEFS)
    parts = "".join(
        _card(label, attr, icon, 1) for label, attr, icon in SUB_FN_DEFS
    )
    _html(f"<div class='eg-grid'>{main}</div>"
          f"<div class='eg-note' style='margin:8px 0 4px;'>Ecosystem function is made of:</div>"
          f"<div class='eg-grid eg-three'>{parts}</div>")


def _render_weeds() -> None:
    if not game.invasive_species:
        return
    weeds = " &nbsp; ".join(
        f"<strong>{_esc(sp.name)}</strong> (impact {int(sp.strength * 100)}%)"
        for sp in game.invasive_species
    )
    _html(f"<div class='eg-panel' style='border-color:{BAD};'>🚨 Weeds present: {weeds}</div>")


def _render_status() -> None:
    _render_weeds()
    _render_cards()

    with st.expander("❓ What do these measures mean?"):
        names = {attr: label for label, attr, *_ in METRIC_DEFS + SUB_FN_DEFS}
        st.markdown("\n".join(
            f"- **{names[attr]}**: {text}" for attr, text in METRIC_HELP.items()
        ))
        st.markdown("The mark on the grass cover and shrub bars is the level needed for grassland. "
                    f"{KEEPS_STATE} Badges show the change since last year.")

    if game.history:
        with st.expander("📜 State changes so far"):
            for h in game.history:
                st.markdown(h)


def _render_hints() -> None:
    """Field observations, in easy mode only."""
    hints = [] if game.hard_mode else game._diagnostic_hints()
    if hints:
        _html(f"<div class='eg-panel' style='border-color:#1f5fbf;'>"
              f"<strong>🔬 Field observations</strong>{_bullets(hints)}</div>")


# ── Year summary ──────────────────────────────────────────────────────────────

def _render_headlines() -> None:
    """Short account of the last completed year, with the detail folded away."""
    row = st.session_state.metric_history[-1]
    if not row["headlines"]:
        return
    span = f"Year {row['year'] - 1} → {row['year']}"
    _html(f"<div class='eg-panel'><strong>📋 {span}: what happened</strong>"
          f"{_bullets(row['headlines'])}</div>")
    with st.expander("Full field notes"):
        _html("<div style='font-size:0.85rem;line-height:1.6;'>"
              + "<br>".join(_esc(m) for m in st.session_state.log) + "</div>")


# ── Charts ────────────────────────────────────────────────────────────────────

_CHART_CFG = {"displayModeBar": False, "responsive": True}
_INK = "#1f2937"


def _axis(**extra) -> dict:
    return dict(
        gridcolor="#e9ecef", linecolor="#9ca3af", zeroline=False, fixedrange=True,
        tickfont=dict(size=12, color=_INK), title_font=dict(size=12, color=_INK),
        **extra,
    )


def _line_chart(series: list[tuple], limits: list[tuple], height: int,
                key: str, alt: str, actions: bool = False) -> None:
    """Draw the yearly record. `limits` holds (level, colour, label) lines."""
    rows  = st.session_state.metric_history
    years = [row["year"] for row in rows]
    fig   = go.Figure()

    for level, colour, label in limits:
        fig.add_hline(y=level, line_dash="dot", line_color=colour, line_width=1.5)
        # Outside the plot, so the label never covers the data.
        fig.add_annotation(
            x=1.01, xref="paper", xanchor="left", y=level, text=label, showarrow=False,
            align="left", font=dict(size=11, color=_INK),
        )
    for attr, name, colour, dash, symbol in series:
        fig.add_trace(go.Scatter(
            x=years, y=[row[attr] for row in rows], name=name,
            mode="lines+markers",
            line=dict(color=colour, width=2.5, dash=dash),
            marker=dict(size=6, color=colour, symbol=symbol),
            hovertemplate=f"<b>{name}</b>: %{{y:.1f}}%<extra></extra>",
        ))
    marked = [row for row in rows if row["icon"]] if actions else []
    if marked:
        # An action is taken in the year before its result. Two rows keep the icons apart.
        fig.add_trace(go.Scatter(
            x=[row["year"] - 1 for row in marked], y=[106 if row["year"] % 2 else 115 for row in marked],
            text=[row["icon"] for row in marked], mode="text",
            textfont=dict(size=12), showlegend=False, cliponaxis=False,
            customdata=[row["action"] for row in marked],
            hovertemplate="<b>You chose</b>: %{customdata}<extra></extra>",
        ))

    fig.update_layout(
        height=height,
        margin=dict(l=8, r=74, t=8, b=8),
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
        font=dict(family="Inter, sans-serif", size=12, color=_INK),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0,
                    font=dict(size=12, color=_INK)),
        hovermode="x unified",
        hoverlabel=dict(bgcolor="#ffffff", bordercolor="#9ca3af",
                        font=dict(size=12, color=_INK)),
        xaxis=_axis(title="Year", range=[0.5, EcosystemAdventure.GAME_LENGTH + 0.5],
                    tickvals=[1, 5, 10, 15, 20, 25, 30], automargin=True),
        yaxis=_axis(range=[0, 121 if marked else 102], tickvals=[0, 20, 40, 60, 80, 100],
                    ticksuffix="%", automargin=True),
    )
    st.plotly_chart(fig, width="stretch", theme=None, config=_CHART_CFG, key=key, alt=alt)

    if marked:
        entries = []
        for icon, name in ACTION_ICONS.items():
            done = [str(row["year"] - 1) for row in marked if row["icon"] == icon]
            if done:
                entries.append(f"{icon}&nbsp;{name} (year{'s' if len(done) > 1 else ''} "
                               f"{', '.join(done)})")
        _html(f"<div class='eg-note'>Your actions: {' &nbsp; '.join(entries)}</div>")


def _trajectory_chart(height: int) -> None:
    _line_chart(
        CHART_SERIES,
        [(60, "#0a8f62", "Grassland:<br>grass > 60"),
         (30, "#a3264f", "and<br>shrubs < 30")],
        height, "trajectory",
        "Line chart of grass cover, shrubs, diversity and ecosystem function by year",
        actions=True,
    )


# ── Action panel ──────────────────────────────────────────────────────────────

def _btn(label: str, key: str, disabled: bool = False, help: str | None = None) -> bool:
    return st.button(_md(label), key=key, width="stretch", disabled=disabled, help=help,
                     wrap=True)


def _note(text: str) -> None:
    _html(f"<div class='eg-note' style='margin:-4px 4px 4px;'>{_esc(text)}</div>")


def _can_pay(cost: int) -> bool:
    return not game.hard_mode or cost <= game.budget


def _priced(label: str, cost: int) -> str:
    """Button text with the price, or with what is missing if it is unaffordable."""
    if not game.hard_mode or not cost:
        return label
    if _can_pay(cost):
        return f"{label} · ${cost}"
    return f"{label} · needs ${cost}, you have ${game.budget}"


def _render_undo_button() -> None:
    ss        = st.session_state
    remaining = ss.undos_remaining
    can_undo  = bool(ss.undo_stack) and (remaining is None or remaining > 0)

    if remaining is None:
        label = "↩️ Undo last year"
    elif remaining > 0:
        label = f"↩️ Undo last year ({remaining} left)"
    else:
        label = "↩️ Undo (none left)"

    if _btn(label, "undo", disabled=not can_undo,
            help="Go back to try a different decision. The same decision gives the same result."):
        snapshot = ss.undo_stack.pop()
        if ss.phase == "gameover":
            _scroll_up()
        ss.celebrated = False
        ss.game       = snapshot["game"]
        ss.prev       = snapshot["prev"]
        ss.log        = snapshot["log"]
        ss.replay_rng = snapshot["rng"]
        ss.metric_history.pop()
        if remaining is not None:
            ss.undos_remaining = remaining - 1
        ss.submenu = None
        ss.phase   = "main"
        st.rerun()


CULTURAL_EFFECT = ("Modelled as cooler and patchier: less grass burnt, and more diversity where "
                   "the site is in fair condition.")


def _render_cultural_burn_button() -> None:
    needed = game.CULTURAL_YEARS_NEEDED

    if game._cultural_burn_ready:
        cost   = game.CULTURAL_BURN_COST
        reason = game.cultural_burn_block_reason()
        if _btn(_priced("🌀 Invite the Traditional Owner team to burn", cost), "cburn",
                disabled=bool(reason) or not _can_pay(cost)):
            _run(game.conduct_cultural_burn, icon="🌀")
        _note(f"The team advises waiting. {reason}" if reason else CULTURAL_EFFECT)
        return

    cost = game.CULTURAL_INVEST_COST
    years = game.cultural_burn_years
    label = f"🤝 Support a Traditional Owner-led fire program ({years}/{needed} years)"
    if _btn(_priced(label, cost), "cburn_invest", disabled=not _can_pay(cost)):
        _run(game.invest_cultural_burning, icon="🤝")
    price = f" at ${game.CULTURAL_BURN_COST} each" if game.hard_mode else ""
    _note(f"After {needed} years of support, the team can lead burns{price}. {CULTURAL_EFFECT}")
    if years:
        left = needed - years
        _note(f"{'●' * years}{'○' * left} {left} more year{'s' if left > 1 else ''} "
              f"of support before the team can begin burning.")


def _open_menu(name: str) -> None:
    st.session_state.submenu = name
    st.rerun()


def _render_main_menu() -> None:
    _title("Choose one action for this year")

    if _btn(_priced("🔥 Prescribed burn", game.BURN_COST), "burn",
            disabled=not _can_pay(game.BURN_COST)):
        _run(game.conduct_prescribed_burn, icon="🔥")
    _note("Needs grass fuel. Kills small shrubs and thatch; large shrubs resprout.")

    _render_cultural_burn_button()

    if _btn(f"🐄 Adjust grazing (now {game.grazing_pressure:.0f}%)", "grazing"):
        _open_menu("grazing")

    no_shrubs = game.shrub_density < 1
    if _btn("🪓 Remove shrubs" + (" (none left)" if no_shrubs else ""), "shrubs",
            disabled=no_shrubs):
        _open_menu("shrubs")

    if _btn("🌱 Reseed native grasses", "reseed"):
        _open_menu("reseed")

    no_weeds = not game.invasive_species
    if _btn("🚫 Manage weeds" + (" (none present)" if no_weeds else ""), "invasive",
            disabled=no_weeds):
        _open_menu("invasive")

    if _btn("👀 Rest and monitor", "nothing",
            help="No intervention and no cost. The year goes by."):
        _run(game.do_nothing)

    _render_undo_button()


def _back_btn(target: str | None = None) -> None:
    if _btn("← Back", "back"):
        st.session_state.submenu = target
        st.rerun()


def _option_button(opt: Option, key: str, unsuitable: str = "") -> bool:
    """One menu entry from the engine: button, then its one-line effect."""
    clicked = _btn(_priced(opt.label, opt.cost), key,
                   disabled=bool(unsuitable) or not _can_pay(opt.cost))
    _note(unsuitable or opt.note)
    return clicked


def _render_options(title: str, options: list[Option], prefix: str, icon: str, action) -> None:
    _title(title)
    for opt in options:
        if _option_button(opt, f"{prefix}{opt.choice}"):
            _run(action, choice=opt.choice, icon=icon)
    _back_btn()


def _render_grazing_menu() -> None:
    _render_options(f"🐄 Adjust grazing (now {game.grazing_pressure:.0f}%)",
                    game.GRAZING_OPTIONS, "g", "🐄", game.adjust_grazing)


def _render_shrubs_menu() -> None:
    _render_options("🪓 Remove shrubs", game.SHRUB_OPTIONS, "s", "🪓", game.remove_shrubs)


def _render_reseed_menu() -> None:
    _render_options("🌱 Reseed native grasses", game.RESEED_OPTIONS, "r", "🌱",
                    game.reseed_grasses)


def _render_invasive_menu() -> None:
    _title("🚫 Manage weeds")
    grazable = any(sp.effect in GRAZABLE_INVASIVE_EFFECTS for sp in game.invasive_species)
    for opt in game.INVASIVE_OPTIONS:
        unsuitable = ("Goats and sheep will not control the weeds present."
                      if opt.choice == 4 and not grazable else "")
        if _option_button(opt, f"i{opt.choice}", unsuitable):
            if opt.choice == 1:
                _open_menu("inv_target")
            _run(game.manage_invasive_species, choice=opt.choice, icon="🚫")
    _back_btn()


def _render_inv_target_menu() -> None:
    _title("🚫 Which weed?")
    for i, sp in enumerate(game.invasive_species, 1):
        if _btn(f"{sp.name} (impact {int(sp.strength * 100)}%)", f"t{i}"):
            _run(game.manage_invasive_species, choice=1, target_idx=i, icon="🚫")
    _back_btn(target="invasive")


SUBMENU_RENDERERS = {
    "grazing":    _render_grazing_menu,
    "shrubs":     _render_shrubs_menu,
    "reseed":     _render_reseed_menu,
    "invasive":   _render_invasive_menu,
    "inv_target": _render_inv_target_menu,
}


# ── Pages ─────────────────────────────────────────────────────────────────────

def _choice_card(setting: str, value: str, colour: str, tint: str,
                 name: str, body: str, short: str) -> None:
    """A card with its own select button; the chosen one is clearly marked."""
    chosen = st.session_state[setting] == value
    border = f"3px solid {colour}" if chosen else "2px solid #d1d5db"
    badge  = (f"<span class='eg-selected' style='background:{colour};'>✓ SELECTED</span>"
              if chosen else "")
    _html(
        f"<div class='eg-pick eg-{setting}' style='background:{tint if chosen else '#ffffff'};border:{border};'>"
        f"{badge}<div class='eg-name' style='color:{colour};'>{name}</div>{body}</div>"
    )
    if st.button(f"✓ {short} selected" if chosen else f"Select {short} →",
                 key=f"sel_{value}", width="stretch",
                 type="primary" if chosen else "secondary"):
        st.session_state[setting] = value
        st.rerun()


def _page_intro() -> None:
    length = EcosystemAdventure.GAME_LENGTH
    _html(
        "<div style='text-align:center;'>"
        "<div style='font-size:2rem;font-weight:800;color:#1b4332;line-height:1.2;'>"
        "🌿 Ecosystem Manager</div>"
        "<div style='max-width:820px;margin:4px auto 0;color:#374151;line-height:1.5;'>"
        "Shrubs have taken over your degraded grassland. Bring back a healthy grassland and "
        f"keep it until <strong>year {length}</strong>. You choose one action a year, "
        f"{length - 1} in all."
        "</div></div>"
    )

    _title("1. Choose the land's evolutionary grazing history")
    left, right = st.columns(2)
    with left:
        _choice_card(
            "intro_history", "short", "#7c1c1c", "#fdeeee",
            "🦘 Short history",
            "<em>Australia · New Zealand · North American Great Basin</em><br>"
            "No hard-hoofed livestock until recently, though Australia's grasses evolved with "
            "kangaroos. Removing livestock is not enough to reverse damage: "
            "it takes active restoration. Higher weed risk.",
            "Short history",
        )
    with right:
        _choice_card(
            "intro_history", "long", "#1b4332", "#e8f5ee",
            "🌍 Long history",
            "<em>Eurasian steppe · North American Great Plains</em><br>"
            "Grasses evolved with large hoofed grazers. Light to moderate grazing can lift "
            "diversity. Moderate overgrazing reverses if land is rested early and burnt "
            "regularly. Lower weed risk.",
            "Long history",
        )

    _title("2. Choose the difficulty")
    left, right = st.columns(2)
    with left:
        _choice_card(
            "intro_difficulty", "easy", "#15693a", "#e8f5ee", "🟢 Easy",
            "Field observations to guide you. No budget. Unlimited undo.", "Easy",
        )
    with right:
        _choice_card(
            "intro_difficulty", "hard", "#92400e", "#fef3c7", "🔴 Hard",
            f"No hints. Start with &#36;{EcosystemAdventure.STARTING_BUDGET}, then "
            f"&#36;{EcosystemAdventure.ANNUAL_BUDGET} a year. Only 3 undos. "
            "Much tougher on short-history land.", "Hard",
        )

    if st.button("🌱 Start Game", key="start", type="primary", width="stretch"):
        g = EcosystemAdventure()
        g.headless        = True
        g.hard_mode       = st.session_state.intro_difficulty == "hard"
        g.grazing_history = st.session_state.intro_history
        st.session_state.game            = g
        st.session_state.phase           = "main"
        st.session_state.undos_remaining = 3 if g.hard_mode else None
        _record_metrics()  # the starting state
        _scroll_up()
        st.rerun()

    years = EcosystemAdventure.CULTURAL_YEARS_NEEDED
    _html(
        "<div class='eg-note' style='text-align:center;'>"
        f"🤝 You can also support a Traditional Owner-led fire program. It takes {years} years of "
        "support to establish, and its team then decides when the land is ready to burn.<br>"
        "🌧️ Rainfall matters too: this site is moderately wet, and in dry country recovery is "
        "slower and light grazing helps less.<br>"
        "Grazing histories after Cingolani, Noy-Meir &amp; Díaz (2005).</div>"
    )


def _page_main() -> None:
    _hero_header()
    _render_headlines()

    # Actions come first so that a phone, which stacks columns, shows them
    # before the cards.
    left, right = st.columns([2, 3], gap="medium")
    with left:
        SUBMENU_RENDERERS.get(st.session_state.submenu, _render_main_menu)()
    with right:
        _render_hints()
        if len(st.session_state.metric_history) >= 2:
            _trajectory_chart(270)
        _render_status()


def _whole_points(points: list[float]) -> list[int]:
    """Round each value up or down so that together they add up to the whole-number total."""
    whole = [math.floor(p) for p in points]
    spare = math.floor(sum(points) + 1e-9) - sum(whole)
    by_fraction = sorted(range(len(points)), key=lambda i: whole[i] - points[i])
    for i in by_fraction[:spare]:
        whole[i] += 1
    return whole


def _score_table() -> None:
    rows      = game.score_breakdown()
    score     = game._compute_score()
    collapsed = game.ecosystem_function <= 0
    if collapsed:
        # The engine's balancing row only brings the total to zero; say so in words.
        rows = [row for row in rows if row[0] != "Ecosystem collapse"]
    shown = _whole_points([points for _, points, _ in rows])
    total = sum(shown)
    if collapsed:
        note = "An ecosystem that collapses scores 0."
    elif total < 0:
        note = "The score cannot fall below 0."
    elif total > 200:
        note = f"These add up to {total}. Points above 200 are not counted."
    else:
        note = "Points above 200 are not counted."
    body = "".join(
        f"<tr><td>{_esc(label)}</td><td class='eg-num'>"
        f"{points}{f' / {most:.0f}' if most else ''}</td></tr>"
        for (label, _, most), points in zip(rows, shown) if most or points
    )
    _html(
        "<div class='eg-panel'><table class='eg-score'>"
        "<tr><th>Your score</th><th class='eg-num'>Points</th></tr>"
        f"{body}<tr><td><strong>Total</strong></td>"
        f"<td class='eg-num'><strong>{score} / 200</strong></td></tr></table>"
        f"<div class='eg-note' style='margin-top:6px;'>{note}</div></div>"
    )


def _run_csv() -> bytes:
    """The whole run as a table: each row is a year and the action that led to it."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["grazing_history", "difficulty", "year", "action_in_previous_year",
                     "cost", "state", *HISTORY_TRACK, "weeds", "budget", "what_happened"])
    for row in st.session_state.metric_history:
        writer.writerow([
            game.grazing_history, "hard" if game.hard_mode else "easy",
            row["year"], row["action"], row["cost"], row["state"],
            *(f"{row[attr]:.1f}" for attr in HISTORY_TRACK),
            row["weeds"], "" if row["budget"] is None else row["budget"],
            " | ".join(row["headlines"]),
        ])
    # The byte-order mark makes Excel read the symbols correctly.
    return out.getvalue().encode("utf-8-sig")


def _page_gameover() -> None:
    ss     = st.session_state
    th     = STATE_THEME[game.current_state]
    score  = game._compute_score()
    result = game.outcome()
    rating = "" if result["collapsed"] else _esc(game._rating(score))

    healthy = result["success"] and score >= 100  # grass on poor land is no party
    if healthy and not ss.celebrated:
        ss.celebrated = True
        st.balloons()

    goals_met = game.grass_cover > 60 and game.shrub_density < 30
    keeps = (f"<br>{KEEPS_STATE} Yours ends with grass at {game.grass_cover:.1f}% and shrubs at "
             f"{game.shrub_density:.1f}%." if result["success"] and not goals_met else "")
    icon = "🎉" if healthy else "🥀" if result["collapsed"] else th["emoji"]
    _html(
        f"<div class='eg-hero' style='background:linear-gradient(135deg,{th['bg']},{th['mid']});"
        f"padding:20px 28px;'><div style='flex:1 1 320px;'>"
        f"<div class='eg-year'>Year {game.year} of {game.GAME_LENGTH} &nbsp;·&nbsp; "
        f"Final state: {th['label']}</div>"
        f"<div class='eg-state'>{icon} {_esc(result['title'])}</div>"
        f"<div class='eg-small'>{_esc(result['detail'])}{keeps}</div></div>"
        f"<div><div class='eg-state'>{score} / 200</div>"
        f"<div class='eg-small'>{rating}</div></div></div>"
    )

    left, right = st.columns([2, 3], gap="medium")
    with left:
        _html(f"<div class='eg-panel'><strong>🔎 Looking back at your run</strong>"
              f"{_bullets(game.debrief())}</div>")
        _score_table()
    with right:
        _title(f"Your {game.GAME_LENGTH} years" if game.year >= game.GAME_LENGTH else "Your run")
        _trajectory_chart(330)
        _title("What ecosystem function was made of")
        _line_chart(
            SUB_FN_SERIES, [(25, "#6b7280", "Below 25:<br>score<br>penalty")],
            230, "functions", "Line chart of productivity, soil and hydrology by year",
        )

    other = "short" if game._long_history else "long"
    _html(
        "<div class='eg-panel' style='border-color:#1f5fbf;'><strong>💬 Discuss</strong><ol "
        "style='margin:4px 0 0;padding-left:20px;'>"
        "<li>Which feedback loop held your land in its state, and in which years can you see it "
        "on the chart?</li>"
        "<li>Which one decision mattered most? What is your evidence?</li>"
        f"<li>What would you do differently on land with a {other} grazing history?</li>"
        "</ol></div>"
    )

    _render_headlines()
    with st.expander("Final measures"):
        _render_cards()
    with st.expander("Year-by-year record"):
        st.dataframe(
            [{"Year": row["year"], "Action the year before": row["action"] or "(start)",
              "State": row["state"].capitalize(),
              **{label: round(row[attr], 1) for label, attr, *_ in METRIC_DEFS + SUB_FN_DEFS}}
             for row in ss.metric_history],
            hide_index=True, width="stretch",
        )

    st.download_button(
        "⬇️ Download this run (CSV)", _run_csv(), file_name="ecosystem_run.csv",
        mime="text/csv", key="download", on_click="ignore", width="stretch",
    )
    _render_undo_button()
    if st.button("🌱 Play Again", key="again", type="primary", width="stretch"):
        nonce = ss.scroll_top
        for key in list(ss.keys()):
            del ss[key]
        ss.scroll_top, ss.scrolled = nonce + 1, nonce
        st.rerun()


# ── Router ─────────────────────────────────────────────────────────────────────

phase = st.session_state.phase

if phase == "intro":
    _page_intro()
elif phase == "main":
    _page_main()
elif phase == "gameover":
    _page_gameover()
else:
    st.session_state.phase = "intro"
    st.rerun()

_apply_scroll()
