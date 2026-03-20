"""
UI Components Module - Reusable Dash UI components
"""
from dash import html, dcc, dash_table as dt
import dash_bootstrap_components as dbc
import plotly.graph_objects as go

# Color constants (matching app.py)
GREEN_PRIMARY = "#008200"
GREEN_SECONDARY = "#339b33"
GREEN_200 = "#BBF7D0"

# Frame system constants
FRAME_MAX_WIDTH = 1360
FRAME_PAD_X = 42

FRAME_STYLE = {
    "maxWidth": f"{FRAME_MAX_WIDTH}px",
    "margin": "0 auto",
    "padding": f"0 {FRAME_PAD_X}px",
    "borderLeft": "0px solid transparent",
    "borderRight": "0px solid transparent",
    "boxSizing": "border-box",
}

def frame_div(*, children, style=None, id=None):
    """Helper function to create a frame div with consistent styling"""
    base = dict(FRAME_STYLE)
    if style:
        base.update(style)
    kwargs = {"style": base, "children": children}
    if id is not None:
        kwargs["id"] = id
    return html.Div(**kwargs)

# Info modal styles
def _overlay_style(is_open):
    return {
        "position": "fixed",
        "top": "0",
        "left": "0",
        "right": "0",
        "bottom": "0",
        "background": "rgba(0,0,0,0.5)" if is_open else "rgba(0,0,0,0)",
        "zIndex": 10000,
        "display": "flex" if is_open else "none",
        "alignItems": "center",
        "justifyContent": "center",
        "transition": "background 0.2s ease",
    }

_MODAL_PANEL_STYLE = {
    "background": "#ffffff",
    "borderRadius": "16px",
    "width": "90%",
    "maxWidth": "800px",
    "maxHeight": "85vh",
    "overflow": "hidden",
    "boxShadow": "0 8px 32px rgba(0,0,0,0.2)",
}

_MODAL_HEADER_STYLE = {
    "display": "flex",
    "justifyContent": "space-between",
    "alignItems": "center",
    "padding": "20px 24px",
    "borderBottom": "1px solid rgba(0,0,0,0.1)",
}

_MODAL_TABS_STYLE = {
    "display": "flex",
    "gap": "8px",
}

_TAB_BTN_BASE = {
    "background": "transparent",
    "border": "none",
    "borderBottom": "3px solid transparent",
    "padding": "8px 16px",
    "fontSize": "16px",
    "fontWeight": "700",
    "color": "#111827",
    "cursor": "pointer",
    "transition": "all 0.2s ease",
}

_MODAL_BODY_STYLE = {
    "padding": "24px",
    "overflowY": "auto",
    "maxHeight": "calc(85vh - 80px)",
}

_READMORE_STYLE = {
    "background": GREEN_PRIMARY,
    "color": "white",
    "border": "none",
    "borderRadius": "8px",
    "padding": "8px 16px",
    "fontSize": "14px",
    "fontWeight": "700",
    "cursor": "pointer",
    "marginTop": "4px",
}

_LABEL_UNIFORM = {
    "fontWeight": 600,
    "fontSize": "12px",
    "color": "#0a0a0a",
    "marginTop": "6px",
}

def create_layout(ASSETS, WHITE_BG, INK, GREEN_PRIMARY, GREEN_SECONDARY, GREEN_200,
                  _nat_access, _nat_noaccess, _tl_access_pct, _nat_fac,
                  _country_name, admin1, world_fig, choropleth_fig, province_summary, choropleth_gdf,
                  country_options, default_country,
                  initial_home_search_options=None):
    """Create the main app layout. initial_home_search_options: list of {label, value} for home search dropdown (all countries)."""
    
    # Masthead
    masthead = frame_div(
        style={"position": "fixed", "top": "0", "left": "0", "right": "0", "height": "64px",
               "zIndex": 9999, "display": "flex", "alignItems": "center", "gap": "12px",
               "background": WHITE_BG, "borderBottom": "1px solid rgba(0,0,0,.08)",
               "maxWidth": "100%", "padding": "0 16px"},
        children=[
            html.Button("☰", id="menu-btn", title="Menu",
                       style={"fontSize": "22px", "lineHeight": "1", "border": "none",
                              "background": "transparent", "cursor": "pointer", "color": INK}),
            html.Img(src=ASSETS["pisa_logo"], alt="PISA", style={"height": "28px"}),
            html.Span(id="mast-title", children="",
                     style={"fontWeight": 700, "letterSpacing": "0.2px", "color": INK, "marginLeft": "6px"}),
            html.Div(style={"flex": "1"}),
            # Country dropdown: hidden on #home (neutral); shown on #country/#province via callback
            html.Div(
                id="country-dropdown-wrap",
                style={"display": "none", "alignItems": "center", "gap": "8px", "minWidth": "240px"},
                children=[
                    html.Span("Country", style={"fontSize": "12px", "fontWeight": 700, "color": INK, "opacity": 0.8}),
                    dcc.Dropdown(
                        id="country-dropdown",
                        options=[{"label": c, "value": c} for c in (country_options or [])],
                        value=default_country,
                        clearable=False,
                        searchable=True,
                        className="green-dd",
                        style={"minWidth": "200px"},
                    ),
                ],
            ),
        ],
    )
    
    # Side menu
    side_menu = dbc.Offcanvas(
        [html.Div(style={"padding": "6px 0 10px"},
                 children=[
                     html.Div("Menu", style={"fontWeight": 800, "fontSize": "16px", "marginBottom": "8px", "color": INK}),
                     html.Div(style={"display": "flex", "flexDirection": "column", "gap": "8px"},
                            children=[
                                html.Button("Methodology", id="menu-methodology", n_clicks=0,
                                           style={"background": "transparent", "border": "none", "textAlign": "left",
                                                  "color": INK, "cursor": "pointer", "padding": "8px 0",
                                                  "fontSize": "15px"}),
                                html.Button("Data sources", id="menu-data-sources", n_clicks=0,
                                           style={"background": "transparent", "border": "none", "textAlign": "left",
                                                  "color": INK, "cursor": "pointer", "padding": "8px 0",
                                                  "fontSize": "15px"}),
                            ]),
                 ])],
        id="side-menu", title=None, is_open=False, placement="start",
        style={"background": WHITE_BG, "color": INK, "width": "320px"},
    )
    
    # Home search options: use all countries when provided; else single-country (Timor) + provinces
    if initial_home_search_options:
        _home_search_options = initial_home_search_options
    else:
        if len(admin1) > 0 and "province" in admin1.columns:
            province_list = sorted(admin1["province"].unique())
        else:
            province_list = []
        _home_search_options = (
            [{"label": f"{default_country} - All provinces", "value": f"{default_country}::all"}] +
            [{"label": f"{default_country} - {p}", "value": f"{default_country}::{p}"} for p in province_list]
        )
    
    # Hero section
    hero_section = html.Div(
        style={"display": "grid", "gridTemplateColumns": "1fr 1fr", "gap": "24px", "alignItems": "stretch"},
        children=[
            html.Div(
                style={"minHeight": "420px", "display": "flex", "flexDirection": "column", "justifyContent": "space-between"},
                children=[
                    html.Div(children=[
                        html.H1("Public Infrastructure\nService Access",
                               style={"fontWeight": 800, "fontSize": "64px", "margin": "0 0 14px", "color": INK,
                                      "lineHeight": "1.05", "whiteSpace": "pre-line"}),
                        html.P(["Empowering governments to optimize healthcare accessibility ",
                               html.Span(" & plan road assets with data-driven insights.", style={"textDecoration": "underline"})],
                              style={"opacity": 0.95, "margin": "12px 0 16px", "color": INK, "fontSize": "18px"}),
                    ]),
                    html.Div(children=[
                        html.Div(style={"background": GREEN_200, "borderRadius": "14px", "padding": "16px",
                                       "border": "1px solid rgba(0,0,0,.10)", "display": "grid",
                                       "gridTemplateColumns": "1fr 160px", "gap": "12px", "alignItems": "center",
                                       "maxWidth": "760px"},
                                children=[
                                    html.Div(children=[
                                        html.Div("Select country or province",
                                               style={"fontWeight": 800, "marginBottom": "8px", "color": INK}),
                                        dcc.Dropdown(id="home-search", options=_home_search_options, value=None,
                                                    placeholder="Select country or province", searchable=True,
                                                    clearable=True, className="green-dd"),
                                    ]),
                                    html.Button("Get insights", id="home-go", n_clicks=0,
                                               style={"height": "44px", "border": "none", "borderRadius": "12px",
                                                      "background": GREEN_PRIMARY, "color": "white", "fontWeight": 800,
                                                      "cursor": "pointer", "boxShadow": "0 2px 10px rgba(0,0,0,.10)"}),
                                ]),
                    ], style={"paddingTop": "8px"}),
                ],
            ),
            html.Div(style={"position": "relative", "width": "100%", "height": "420px"},
                    children=[
                        html.Img(src=ASSETS["dotted_map"], alt="",
                                style={"position": "absolute", "top": "0", "left": "0", "right": "0",
                                       "width": "100%", "height": "55%", "objectFit": "contain", "opacity": "0.9",
                                       "pointerEvents": "none"}),
                        html.Img(src=ASSETS["docs_roads"], alt="",
                                style={"position": "absolute", "left": "0", "right": "0", "bottom": "0",
                                       "width": "100%", "height": "72%", "objectFit": "contain", "pointerEvents": "none"}),
                    ]),
        ],
    )
    
    # Feature row
    feature_row = html.Div(
        style={"display": "grid", "gridTemplateColumns": "1fr 1fr", "gap": "14px", "marginTop": "14px"},
        children=[
            html.Div(style={"display": "flex", "gap": "12px", "alignItems": "flex-start", "background": "#fff",
                           "border": "1px solid rgba(0,0,0,.06)", "borderRadius": "14px", "padding": "14px 14px",
                           "boxShadow": "0 2px 10px rgba(0,0,0,.06)"},
                    children=[
                        html.Img(src=ASSETS["dotted_map"], alt="", style={"width": "32px", "height": "32px", "flex": "0 0 32px", "objectFit": "contain"}),
                        html.Div(children=[
                            html.Div("Current state analysis", style={"fontWeight": 800, "marginBottom": "4px"}),
                            html.Div("Check the availability of healthcare services within a given country or region.",
                                    style={"opacity": 0.9}),
                        ]),
                    ]),
            html.Div(style={"display": "flex", "gap": "12px", "alignItems": "flex-start", "background": "#fff",
                           "border": "1px solid rgba(0,0,0,.06)", "borderRadius": "14px", "padding": "14px 14px",
                           "boxShadow": "0 2px 10px rgba(0,0,0,.06)"},
                    children=[
                        html.Img(src=ASSETS["simulation_icon"], alt="", style={"width": "32px", "height": "32px", "flex": "0 0 32px", "objectFit": "contain"}),
                        html.Div(children=[
                            html.Div("Simulation of new facilities", style={"fontWeight": 800, "marginBottom": "4px"}),
                            html.Div("Simulate how accessibility will change based on recommended new facilities.",
                                    style={"opacity": 0.9}),
                        ]),
                    ]),
        ],
    )
    
    # Stats strip helper
    def stat_strip(access, noaccess, access_pct, facilities, compact=False, variant="figma", label_suffix=""):
        suffix = label_suffix or ""
        
        def fmt_int(x):
            try:
                return f"{int(round(float(x))):,}"
            except:
                return "-"
        
        if variant == "figma":
            label = {"fontWeight": 600, "fontSize": "12px", "color": INK, "marginTop": "6px"}
            num_base = {"fontWeight": 700, "fontSize": "34px", "lineHeight": "1.0"}
            cell_base = {"textAlign": "center", "padding": "6px 18px"}
            sep = "1px solid rgba(0,0,0,0.12)"
            
            return html.Div(
                style={"display": "grid", "gridTemplateColumns": "repeat(4, 1fr)", "alignItems": "center",
                       "background": "transparent", "padding": "0", "margin": "0"},
                children=[
                    html.Div(style={**cell_base, "borderRight": sep},
                            children=[
                                html.Div(fmt_int(access), style={**num_base, "color": GREEN_PRIMARY}),
                                html.Div(f"Population with access{suffix}", style=label),
                            ]),
                    html.Div(style={**cell_base, "borderRight": sep},
                            children=[
                                html.Div(fmt_int(noaccess), style={**num_base, "color": "#DC2626"}),
                                html.Div(f"Population without access{suffix}", style=label),
                            ]),
                    html.Div(style={**cell_base, "borderRight": sep},
                            children=[
                                html.Div(f"{access_pct:.0f}%", style={**num_base, "color": INK}),
                                html.Div(f"Health accessibility{suffix}", style=label),
                            ]),
                    html.Div(style=cell_base,
                            children=[
                                html.Div(fmt_int(facilities), style={**num_base, "color": INK}),
                                html.Div("Facilities", style=label),
                            ]),
                ],
            )
        
        # Cards variant
        box = {
            "display": "flex",
            "flexDirection": "column",
            "justifyContent": "center",
            "border": "1px solid rgba(0,0,0,.08)",
            "borderRadius": "12px",
            "background": "#fff",
            "padding": "12px 14px",
            "boxShadow": "0 2px 10px rgba(0,0,0,.06)",
        }
        label = {"fontWeight": 700, "fontSize": "13px", "color": INK, "marginBottom": "2px"}
        value = {"fontWeight": 800, "fontSize": "28px", "color": INK}
        grid_cols = "repeat(4, 1fr)" if not compact else "repeat(2, 1fr)"
        
        return html.Div(
            style={"display": "grid", "gridTemplateColumns": grid_cols, "gap": "12px", "margin": "10px 0 10px"},
            children=[
                html.Div(style=box, children=[
                    html.Div(f"Population with access{suffix}", style=label),
                    html.Div(fmt_int(access), style={**value, "color": GREEN_PRIMARY})
                ]),
                html.Div(style=box, children=[
                    html.Div(f"Population without access{suffix}", style=label),
                    html.Div(fmt_int(noaccess), style={**value, "color": "#DC2626"})
                ]),
                html.Div(style=box, children=[
                    html.Div(f"Health accessibility{suffix}", style=label),
                    html.Div(f"{access_pct:.0f}%", style=value)
                ]),
                html.Div(style=box, children=[
                    html.Div("Facilities", style=label),
                    html.Div(fmt_int(facilities), style=value)
                ]),
            ],
        )
    
    # Breadcrumb helper
    def breadcrumb(province=None):
        """Create breadcrumb navigation with buttons"""
        crumbs = [
            html.Button("Home", id="crumb-home", n_clicks=0,
                       style={"background": "transparent", "border": "none", "color": INK,
                              "cursor": "pointer", "fontSize": "14px", "padding": "4px 8px"}),
        ]
        if province and province != "all":
            crumbs.append(html.Span(" / ", style={"color": INK, "opacity": 0.6}))
            crumbs.append(html.Button(_country_name, id="crumb-country", n_clicks=0,
                                     style={"background": "transparent", "border": "none", "color": INK,
                                            "cursor": "pointer", "fontSize": "14px", "padding": "4px 8px"}))
        return html.Div(
            style={"padding": "12px 0 8px", "fontSize": "14px"},
            children=crumbs
        )
    
    # Country header
    def country_header():
        title_font = "Georgia, 'Times New Roman', serif"
        
        # Safely get province options
        if len(admin1) > 0 and "province" in admin1.columns:
            province_options = [{"label": name, "value": name} for name in sorted(admin1["province"].unique())]
        else:
            province_options = []
        
        return frame_div(
            style={"background": "#f3f4f6", "borderBottom": "1px solid rgba(0,0,0,0.06)",
                   "paddingTop": "72px", "paddingBottom": "6px"},
            children=[
                html.Div(id="breadcrumb-slot"),
                html.Div(style={"display": "grid", "gridTemplateColumns": "1fr 460px", "alignItems": "start",
                               "columnGap": "24px"},
                        children=[
                            html.Div(style={"paddingTop": "0"},
                                    children=[
                                        html.H1(id="country-title",
                                                style={"fontFamily": title_font, "fontWeight": 500, "fontSize": "56px",
                                                       "lineHeight": "1.04", "margin": "0", "color": INK,
                                                       "overflowWrap": "anywhere", "wordBreak": "break-word"}),
                                    ]),
                                    html.Div(style={"background": GREEN_200, "borderRadius": "12px", "padding": "12px 14px",
                                           "border": "1px solid rgba(0,0,0,0.12)"},
                                    children=[
                                        html.Div("Province", style={"fontWeight": 800, "marginBottom": "8px", "color": INK, "fontSize": "17px"}),
                                        dcc.Dropdown(id="province-dropdown",
                                                    options=[{"label": "All provinces", "value": "all"}] + province_options,
                                                    value="all", placeholder="Search or select a province…",
                                                    searchable=True, clearable=False, className="green-dd"),
                                    ]),
                        ]),
                html.Div(style={"height": "64px"}),
                html.Div(id="country-stats-strip", style={"marginTop": "0px", "marginBottom": "8px"}),
                html.Div(id="province-facilities-section", style={"marginTop": "12px", "marginBottom": "8px"}),
            ],
        )
    
    # Main layout
    return html.Div(
        children=[
            dcc.Location(id="url", refresh=False),
            dcc.Store(id="page-mode", data="home"),
            dcc.Store(id="country-store", data=default_country),
            dcc.Store(id="app-ready", data=True),
            masthead,
            side_menu,
            html.Button(id="crumb-country", n_clicks=0, style={"display": "none"}),
            # Loading overlay (hidden by default; shown only if app-ready is False)
            html.Div(
                id="app-loading",
                style={"display": "none"},
                children=[html.Div("Loading world stats…", id="app-loading-text")],
            ),
            html.Div(
                id="app-main-content",
                style={"display": "block"},
                children=[
            # Home section
            html.Section(
                id="home",
                style={"background": WHITE_BG, "color": INK, "padding": "80px 16px 24px"},
                children=frame_div(children=[
                    hero_section,
                    feature_row,
                    
                    html.Div(children=[
                        html.Span("World — overall healthcare accessibility",
                                 style={"fontFamily": "Georgia, 'Times New Roman', serif", "fontSize": "28px",
                                        "fontWeight": 500, "color": INK}),
                        html.Span("  ⓘ", style={"marginLeft": "6px", "opacity": 0.55, "fontSize": "18px"}),
                    ], style={"margin": "22px 0 10px 0"}),
                    html.Div(id="home-stats-strip", children=stat_strip(_nat_access, _nat_noaccess, _tl_access_pct, _nat_fac, variant="figma", label_suffix=" (world, 30 min driving)")),
                    html.Div(style={"width": "100vw", "marginLeft": "calc(50% - 50vw)",
                                   "marginRight": "calc(50% - 50vw)", "padding": "0",
                                   "marginTop": "10px", "marginLeft": f"calc(50% - 50vw - {FRAME_PAD_X}px)",
                                   "marginRight": f"calc(50% - 50vw - {FRAME_PAD_X}px)"},
                            children=[
                                dcc.Graph(id="world-graph", figure=world_fig,
                                         style={"height": "62vh", "width": "100%", "margin": 0},
                                         config={"scrollZoom": True, "displayModeBar": False, "responsive": True},
                                         clear_on_unhover=True),
                                # Hidden interval to trigger data refresh
                                dcc.Interval(id="data-refresh-interval", interval=1500, n_intervals=0, max_intervals=12, disabled=False)
                            ]),
                    # "How does it work?" section (moved below the map)
                    html.Div(children=[
                        html.H2("How does it work?", style={"margin": "22px 0 12px", "fontWeight": 800, "color": INK}),
                        html.Div(
                            style={"display": "grid", "gridTemplateColumns": "1fr 1fr", "gap": "14px"},
                            children=[
                                html.Div(
                                    style={"background": "#fff", "border": "1px solid rgba(0,0,0,.06)", "borderRadius": "14px",
                                           "padding": "16px", "boxShadow": "0 2px 10px rgba(0,0,0,.06)"},
                                    children=[
                                        html.Div("Data sources", style={"fontWeight": 800, "fontSize": "18px",
                                                                       "marginBottom": "6px", "color": INK}),
                                        html.Div(
                                            "This dashboard combines open datasets—OpenStreetMap healthcare facilities, GADM administrative boundaries, and WorldPop population estimates—to quantify access within a chosen travel threshold.",
                                            style={"marginBottom": "10px", "lineHeight": "1.45", "color": INK}),
                                        html.Button("Read more", id="home-data-sources", n_clicks=0, style=_READMORE_STYLE),
                                    ]),
                                html.Div(
                                    style={"background": "#fff", "border": "1px solid rgba(0,0,0,.06)", "borderRadius": "14px",
                                           "padding": "16px", "boxShadow": "0 2px 10px rgba(0,0,0,.06)"},
                                    children=[
                                        html.Div("Methodology", style={"fontWeight": 800, "fontSize": "18px",
                                                                      "marginBottom": "6px", "color": INK}),
                                        html.Div(
                                            "A three-stage Airflow pipeline fetches and caches inputs, runs isochrone-based accessibility analysis (OpenRouteService), then applies a maximum-coverage optimization to recommend new facility locations. Outputs are persisted to Azure Blob Storage for visualization.",
                                            style={"marginBottom": "10px", "lineHeight": "1.45", "color": INK}),
                                        html.Button("Read more", id="home-methodology", n_clicks=0, style=_READMORE_STYLE),
                                    ]),
                            ]),
                    ]),
                    html.Div(style={"height": "60px"}),
                ]),
            ),
            
            # Country/Province section
            html.Section(
                id="country-section",
                style={"display": "none", "paddingTop": "64px"},
                children=[
                    country_header(),
                    frame_div(
                        style={"paddingTop": "0px", "paddingBottom": "0"},
                        children=[
                            html.Div(id="country-map-wrap",
                                    style={"width": "100%", "padding": "12px 12px 12px", "background": WHITE_BG,
                                           "display": "grid", "gridTemplateColumns": "1fr", "gap": "12px", "alignItems": "start"},
                            children=[
                                html.Div(id="map-cell", style={"position": "relative", "width": "100%"},
                                        children=[
                                            dcc.Graph(id="choropleth-graph", figure=choropleth_fig,
                                                     style={"display": "block", "height": "88vh", "width": "100%"},
                                                     config={"scrollZoom": True, "displayModeBar": False, "responsive": True}),
                                            html.Div(id="chloro-legend", style={"position": "absolute", "right": "22px",
                                                                               "bottom": "22px", "background": "#ffffff",
                                                                               "padding": "14px 16px", "borderRadius": "10px",
                                                                               "boxShadow": "0 2px 12px rgba(0,0,0,0.12)",
                                                                               "color": "#0c0a09", "fontSize": "14px",
                                                                               "display": "block", "zIndex": 10,
                                                                               "minWidth": "160px", "border": "1px solid rgba(0,0,0,0.12)"},
                                                    children=[
                                                        html.Div("% with access (30 min driving)",
                                                                style={"fontWeight": 700, "marginBottom": "8px",
                                                                       "fontSize": "15px", "color": GREEN_PRIMARY}),
                                                        html.Div(style={"display": "flex", "alignItems": "center", "gap": "12px"},
                                                                children=[
                                                                    html.Div(style={"width": "18px", "height": "180px",
                                                                                   "borderRadius": "6px",
                                                                                   "background": f"linear-gradient(to top, {GREEN_PRIMARY}, {GREEN_SECONDARY})"}),
                                                                    html.Div(style={"display": "flex", "flexDirection": "column",
                                                                                   "justifyContent": "space-between", "height": "180px"},
                                                                            children=[
                                                                                html.Div(id="legend-max"),
                                                                                html.Div(id="legend-mid", style={"opacity": 0.85}),
                                                                                html.Div(id="legend-min"),
                                                                            ]),
                                                                ]),
                                                    ]),
                                            html.Iframe(id="map-frame", key="deck-initial",
                                                       style={"display": "none", "width": "100%", "height": "88vh",
                                                              "border": "none", "backgroundColor": WHITE_BG}),
                                        ]),
                                html.Div(id="planner-card", style={"display": "none", "height": "88vh",
                                                                    "borderRadius": "14px", "border": "1px solid rgba(0,0,0,0.10)",
                                                                    "background": "#ffffff", "boxShadow": "0 2px 12px rgba(0,0,0,0.08)",
                                                                    "overflowY": "auto", "overflowX": "hidden", "padding": "14px"},
                                        children=[
                                            html.Div("SIMULATE", style={"fontWeight": 900, "letterSpacing": "0.6px",
                                                                       "fontSize": "12px", "color": "#374151", "marginBottom": "10px"}),
                                            html.Label("Transportation", style={"fontWeight": 800, "color": INK,
                                                                               "marginBottom": "6px", "display": "block"}),
                                            dcc.Dropdown(id="mode-dd",
                                                        options=[{"label": "Driving", "value": "driving"},
                                                                {"label": "Walking", "value": "walking"}],
                                                        value="driving", clearable=False, className="green-dd"),
                                            html.Div(id="thresholds-wrap", style={"display": "flex", "gap": "16px",
                                                                                 "alignItems": "end", "marginTop": "10px"},
                                                    children=[
                                                        html.Div(id="time-group", children=[
                                                            html.Label("Time (minutes)",
                                                                      style={"fontWeight": 800, "color": INK, "marginBottom": "6px", "display": "block"}),
                                                            dcc.RadioItems(id="time-radio",
                                                                          options=[{"label": "15", "value": 900},
                                                                                  {"label": "30", "value": 1800}],
                                                                          value=1800,
                                                                          labelStyle={"display": "inline-block", "marginRight": "12px", "color": INK},
                                                                          inputStyle={"marginRight": "6px"}),
                                                        ]),
                                                        html.Div(id="dist-group", children=[
                                                            html.Label("Distance (km)",
                                                                      style={"fontWeight": 800, "color": INK, "marginBottom": "6px", "display": "block"}),
                                                            dcc.RadioItems(id="dist-radio",
                                                                          options=[{"label": "5", "value": 5},
                                                                                  {"label": "10", "value": 10}],
                                                                          value=None,
                                                                          labelStyle={"display": "inline-block", "marginRight": "12px", "color": INK},
                                                                          inputStyle={"marginRight": "6px"}),
                                                        ]),
                                                    ]),
                                            html.Div(style={"display": "grid", "gridTemplateColumns": "1fr 1fr",
                                                           "gap": "12px", "marginTop": "12px"},
                                                    children=[
                                                        html.Div(children=[
                                                            html.Label("N of new facilities",
                                                                      style={"fontWeight": 800, "color": INK, "marginBottom": "6px", "display": "block"}),
                                                            dcc.Input(id="new-facilities-input", type="number", value=0, min=0, step=1,
                                                                    style={"width": "100%", "borderRadius": "10px",
                                                                           "border": "1px solid rgba(0,0,0,0.15)", "padding": "10px"}),
                                                        ]),
                                                        html.Div(children=[
                                                            html.Label("Target accessibility %",
                                                                      style={"fontWeight": 800, "color": INK, "marginBottom": "6px", "display": "block"}),
                                                            dcc.Input(id="target-access-input", type="number", value=0, min=0, max=100, step=0.1,
                                                                    style={"width": "100%", "borderRadius": "10px",
                                                                           "border": "1px solid rgba(0,0,0,0.15)", "padding": "10px"}),
                                                        ]),
                                                    ]),
                                            html.Button("Recommend locations", id="recommend-btn", n_clicks=0,
                                                       style={"marginTop": "12px", "width": "100%", "height": "44px",
                                                              "border": "none", "borderRadius": "12px", "background": GREEN_PRIMARY,
                                                              "color": "white", "fontWeight": 900, "cursor": "pointer",
                                                              "boxShadow": "0 2px 10px rgba(0,0,0,.10)"}),
                                            dcc.Graph(id="pareto-graph", figure=go.Figure(),
                                                    style={"marginTop": "10px"},
                                                    config={"displayModeBar": False, "responsive": True}),
                                            html.Div(id="pareto-note",
                                                    style={"marginTop": "6px", "fontSize": "12px", "color": "#6b7280"},
                                                    children="Select a province to render the Pareto curve."),
                                        ]),
                            ]),
                        ]),
                    frame_div(children=[
                        html.Section(id="country-table-section",
                                style={"background": WHITE_BG, "padding": "8px 16px 32px"},
                                children=[
                                    html.H3("Administrative Units",
                                            style={"margin": "12px 0", "fontWeight": 800, "color": INK}),
                                    dt.DataTable(id="admin-table", columns=[], data=[],
                                                style_table={"maxHeight": "680px", "overflowY": "auto",
                                                            "border": "1px solid #cbd5e1", "borderRadius": "10px",
                                                            "boxShadow": "0 2px 10px rgba(0,0,0,0.05)"},
                                                style_header={"position": "sticky", "top": 0, "backgroundColor": "#ffffff",
                                                             "color": "#111827", "fontWeight": "800",
                                                             "borderBottom": "1px solid #e5e7eb"},
                                                style_cell={"padding": "10px", "fontSize": "14px",
                                                           "borderBottom": "1px solid #e5e7eb", "color": "#0b0f14",
                                                           "whiteSpace": "normal", "height": "auto"},
                                                style_data_conditional=[
                                                    {"if": {"row_index": "odd"}, "backgroundColor": "#f8fafc"},
                                                    {"if": {"row_index": "even"}, "backgroundColor": "#eef2f7"},
                                                    {"if": {"column_id": "ADMINISTRATIVE UNIT"},
                                                     "color": GREEN_PRIMARY, "textDecoration": "underline",
                                                     "fontWeight": "700", "cursor": "pointer"},
                                                ],
                                                sort_action="native", page_action="none",
                                                row_selectable=False, cell_selectable=True),
                                ]),
                    ]),
                ],
            ),
            
            # Info modal
            dcc.Store(id="info-modal-tab", data="data-sources"),
            html.Div(
                id="info-modal-overlay",
                style=_overlay_style(False),
                children=[
                    html.Div(
                        style=_MODAL_PANEL_STYLE,
                        children=[
                            html.Div(
                                style=_MODAL_HEADER_STYLE,
                                children=[
                                    html.Div(
                                        style=_MODAL_TABS_STYLE,
                                        children=[
                                            html.Button("Data sources", id="info-tab-data", n_clicks=0, style=_TAB_BTN_BASE),
                                            html.Button("Methodology", id="info-tab-method", n_clicks=0, style=_TAB_BTN_BASE),
                                        ],
                                    ),
                                    html.Button(
                                        "×",
                                        id="info-modal-close",
                                        n_clicks=0,
                                        title="Close",
                                        style={
                                            "background": "transparent",
                                            "border": "none",
                                            "cursor": "pointer",
                                            "fontSize": "26px",
                                            "lineHeight": "1",
                                            "padding": "0 4px",
                                            "color": "#111827",
                                        },
                                    ),
                                ],
                            ),
                            html.Div(
                                id="info-modal-body",
                                style=_MODAL_BODY_STYLE,
                                children=[
                                    html.Div(
                                        "Select a tab to view details.",
                                        style={"fontSize": "14px", "color": INK},
                                    )
                                ],
                            ),
                        ],
                    )
                ],
            ),
            
            # Footer
            html.Footer(style={"background": WHITE_BG, "padding": "20px 16px",
                              "borderTop": "1px solid rgba(0,0,0,.08)", "marginTop": "18px"},
                       children=frame_div(children=html.Div(style={"display": "flex", "justifyContent": "space-evenly",
                                                                   "alignItems": "center", "gap": "32px",
                                                                   "flexWrap": "wrap", "width": "100%"},
                                                           children=[
                                                               html.Div(style={"width": "150px", "display": "flex", "justifyContent": "center"},
                                                                        children=html.Img(src=ASSETS.get("abw_logo", ASSETS["company_logo"]), alt="ABW",
                                                                                          style={"height": "30px", "width": "100%", "maxWidth": "150px",
                                                                                                 "objectFit": "contain", "display": "block",
                                                                                                 "transform": "scale(1.12)", "transformOrigin": "center"})),
                                                               html.Div(style={"width": "150px", "display": "flex", "justifyContent": "center"},
                                                                        children=html.Img(src=ASSETS.get("heineken_logo", ASSETS["company_logo"]), alt="Heineken",
                                                                                          style={"height": "26px", "width": "100%", "maxWidth": "150px",
                                                                                                 "objectFit": "contain", "display": "block"})),
                                                               html.Div(style={"width": "150px", "display": "flex", "justifyContent": "center"},
                                                                        children=html.Img(src=ASSETS.get("ortec_logo", ASSETS["company_logo"]), alt="Ortec",
                                                                                          style={"height": "26px", "width": "100%", "maxWidth": "150px",
                                                                                                 "objectFit": "contain", "display": "block"})),
                                                               html.Div(style={"width": "150px", "display": "flex", "justifyContent": "center"},
                                                                        children=html.Img(src=ASSETS.get("uva_logo", ASSETS["company_logo"]), alt="UVA",
                                                                                          style={"height": "26px", "width": "100%", "maxWidth": "150px",
                                                                                                 "objectFit": "contain", "display": "block"})),
                                                           ]))), ],
            ),
        ]
    )

