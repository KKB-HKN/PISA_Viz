"""
Callbacks Module - All Dash app callbacks
"""
import os
import time
import pandas as pd
import plotly.graph_objects as go
from dash import Input, Output, State, callback_context, no_update
from dash.exceptions import PreventUpdate

_CHORO_DIAG = {
    "last_call_ts": None,
    "last_ok": None,
    "last_error": None,
    "admin1_count": 0,
    "choropleth_count": 0,
    "access_pct_min": None,
    "access_pct_max": None,
}


def get_choro_diag():
    return _CHORO_DIAG


def register_callbacks(app, admin1, current_fac, pop_all, province_summary, pareto_df,
                      choropleth_gdf, _nat_access, _nat_noaccess, _tl_access_pct, _nat_fac,
                      _country_name, generate_province_deck, ensure_data_loaded,
                      load_home_pockets, load_pareto_pocket, load_optimization_points,
                      list_countries, list_countries_fresh=None, load_world_map_boundary=None,
                      load_world_summary_only=None, load_province_names_only=None,
                      get_precomputed_world_summaries=None, get_cached_world_stats=None, get_summary_values=None,
                      get_country_aggregate_stats=None, country_centers=None):
    """Register all callbacks. get_cached_world_stats: cached world stats dict. get_summary_values(s): (access, noaccess, fac).
    get_country_aggregate_stats(c): national (access, noaccess, fac, pct) for map hover and mast when cache/summary is empty."""
    country_centers = country_centers or {}
    get_precomputed = get_precomputed_world_summaries if callable(get_precomputed_world_summaries) else None
    def _sum_vals(s):
        if callable(get_summary_values):
            return get_summary_values(s)
        return (float(s.get("pop_with_access", 0) or 0), float(s.get("pop_without_access", 0) or 0), int(s.get("facility_count", 0) or 0))
    
    # Constants
    GREEN_PRIMARY = "#008200"
    RED_600 = "#DC2626"
    INK = "#0a0a0a"
    
    def _norm_country(value):
        if value is None:
            return _country_name
        key = str(value).strip()
        return key or _country_name

    def get_fresh_data(country=None):
        """Get fresh data from cache, loading if needed - includes cached aggregated stats"""
        data = ensure_data_loaded(country=_norm_country(country))
        return {
            "admin1": data.get("admin1", admin1),
            "current_fac": data.get("current_fac", current_fac),
            "pop_all": data.get("pop_all", pop_all),
            "province_summary": data.get("province_summary", province_summary),
            "choropleth_gdf": data.get("choropleth_gdf", choropleth_gdf),
            "pareto_df": data.get("pareto_df", pareto_df),
            "province_mode_threshold_stats": data.get("province_mode_threshold_stats", pd.DataFrame()),  # Dynamic stats
            "_cached_stats": data.get("_cached_stats", {}),  # Include cached stats
            "home_pockets": data.get("home_pockets"),
        }
    
    # Helper functions
    def _norm_province(value):
        if value is None:
            return None
        key = str(value).strip()
        if "::" in key:
            key = key.split("::", 1)[1].strip()
        return key or None

    def fmt_int(x):
        try:
            return f"{int(round(float(x))):,}"
        except:
            return "-"
    
    def _threshold_label(mode, time_sec, dist_km):
        mode = (mode or "driving").lower()
        if mode == "walking":
            mins = int(round(float(time_sec or 1800) / 60.0))
            return f"{mins} min walking"
        if dist_km is not None:
            return f"{int(dist_km)} km driving"
        mins = int(round(float(time_sec or 1800) / 60.0))
        return f"{mins} min driving"
    
    # Stats lookup cache
    _STATS_LOOKUP = {}
    
    def _build_stats_lookup(country=None):
        """
        Cache: (province, profile, range_type, range_value_float) -> (pop_with_access, pop_without_access, facility_count)
        Uses province_mode_threshold_stats computed once in data_loader.
        """
        global _STATS_LOOKUP
        key_country = _norm_country(country)
        if isinstance(_STATS_LOOKUP, dict) and _STATS_LOOKUP.get(key_country):
            return _STATS_LOOKUP[key_country]
        
        m = {}
        fresh_data = get_fresh_data(country)
        df = fresh_data.get("province_mode_threshold_stats", pd.DataFrame())
        if isinstance(df, pd.DataFrame) and len(df):
            need = {"province", "profile", "range_type", "range_value", "pop_with_access", "pop_without_access"}
            if need.issubset(set(df.columns)):
                d2 = df.copy()
                d2["province"] = d2["province"].astype(str).str.strip()
                d2["profile"] = d2["profile"].astype(str).str.strip().str.lower()
                d2["range_type"] = d2["range_type"].astype(str).str.strip().str.lower()
                d2["range_value"] = pd.to_numeric(d2["range_value"], errors="coerce")
                d2["pop_with_access"] = pd.to_numeric(d2["pop_with_access"], errors="coerce").fillna(0.0)
                d2["pop_without_access"] = pd.to_numeric(d2["pop_without_access"], errors="coerce").fillna(0.0)
                
                if "facility_count" in d2.columns:
                    d2["facility_count"] = pd.to_numeric(d2["facility_count"], errors="coerce").fillna(0).astype(int)
                else:
                    d2["facility_count"] = 0
                
                d2 = d2.dropna(subset=["province", "profile", "range_type", "range_value"])
                
                for r in d2.itertuples(index=False):
                    key = (r.province, r.profile, r.range_type, float(r.range_value))
                    m[key] = (float(r.pop_with_access), float(r.pop_without_access), int(r.facility_count))
        
        if m:
            _STATS_LOOKUP[key_country] = m
            return _STATS_LOOKUP[key_country]
        return {}
    
    def _get_stats_for(province, mode, time_sec, dist_km, country=None):
        """Get stats for province using dynamic stats lookup"""
        province = _norm_province(province) or "all"
        mode = (mode or "driving").lower()
        country = _norm_country(country)
        
        # For "all" provinces, use national totals
        if province == "all":
            fresh_data = get_fresh_data(country)
            cached_stats = fresh_data.get("_cached_stats", {})
            if cached_stats:
                acc = cached_stats.get("nat_access", 0.0)
                noacc = cached_stats.get("nat_noaccess", 0.0)
                pct = cached_stats.get("tl_access_pct", 0.0)
                fac = cached_stats.get("nat_fac", 0)
            else:
                fresh_province_summary = fresh_data["province_summary"]
                if len(fresh_province_summary) > 0 and "pop_with_access" in fresh_province_summary.columns:
                    acc = float(fresh_province_summary["pop_with_access"].sum())
                    noacc = float(fresh_province_summary["pop_without_access"].sum()) if "pop_without_access" in fresh_province_summary.columns else 0.0
                    fac = int(fresh_province_summary["facility_count"].sum()) if "facility_count" in fresh_province_summary.columns else 0
                else:
                    acc = _nat_access
                    noacc = _nat_noaccess
                    fac = _nat_fac
                total = acc + noacc
                pct = (100.0 * acc / total) if total > 0 else 0.0
            return acc, noacc, pct, fac

        # For specific provinces, use dynamic stats lookup
        lookup = _build_stats_lookup(country)
        
        # Determine range type and candidates
        if mode == "walking":
            rtype = "time"
            sec = float(time_sec or 1800)
            candidates = [sec, sec / 60.0]
        else:
            if dist_km is not None:
                rtype = "distance"
                candidates = [float(dist_km)]
            else:
                rtype = "time"
                sec = float(time_sec or 1800)
                candidates = [sec, sec / 60.0]
        
        province_key = str(province).strip()
        mode_key = "walking" if mode == "walking" else "driving"
        
        # Try to find matching stats in lookup
        for rv in candidates:
            key = (province_key, mode_key, rtype, float(rv))
            if key in lookup:
                acc, noacc, fac = lookup[key]
                total = acc + noacc
                pct = (100.0 * acc / total) if total > 0 else 0.0
                return acc, noacc, pct, fac
        
        # Fallback: static 30-min driving province_summary
        fresh_data = get_fresh_data(country)
        fresh_province_summary = fresh_data["province_summary"]
        prow = fresh_province_summary.loc[fresh_province_summary["province"] == province_key] if len(fresh_province_summary) > 0 else pd.DataFrame()
        if prow.empty:
            return 0.0, 0.0, 0.0, 0
        acc = float(prow["pop_with_access"].iloc[0] or 0)
        noacc = float(prow["pop_without_access"].iloc[0] or 0)
        total = acc + noacc
        pct = (100.0 * acc / total) if total > 0 else 0.0
        fac = int(prow["facility_count"].iloc[0] or 0)
        return acc, noacc, pct, fac
    
    def _active_metric(time_sec, dist_km):
        if time_sec is not None and dist_km is None:
            try:
                t = int(time_sec)
                if t in (900, 1800):
                    return "time", float(t)
            except:
                return None, None
        if dist_km is not None and time_sec is None:
            try:
                d = int(dist_km)
                if d in (5, 10):
                    return "distance", float(d)
            except:
                return None, None
        return None, None
    
    def _proposed_points_for(province, mode, time_sec, dist_km, n_new, country=None):
        province = _norm_province(province)
        country = _norm_country(country)
        if not province or province == "all":
            return []
        if (mode or "").lower() != "driving":
            return []
        rtype, rval = _active_metric(time_sec, dist_km)
        if rtype is None:
            return []
        
        try:
            n_new_f = float(n_new)
        except:
            return []
        if n_new_f <= 0:
            return []

        opt_points = load_optimization_points(province, mode, time_sec, dist_km, country=country)
        if opt_points:
            k = min(int(round(n_new_f)), len(opt_points))
            return opt_points[:k]

        fresh_pareto_df = load_pareto_pocket(province, country=country)
        if fresh_pareto_df is None or len(fresh_pareto_df) == 0:
            return []
        
        df = fresh_pareto_df.copy()
        df = df[
            (df["province"].astype(str).str.strip() == str(province)) &
            (df["profile"].astype(str).str.lower() == "driving") &
            (df["range_type"].astype(str).str.lower() == rtype) &
            (pd.to_numeric(df["range_value"], errors="coerce") == float(rval))
        ].copy()
        
        if df.empty:
            return []
        
        df["num_facilities"] = pd.to_numeric(df["num_facilities"], errors="coerce")
        df = df.dropna(subset=["num_facilities"]).sort_values("num_facilities")
        if df.empty:
            return []
        
        baseline = float(df["num_facilities"].iloc[0])
        target_total = baseline + n_new_f
        
        exact = df[df["num_facilities"] == target_total]
        if exact.empty:
            return []
        
        row = exact.iloc[0]
        locs = row.get("locations", []) or []
        if not isinstance(locs, (list, tuple)):
            return []
        
        k = min(int(round(n_new_f)), len(locs))
        out = []
        for lon, lat in list(locs)[:k]:
            try:
                out.append((float(lon), float(lat)))
            except:
                continue
        return out
    
    def _empty_pareto_fig(msg="Select a province to see the Pareto curve."):
        fig = go.Figure()
        fig.update_layout(
            template="plotly_white",
            paper_bgcolor="#ffffff",
            plot_bgcolor="#ffffff",
            margin=dict(l=54, r=20, t=18, b=50),
            xaxis_title="Number of Healthcare Facilities",
            yaxis_title="Population with access (%)",
            xaxis=dict(rangemode="tozero", range=[0, 1], showline=True, zeroline=True),
            yaxis=dict(range=[0, 100], showline=True, zeroline=True),
            height=420,
            annotations=[dict(text=msg, x=0.5, y=0.5, showarrow=False, xref="paper", yref="paper")],
        )
        return fig
    
    def stat_strip(access, noaccess, access_pct, facilities, compact=False, variant="figma", label_suffix=""):
        from dash import html
        suffix = label_suffix or ""
        # When population data is missing (all zeros), show — so it's clear data isn't loaded yet
        no_pop_data = (float(access or 0) + float(noaccess or 0)) <= 0
        access_display = "—" if no_pop_data else fmt_int(access)
        noaccess_display = "—" if no_pop_data else fmt_int(noaccess)
        pct_display = "—" if no_pop_data else f"{access_pct:.0f}%"
        
        note_style = {"fontSize": "11px", "color": "#666", "marginTop": "4px", "fontStyle": "italic"}
        pop_note = html.Div("Population data not yet available.", style=note_style) if no_pop_data else None
        
        if variant == "figma":
            label = {"fontWeight": 600, "fontSize": "12px", "color": INK, "marginTop": "6px"}
            num_base = {"fontWeight": 700, "fontSize": "34px", "lineHeight": "1.0"}
            cell_base = {"textAlign": "center", "padding": "6px 18px"}
            sep = "1px solid rgba(0,0,0,0.12)"
            
            strip = html.Div(
                style={"display": "grid", "gridTemplateColumns": "repeat(4, 1fr)", "alignItems": "center",
                       "background": "transparent", "padding": "0", "margin": "0"},
                children=[
                    html.Div(style={**cell_base, "borderRight": sep},
                            children=[
                                html.Div(access_display, style={**num_base, "color": GREEN_PRIMARY}),
                                html.Div(f"Population with access{suffix}", style=label),
                            ]),
                    html.Div(style={**cell_base, "borderRight": sep},
                            children=[
                                html.Div(noaccess_display, style={**num_base, "color": RED_600}),
                                html.Div(f"Population without access{suffix}", style=label),
                            ]),
                    html.Div(style={**cell_base, "borderRight": sep},
                            children=[
                                html.Div(pct_display, style={**num_base, "color": INK}),
                                html.Div(f"Health accessibility{suffix}", style=label),
                            ]),
                    html.Div(style=cell_base,
                            children=[
                                html.Div(fmt_int(facilities), style={**num_base, "color": INK}),
                                html.Div("Facilities", style=label),
                            ]),
                ],
            )
            return html.Div([strip, pop_note] if pop_note else [strip])
        
        # Cards variant (fallback)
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
        
        strip = html.Div(
            style={"display": "grid", "gridTemplateColumns": grid_cols, "gap": "12px", "margin": "10px 0 10px"},
            children=[
                html.Div(style=box, children=[
                    html.Div(f"Population with access{suffix}", style=label),
                    html.Div(access_display, style={**value, "color": GREEN_PRIMARY})
                ]),
                html.Div(style=box, children=[
                    html.Div(f"Population without access{suffix}", style=label),
                    html.Div(noaccess_display, style={**value, "color": RED_600})
                ]),
                html.Div(style=box, children=[
                    html.Div(f"Health accessibility{suffix}", style=label),
                    html.Div(pct_display, style=value)
                ]),
                html.Div(style=box, children=[
                    html.Div("Facilities", style=label),
                    html.Div(fmt_int(facilities), style=value)
                ]),
            ],
        )
        return html.Div([strip, pop_note] if pop_note else [strip])
    
    # Callbacks
    @app.callback(
        Output("side-menu", "is_open"),
        Input("menu-btn", "n_clicks"),
        State("side-menu", "is_open"),
        prevent_initial_call=True
    )
    def _toggle_side_menu(n_clicks, is_open):
        if not n_clicks:
            raise PreventUpdate
        return not is_open

    @app.callback(
        Output("country-dropdown", "options"),
        Output("country-dropdown", "value", allow_duplicate=True),
        Input("url", "hash"),
        Input("data-refresh-interval", "n_intervals"),
        State("country-dropdown", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def _update_country_dropdown(hash_value, n_intervals, current_value):
        n = n_intervals if n_intervals is not None else 0
        # First paint (n==0): no blob read — one country so page loads instantly. After interval (n>=1): all countries.
        if n == 0:
            options = [{"label": _country_name, "value": _country_name}]
            return options, _country_name
        countries = (list_countries_fresh() if callable(list_countries_fresh) else list_countries()) or list_countries() or [_country_name]
        options = [{"label": c, "value": c} for c in countries]
        values = [o["value"] for o in options]
        if current_value in values:
            return options, no_update
        return options, (values[0] if values else _country_name)

    @app.callback(
        Output("country-store", "data"),
        Input("country-dropdown", "value"),
    )
    def _set_country_store(country_value):
        return _norm_country(country_value)

    @app.callback(
        Output("province-dropdown", "value", allow_duplicate=True),
        Output("home-search", "value"),
        Input("country-dropdown", "value"),
        prevent_initial_call=True,
    )
    def _reset_on_country_change(country_value):
        return "all", None

    @app.callback(
        Output("mast-title", "children"),
        Input("url", "hash"),
        Input("country-dropdown", "value"),
    )
    def _update_mast_title(hash_value, country_value):
        # On home page: no country in title; on country/province: show selected country
        h = (hash_value or "").strip() if hash_value is not None else ""
        if h not in ("#country", "#province"):
            return ""
        return _norm_country(country_value)
    
    @app.callback(
        Output("home", "style"),
        Output("country-section", "style"),
        Output("page-mode", "data"),
        Input("url", "hash"),
    )
    def _route(hash_value):
        # Only #country and #province show country section; everything else is original home (world) page
        h = (hash_value or "").strip() if hash_value is not None else ""
        if h == "#country":
            return {"display": "none"}, {"display": "block", "paddingTop": "64px"}, "country"
        if h == "#province":
            return {"display": "none"}, {"display": "block", "paddingTop": "64px"}, "province"
        # Original #home page (world map, world stats) for "", "#home", or any other hash
        return {"background": "#FFFFFF", "color": "#0a0a0a", "padding": "80px 16px 24px"}, {"display": "none", "paddingTop": "64px"}, "home"
    
    @app.callback(
        Output("app-loading", "style"),
        Output("app-main-content", "style"),
        Input("app-ready", "data"),
    )
    def _show_content_when_ready(ready):
        if ready:
            return {"display": "none"}, {"display": "block"}
        return {
            "position": "fixed", "top": 0, "left": 0, "right": 0, "bottom": 0,
            "display": "flex", "alignItems": "center", "justifyContent": "center",
            "background": "#FFFFFF", "zIndex": 9998, "fontSize": "18px", "fontWeight": 600, "color": "#0a0a0a",
        }, {"display": "none"}
    
    @app.callback(
        Output("country-title", "children"),
        Input("province-dropdown", "value"),
        Input("country-dropdown", "value"),
    )
    def _header_title(province, country_value):
        from dash import html
        province = _norm_province(province) or "all"
        country = _norm_country(country_value)
        if province == "all":
            return country
        return [html.Span(country), html.Span(", "), html.Span(str(province))]
    
    @app.callback(
        Output("country-stats-strip", "children"),
        Input("province-dropdown", "value"),
        Input("mode-dd", "value"),
        Input("time-radio", "value"),
        Input("dist-radio", "value"),
        Input("country-dropdown", "value"),
    )
    def _country_stats(province, mode, time_sec, dist_km, country_value):
        from dash import html
        province = _norm_province(province) or "all"
        country = _norm_country(country_value)

        # Get fresh data with cached stats
        fresh_data = get_fresh_data(country)
        cached_stats = fresh_data.get("_cached_stats", {})

        # Use cached stats if available (much faster)
        if cached_stats and province == "all":
            fresh_nat_access = cached_stats.get("nat_access", 0.0)
            fresh_nat_noaccess = cached_stats.get("nat_noaccess", 0.0)
            fresh_nat_fac = cached_stats.get("nat_fac", 0)
            fresh_access_pct = cached_stats.get("tl_access_pct", 0.0)
        else:
            # Fallback to computing from dataframe
            fresh_province_summary = fresh_data["province_summary"]
            if len(fresh_province_summary) > 0 and "pop_with_access" in fresh_province_summary.columns:
                fresh_nat_access = float(fresh_province_summary["pop_with_access"].sum())
                fresh_nat_noaccess = float(fresh_province_summary["pop_without_access"].sum()) if "pop_without_access" in fresh_province_summary.columns else 0.0
                fresh_nat_fac = int(fresh_province_summary["facility_count"].sum()) if "facility_count" in fresh_province_summary.columns else 0
                fresh_total = fresh_nat_access + fresh_nat_noaccess
                fresh_access_pct = (100.0 * fresh_nat_access / fresh_total) if fresh_total > 0 else 0.0
            else:
                fresh_nat_access = _nat_access
                fresh_nat_noaccess = _nat_noaccess
                fresh_nat_fac = _nat_fac
                fresh_access_pct = _tl_access_pct

        if province == "all" and (fresh_nat_access + fresh_nat_noaccess) <= 0 and callable(get_country_aggregate_stats):
            try:
                ca, cn, cf, cp = get_country_aggregate_stats(country)
                if ca + cn > 0:
                    fresh_nat_access, fresh_nat_noaccess = ca, cn
                    fresh_nat_fac = max(int(fresh_nat_fac or 0), int(cf or 0))
                    fresh_access_pct = cp
            except Exception:
                pass

        if province == "all":
            title = "National healthcare availability"
            kpis = stat_strip(
                fresh_nat_access, fresh_nat_noaccess, fresh_access_pct, fresh_nat_fac,
                variant="figma", label_suffix=" (30 min driving)"
            )
        else:
            title = "Regional healthcare availability"
            acc = noacc = pct = facs = 0.0
            suffix = f" ({_threshold_label(mode, time_sec, dist_km)})"
            try:
                acc, noacc, pct, facs = _get_stats_for(province, mode, time_sec, dist_km, country)
            except Exception:
                fresh_province_summary = fresh_data.get("province_summary", pd.DataFrame())
                prow = (
                    fresh_province_summary.loc[fresh_province_summary["province"] == str(province).strip()]
                    if isinstance(fresh_province_summary, pd.DataFrame) and "province" in fresh_province_summary.columns
                    else pd.DataFrame()
                )
                if not prow.empty:
                    acc = float(prow["pop_with_access"].iloc[0] or 0)
                    noacc = float(prow["pop_without_access"].iloc[0] or 0)
                    total = acc + noacc
                    pct = (100.0 * acc / total) if total > 0 else 0.0
                    facs = int(prow["facility_count"].iloc[0] or 0)
            kpis = stat_strip(acc, noacc, pct, facs, variant="figma", label_suffix=suffix)

        return html.Div(
            children=[
                html.Div(
                    children=[
                        html.Span(title, style={"fontFamily": "Georgia, 'Times New Roman', serif",
                                               "fontSize": "28px", "fontWeight": 500, "color": "#0a0a0a"}),
                        html.Span("  ⓘ", style={"marginLeft": "6px", "opacity": 0.55, "fontSize": "18px"}),
                    ],
                    style={"margin": "0 0 10px 0"},
                ),
                kpis,
            ]
        )
    
    # Navigation callback - handles all navigation sources (home -> country via map click or country dropdown)
    # pathname: set to "/" when going to home so the original #home page is always activated
    @app.callback(
        Output("url", "hash"),
        Output("url", "pathname", allow_duplicate=True),
        Output("province-dropdown", "value"),
        Output("country-dropdown", "value", allow_duplicate=True),
        Input("home-go", "n_clicks"),
        Input("world-graph", "clickData"),
        Input("choropleth-graph", "clickData"),
        Input("crumb-home", "n_clicks"),
        Input("crumb-country", "n_clicks"),
        Input("admin-table", "active_cell"),
        Input("province-dropdown", "value"),
        Input("country-dropdown", "value"),
        State("home-search", "value"),
        State("url", "hash"),
        State("admin-table", "data"),
        prevent_initial_call=True,
    )
    def _navigate(home_go, world_click, chloro_click, crumb_home, crumb_country, active_cell, province_value, country_dd_value, sel_value, current_hash, table_data):
        trig = callback_context.triggered[0]["prop_id"].split(".")[0] if callback_context.triggered else None

        def _ret(hash_val, pathname_val, prov_val, country_val=no_update):
            return (hash_val, pathname_val, prov_val, country_val)

        # Breadcrumb navigation: Home always goes to original #home (pathname "/" + hash "#home")
        if trig == "crumb-home":
            if crumb_home and int(crumb_home) > 0:
                return _ret("#home", "/", "all", no_update)
            raise PreventUpdate

        if trig == "crumb-country":
            if crumb_country and int(crumb_country) > 0:
                return _ret("#country", no_update, "all", no_update)
            raise PreventUpdate

        # Choropleth click
        if trig == "choropleth-graph" and chloro_click and chloro_click.get("points"):
            pt = chloro_click["points"][0]
            prov = pt.get("location")
            if not prov:
                cd = pt.get("customdata")
                if isinstance(cd, (list, tuple)) and len(cd) > 0:
                    prov = cd[0]
            if not prov:
                prov = pt.get("hovertext") or pt.get("text")
            if not prov:
                raise PreventUpdate
            return _ret("#province", no_update, prov, no_update)

        # Admin table click
        if trig == "admin-table" and active_cell and table_data:
            col_id = active_cell.get("column_id")
            row_i = active_cell.get("row")
            if col_id == "ADMINISTRATIVE UNIT" and row_i is not None and 0 <= int(row_i) < len(table_data):
                prov = table_data[int(row_i)].get("ADMINISTRATIVE UNIT")
                if prov:
                    return _ret("#province", no_update, prov, no_update)
            raise PreventUpdate

        # World graph click: go to #country and set selected country (from customdata, text, or trace name)
        if trig == "world-graph" and world_click and world_click.get("points"):
            pt = world_click["points"][0]
            country_name = None
            cd = pt.get("customdata")
            if isinstance(cd, (list, tuple)) and len(cd) > 0:
                country_name = cd[0]
            if not country_name:
                country_name = pt.get("text") or pt.get("hovertext")
            if not country_name and isinstance(pt.get("fullData"), dict):
                country_name = pt["fullData"].get("name")
            if country_name and isinstance(country_name, str):
                return _ret("#country", no_update, "all", str(country_name).strip())
            return _ret("#country", no_update, "all", no_update)

        # Country dropdown: when on home page, selecting a country goes to country page
        if trig == "country-dropdown" and (current_hash in (None, "", "#home")):
            if country_dd_value:
                return _ret("#country", no_update, "all", no_update)
            raise PreventUpdate

        # Home search button
        if trig == "home-go":
            if not home_go or int(home_go) <= 0:
                raise PreventUpdate
            if not sel_value or not isinstance(sel_value, str) or "::" not in sel_value:
                raise PreventUpdate
            country_from_sel, target = sel_value.split("::", 1)
            country_from_sel = str(country_from_sel).strip()
            if target == "all":
                return _ret("#country", no_update, "all", country_from_sel)
            return _ret("#province", no_update, target, country_from_sel)

        # Province dropdown selection
        if trig == "province-dropdown":
            if province_value and province_value != "all":
                return _ret("#province", no_update, province_value, no_update)
            if province_value == "all":
                return _ret("#country", no_update, "all", no_update)

        raise PreventUpdate
    
    # Masthead: hide country dropdown on #home so home is neutral (world-only)
    @app.callback(
        Output("country-dropdown-wrap", "style"),
        Input("url", "hash"),
        prevent_initial_call=False,
    )
    def _country_dropdown_visibility(hash_value):
        try:
            h = (hash_value or "").strip() if hash_value is not None else ""
            if h in ("", "#home"):
                return {"display": "none", "alignItems": "center", "gap": "8px", "minWidth": "240px"}
            return {"display": "flex", "alignItems": "center", "gap": "8px", "minWidth": "240px"}
        except Exception:
            return {"display": "none", "alignItems": "center", "gap": "8px", "minWidth": "240px"}

    # Breadcrumb callback - create breadcrumb inline to avoid circular import
    @app.callback(
        Output("breadcrumb-slot", "children"),
        Input("url", "hash"),
        Input("province-dropdown", "value"),
        Input("country-dropdown", "value"),
    )
    def _inject_breadcrumb(hash_value, province, country_value):
        from dash import html
        country = _norm_country(country_value)
        if hash_value not in ("#country", "#province"):
            return html.Div(
                style={"padding": "12px 0 8px", "fontSize": "14px"},
                children=[
                    html.Button("Home", id="crumb-home", n_clicks=0,
                              style={"background": "transparent", "border": "none", "color": INK,
                                     "cursor": "pointer", "fontSize": "14px", "padding": "4px 8px"}),
                ]
            )
        province = _norm_province(province) or "all"
        crumbs = [
            html.Button("Home", id="crumb-home", n_clicks=0,
                       style={"background": "transparent", "border": "none", "color": INK,
                              "cursor": "pointer", "fontSize": "14px", "padding": "4px 8px"}),
        ]
        # Always show "Home / Country" on country or province page
        crumbs.append(html.Span(" / ", style={"color": INK, "opacity": 0.6}))
        crumbs.append(html.Button(country, id="crumb-country", n_clicks=0,
                                 style={"background": "transparent", "border": "none", "color": INK,
                                        "cursor": "pointer", "fontSize": "14px", "padding": "4px 8px"}))
        if province and province != "all":
            crumbs.append(html.Span(" / ", style={"color": INK, "opacity": 0.6}))
            crumbs.append(html.Span(province, style={"fontWeight": 600, "color": INK}))
        return html.Div(
            style={"padding": "12px 0 8px", "fontSize": "14px"},
            children=crumbs
        )
    
    # Update province dropdown options when data loads
    @app.callback(
        Output("province-dropdown", "options"),
        Input("url", "hash"),
        Input("data-refresh-interval", "n_intervals"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False
    )
    def _update_province_dropdown(hash_value, n_intervals, country_value):
        n = n_intervals if n_intervals is not None else 0
        if n == 0:
            return [{"label": "All provinces", "value": "all"}]
        fresh_data = get_fresh_data(country_value)
        fresh_admin1 = fresh_data["admin1"]
        if len(fresh_admin1) > 0 and "province" in fresh_admin1.columns:
            provinces = sorted(fresh_admin1["province"].unique())
            return [{"label": "All provinces", "value": "all"}] + [{"label": p, "value": p} for p in provinces]
        return [{"label": "All provinces", "value": "all"}]

    @app.callback(
        Output("province-dropdown", "value", allow_duplicate=True),
        Input("url", "hash"),
        Input("province-dropdown", "options"),
        State("province-dropdown", "value"),
        prevent_initial_call="initial_duplicate",
    )
    def _ensure_province_on_page(hash_value, options, current_value):
        if hash_value != "#province":
            return no_update
        if current_value and current_value != "all":
            return no_update
        opts = options or []
        for opt in opts:
            if opt.get("value") and opt.get("value") != "all":
                return opt.get("value")
        return no_update
    
    # Update home search options: on #home show all countries (global); otherwise single-country
    @app.callback(
        Output("home-search", "options"),
        Input("url", "hash"),
        Input("data-refresh-interval", "n_intervals"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False
    )
    def _update_home_search_options(hash_value, n_intervals, country_value):
        n = n_intervals if n_intervals is not None else 0
        # On home: n==0 = no blob read (one option) for instant load. n>=1 = all countries + provinces.
        if not hash_value or hash_value == "#home":
            if n == 0:
                return [{"label": f"{_country_name} — All provinces", "value": f"{_country_name}::all"}]
            countries = (list_countries_fresh() if callable(list_countries_fresh) else list_countries()) or list_countries() or [_country_name]
            countries = countries[:25]
            options = []
            get_provinces = load_province_names_only if callable(load_province_names_only) else None
            for c in countries:
                options.append({"label": f"{c} — All provinces", "value": f"{c}::all"})
                try:
                    if get_provinces:
                        provinces = get_provinces(c)
                    else:
                        fresh_data = get_fresh_data(c)
                        admin1 = fresh_data.get("admin1")
                        provinces = sorted(admin1["province"].unique()) if (admin1 is not None and len(admin1) > 0 and "province" in admin1.columns) else []
                    options.extend([{"label": f"{c} — {p}", "value": f"{c}::{p}"} for p in provinces])
                except Exception:
                    pass
            return options if options else [{"label": "Select country or province", "value": None}]
        # On country/province page: options for currently selected country only
        country = _norm_country(country_value)
        fresh_data = get_fresh_data(country)
        fresh_admin1 = fresh_data["admin1"]
        if len(fresh_admin1) > 0 and "province" in fresh_admin1.columns:
            provinces = sorted(fresh_admin1["province"].unique())
            return [{"label": f"{country} — All provinces", "value": f"{country}::all"}] + [{"label": f"{country} — {p}", "value": f"{country}::{p}"} for p in provinces]
        return [{"label": f"{country} — All provinces", "value": f"{country}::all"}]
    
    # Home page stats callback - update when data loads or interval fires
    # Use only lightweight summary loads (no get_fresh_data) so the page loads quickly.
    # On first load (n_intervals <= 1) use only default country for fast first paint.
    def _global_home_stats(countries_override=None):
        if countries_override is not None:
            countries = countries_override
        else:
            countries = (list_countries_fresh() if callable(list_countries_fresh) else list_countries()) or list_countries() or [_country_name]
        total_access = total_noaccess = 0.0
        total_fac = 0
        # Precomputed: one blob read for all countries (no per-country blob calls)
        precomp = get_precomputed() if get_precomputed else None
        if isinstance(precomp, dict) and precomp and countries:
            for c in countries:
                s = precomp.get(c) if isinstance(precomp.get(c), dict) else None
                if s:
                    a, n, f = _sum_vals(s)
                    total_access += a
                    total_noaccess += n
                    total_fac += f
            total = total_access + total_noaccess
            # Only use precomputed result when we have population data; else fall back to per-country load
            if total > 0:
                access_pct = (100.0 * total_access / total) if total > 0 else 0.0
                return total_access, total_noaccess, access_pct, total_fac
        load_summary = load_world_summary_only if callable(load_world_summary_only) else None
        for c in countries:
            try:
                if load_summary:
                    summary = load_summary(c)
                else:
                    hp = load_home_pockets(c)
                    summary = (hp.get("summary") or {}) if isinstance(hp, dict) else None
                if isinstance(summary, dict):
                    a, n, f = _sum_vals(summary)
                    total_access += a
                    total_noaccess += n
                    total_fac += f
            except Exception:
                continue
        total = total_access + total_noaccess
        access_pct = (100.0 * total_access / total) if total > 0 else 0.0
        return total_access, total_noaccess, access_pct, total_fac

    @app.callback(
        Output("home-stats-strip", "children"),
        Output("data-refresh-interval", "disabled"),
        Output("app-ready", "data"),
        Input("url", "hash"),
        Input("data-refresh-interval", "n_intervals"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False,
    )
    def _update_home_stats(hash_value, n_intervals, country_value):
        """Update home page stats when data loads. Set app-ready=True when stats are loaded so page is shown."""
        from dash import html
        country = _norm_country(country_value)
        if not hash_value or hash_value == "#home":
            n = n_intervals if n_intervals is not None else 0
            # Use cached stats from data pockets (precomputed or world_summary/province_summary). Compute on first paint (n==0) and on interval.
            cache = (get_cached_world_stats(refresh=True) if callable(get_cached_world_stats) else None) or {}
            access = float(cache.get("access", 0))
            noaccess = float(cache.get("noaccess", 0))
            pct = float(cache.get("pct", 0))
            fac = int(cache.get("fac", 0) or 0)
            # When cache is empty or all zeros, try _global_home_stats (per-country loads)
            if (access == 0 and fac == 0) or not cache:
                ga, gn, gp, gf = _global_home_stats(countries_override=None)
                if ga > 0 or gf > 0:
                    access, noaccess, pct, fac = ga, gn, gp, gf
            # Last resort: load default country and show its stats so UI isn't stuck at 0
            used_default_fallback = False
            if access == 0 and fac == 0:
                try:
                    data = ensure_data_loaded(country=_country_name)
                    cs = data.get("_cached_stats") or {}
                    if cs:
                        access = float(cs.get("nat_access", 0) or 0)
                        noaccess = float(cs.get("nat_noaccess", 0) or 0)
                        pct = float(cs.get("tl_access_pct", 0) or 0)
                        fac = int(cs.get("nat_fac", 0) or 0)
                    if access == 0 and fac == 0:
                        access = float(_nat_access or 0)
                        noaccess = float(_nat_noaccess or 0)
                        pct = float(_tl_access_pct or 0)
                        fac = int(_nat_fac or 0)
                    if access > 0 or fac > 0:
                        used_default_fallback = True
                except Exception:
                    pass
            has_data = access > 0 or fac > 0
            disable_interval = has_data and (n_intervals or 0) >= 2
            strip = stat_strip(access, noaccess, pct, fac, variant="figma", label_suffix=" (world, 30 min driving)")
            source = cache.get("source") if isinstance(cache, dict) else None
            if used_default_fallback:
                source = "default_country_fallback"
            if source:
                label = "Default country only (world data unavailable)" if source == "default_country_fallback" else f"Stats from data pockets ({source})"
                strip = html.Div([
                    strip,
                    html.Div(label, style={"fontSize": "11px", "color": "#666", "marginTop": "4px"}),
                ])
            return strip, disable_interval, True
        fresh_data = get_fresh_data(country)
        cached_stats = fresh_data.get("_cached_stats", {})
        home_pockets = load_home_pockets(country)
        if home_pockets and isinstance(home_pockets, dict):
            summary = home_pockets.get("summary") or {}
            try:
                fresh_nat_access, fresh_nat_noaccess, fresh_nat_fac = _sum_vals(summary)
                fresh_total = fresh_nat_access + fresh_nat_noaccess
                fresh_access_pct = float(summary.get("access_pct", 0.0)) if fresh_total <= 0 else (
                    (100.0 * fresh_nat_access / fresh_total) if fresh_total > 0 else 0.0
                )
                has_data = fresh_nat_access > 0 or fresh_nat_fac > 0
                if has_data:
                    return stat_strip(
                        fresh_nat_access,
                        fresh_nat_noaccess,
                        fresh_access_pct,
                        fresh_nat_fac,
                        variant="figma",
                        label_suffix=" (30 min driving)"
                    ), has_data, True
            except Exception:
                pass
        
        if cached_stats:
            fresh_nat_access = cached_stats.get("nat_access", 0.0)
            fresh_nat_noaccess = cached_stats.get("nat_noaccess", 0.0)
            fresh_nat_fac = cached_stats.get("nat_fac", 0)
            fresh_access_pct = cached_stats.get("tl_access_pct", 0.0)
        else:
            fresh_province_summary = fresh_data["province_summary"]
            if len(fresh_province_summary) > 0 and "pop_with_access" in fresh_province_summary.columns:
                fresh_nat_access = float(fresh_province_summary["pop_with_access"].sum())
                fresh_nat_noaccess = float(fresh_province_summary["pop_without_access"].sum()) if "pop_without_access" in fresh_province_summary.columns else 0.0
                fresh_nat_fac = int(fresh_province_summary["facility_count"].sum()) if "facility_count" in fresh_province_summary.columns else 0
                fresh_total = fresh_nat_access + fresh_nat_noaccess
                fresh_access_pct = (100.0 * fresh_nat_access / fresh_total) if fresh_total > 0 else 0.0
            else:
                fresh_nat_access = _nat_access
                fresh_nat_noaccess = _nat_noaccess
                fresh_nat_fac = _nat_fac
                fresh_access_pct = _tl_access_pct

        if (fresh_nat_access + fresh_nat_noaccess) <= 0 and callable(get_country_aggregate_stats):
            try:
                ca, cn, cf, cp = get_country_aggregate_stats(country)
                if ca + cn > 0:
                    fresh_nat_access, fresh_nat_noaccess = ca, cn
                    fresh_nat_fac = max(int(fresh_nat_fac or 0), int(cf or 0))
                    fresh_access_pct = cp
            except Exception:
                pass
        
        has_data = fresh_nat_access > 0 or fresh_nat_fac > 0
        return stat_strip(fresh_nat_access, fresh_nat_noaccess, fresh_access_pct, fresh_nat_fac, variant="figma", label_suffix=" (30 min driving)"), has_data, True
    
    # World map callback - update when data loads or interval fires
    @app.callback(
        Output("world-graph", "figure"),
        Input("url", "hash"),
        Input("data-refresh-interval", "n_intervals"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False
    )
    def _update_world_map(hash_value, n_intervals, country_value):
        try:
            country = _norm_country(country_value)

            if not hash_value or hash_value == "#home":
                n = n_intervals if n_intervals is not None else 0
                # Build map when n>=1 so we don't do 25 boundary reads on first request (interval fires after 3s).
                if n == 0:
                    return no_update
                from shapely.geometry import Polygon, MultiPolygon
                GREEN_FILL = "rgba(0, 130, 0, 0.4)"
                GREEN_LINE = "#008200"
                all_countries = (list_countries_fresh() if callable(list_countries_fresh) else list_countries()) or list_countries() or [_country_name]
                # Cap to avoid heavy work (many GeoJSON reads)
                countries = all_countries[:25] if len(all_countries) > 25 else all_countries

                # Per-country stats: same chain as server world stats (precomputed → pockets → PMTS, etc.)
                precomp_summaries = get_precomputed() if get_precomputed else None
                def _country_stats(c):
                    try:
                        if callable(get_country_aggregate_stats):
                            acc, noacc, _f, pct = get_country_aggregate_stats(c)
                            return acc, noacc, pct
                        s = (precomp_summaries.get(c) if isinstance(precomp_summaries, dict) and isinstance(precomp_summaries.get(c), dict) else None)
                        if not s:
                            load_summary = load_world_summary_only if callable(load_world_summary_only) else None
                            if load_summary:
                                s = load_summary(c)
                            else:
                                hp = load_home_pockets(c)
                                s = (hp.get("summary") or {}) if isinstance(hp, dict) else None
                        if isinstance(s, dict):
                            acc, noacc, _f = _sum_vals(s)
                            total = acc + noacc
                            pct = (100.0 * acc / total) if total > 0 else 0.0
                            return acc, noacc, pct
                    except Exception:
                        pass
                    return 0.0, 0.0, 0.0

                fig = go.Figure()
                marker_lats, marker_lons, marker_labels = [], [], []
                marker_customdata = []
                get_boundary = load_world_map_boundary if callable(load_world_map_boundary) else None
                # Use only boundaries from boundaries-data (fast). Do not load home outline (large) per country.
                for c in countries:
                    acc, noacc, pct = _country_stats(c)
                    cd_str = [c, fmt_int(acc), fmt_int(noacc), f"{pct:.1f}"]
                    admin1_df = None
                    try:
                        if get_boundary:
                            admin1_df = get_boundary(c)
                    except Exception:
                        pass
                    # If no boundary (e.g. file too large), use country center for a marker so something shows
                    if admin1_df is None and c in country_centers:
                        lon, lat = country_centers[c]
                        marker_lons.append(float(lon))
                        marker_lats.append(float(lat))
                        marker_labels.append(c)
                        marker_customdata.append(cd_str)
                    try:
                        if admin1_df is not None and len(admin1_df) > 0 and hasattr(admin1_df, "geometry"):
                            try:
                                try:
                                    union = admin1_df.geometry.union_all() if hasattr(admin1_df.geometry, "union_all") else admin1_df.unary_union
                                except Exception:
                                    union = admin1_df.unary_union
                                if union is None or union.is_empty:
                                    raise ValueError("empty union")
                                geoms = list(union.geoms) if isinstance(union, MultiPolygon) else [union]
                                for poly in geoms:
                                    if isinstance(poly, Polygon) and not poly.is_empty and poly.exterior:
                                        xs = [float(x) for x, _ in poly.exterior.coords]
                                        ys = [float(y) for _, y in poly.exterior.coords]
                                        customdata = [cd_str] * len(xs)
                                        fig.add_trace(go.Scattergeo(
                                            lon=xs, lat=ys,
                                            mode="lines",
                                            line=dict(color=GREEN_LINE, width=2),
                                            fill="toself",
                                            fillcolor=GREEN_FILL,
                                            customdata=customdata,
                                            hovertemplate=(
                                                "<b>%{customdata[0]}</b><br>"
                                                "Population with access: %{customdata[1]}<br>"
                                                "Population without access: %{customdata[2]}<br>"
                                                "Accessibility: %{customdata[3]}%<br>"
                                                "<i>Click to view country</i><extra></extra>"
                                            ),
                                            name=c,
                                            showlegend=False,
                                        ))
                            except Exception:
                                try:
                                    minx, miny, maxx, maxy = admin1_df.total_bounds
                                    marker_lons.append(float((minx + maxx) / 2.0))
                                    marker_lats.append(float((miny + maxy) / 2.0))
                                    marker_labels.append(c)
                                    marker_customdata.append(cd_str)
                                except Exception:
                                    pass
                        # If no boundary from boundaries-data, skip (do not load heavy home outline)
                    except Exception:
                        continue
                if marker_lats and marker_lons:
                    fig.add_trace(go.Scattergeo(
                        lon=marker_lons, lat=marker_lats,
                        mode="markers",
                        marker=dict(size=12, color=GREEN_LINE, symbol="circle", line=dict(width=2, color="white")),
                        text=marker_labels,
                        customdata=marker_customdata,
                        hovertemplate=(
                            "<b>%{text}</b><br>"
                            "Population with access: %{customdata[1]}<br>"
                            "Population without access: %{customdata[2]}<br>"
                            "Accessibility: %{customdata[3]}%<br>"
                            "<i>Click to view country</i><extra></extra>"
                        ),
                        name="",
                        showlegend=False,
                    ))
                title_text = "All countries" if (marker_lats or fig.data) else "World map (loading…)"
                fig.update_layout(
                    title=dict(text=title_text, x=0.5, xanchor="center", font=dict(size=16)),
                    geo=dict(
                        showframe=False, showcoastlines=True, coastlinecolor="rgba(0,0,0,0.35)",
                        coastlinewidth=1, showland=True, landcolor="#b7c3d0", showocean=True,
                        oceancolor="#dfe8f2", projection=dict(type="natural earth", rotation=dict(lon=0, lat=0)),
                        bgcolor="rgba(0,0,0,0)", lataxis=dict(showgrid=False), lonaxis=dict(showgrid=False),
                    ),
                    margin=dict(l=0, r=0, t=40, b=0), paper_bgcolor="rgba(0,0,0,0)",
                    hovermode="closest",
                    clickmode="event+select",
                )
                return fig
        except Exception:
            # Return a valid figure so the client always gets an update and interval can keep firing
            try:
                fallback = go.Figure()
                fallback.update_layout(
                    title=dict(text="Map loading…", x=0.5, xanchor="center"),
                    geo=dict(showframe=False, showcoastlines=True, showland=True, landcolor="#b7c3d0", showocean=True, oceancolor="#dfe8f2", projection=dict(type="natural earth"), bgcolor="rgba(0,0,0,0)"),
                    margin=dict(l=0, r=0, t=40, b=0), paper_bgcolor="rgba(0,0,0,0)",
                )
                return fallback
            except Exception:
                return no_update

        try:
            fresh_data = get_fresh_data(country)
            fresh_admin1 = fresh_data.get("admin1")
            
            # If admin boundaries aren't available, return a safe world map
            if fresh_admin1 is None or len(fresh_admin1) == 0:
                fig = go.Figure()
                fig.update_layout(
                    geo=dict(
                        showframe=False, showcoastlines=True, coastlinecolor="rgba(0,0,0,0.35)",
                        coastlinewidth=1, showland=True, landcolor="#b7c3d0", showocean=True,
                        oceancolor="#dfe8f2", projection=dict(type="natural earth", rotation=dict(lon=0, lat=0)),
                        bgcolor="rgba(0,0,0,0)", lataxis=dict(showgrid=False), lonaxis=dict(showgrid=False),
                    ),
                    margin=dict(l=0, r=0, t=0, b=0), paper_bgcolor="rgba(0,0,0,0)",
                    hovermode="closest",
                    clickmode="event+select",
                    annotations=[dict(text="Loading world map data...", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)]
                )
                return fig
            
            # Create world map with Timor-Leste highlighted
            try:
                minx, miny, maxx, maxy = fresh_admin1.total_bounds
                center_lon = (minx + maxx) / 2.0
                center_lat = (miny + maxy) / 2.0
                
                # Fallback if bounds are invalid
                if not (pd.notna(center_lon) and pd.notna(center_lat)):
                    center_lon, center_lat = 125.7, -8.9
                
                fig = go.Figure()
                fig.add_trace(go.Scattergeo(
                    lon=[center_lon],
                    lat=[center_lat],
                    mode="markers",
                    marker=dict(size=20, color="#008200", symbol="circle"),
                    name=country,
                    hovertemplate=f"<b>{country}</b><extra></extra>"
                ))
                fig.update_layout(
                    geo=dict(
                        showframe=False, showcoastlines=True, coastlinecolor="rgba(0,0,0,0.35)",
                        coastlinewidth=1, showland=True, landcolor="#b7c3d0", showocean=True,
                        oceancolor="#dfe8f2", projection=dict(type="natural earth", rotation=dict(lon=center_lon, lat=center_lat)),
                        bgcolor="rgba(0,0,0,0)", lataxis=dict(showgrid=False), lonaxis=dict(showgrid=False),
                        center=dict(lon=center_lon, lat=center_lat), projection_scale=15
                    ),
                    margin=dict(l=0, r=0, t=0, b=0), paper_bgcolor="rgba(0,0,0,0)",
                    hovermode="closest",
                    clickmode="event+select",
                )
                return fig
            except Exception as e:
                print(f"Error creating world map: {e}")
                fig = go.Figure()
                fig.update_layout(
                    geo=dict(showframe=False, showcoastlines=True),
                    annotations=[dict(text="Error loading world map", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)]
                )
                return fig
        except Exception as e:
            print(f"World map callback failed: {e}")
            fig = go.Figure()
            fig.update_layout(
                geo=dict(showframe=False, showcoastlines=True),
                annotations=[dict(text="Error loading world map", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)]
            )
            return fig
    
    # Choropleth map callback - update when province changes or data loads
    @app.callback(
        Output("choropleth-graph", "figure"),
        Input("province-dropdown", "value"),
        Input("url", "hash"),
        Input("data-refresh-interval", "n_intervals"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False
    )
    def _update_choropleth_map(province, hash_value, n_intervals, country_value):
        import plotly.express as px
        import json
        
        country = _norm_country(country_value)
        fresh_data = get_fresh_data(country)
        fresh_admin1 = fresh_data["admin1"]
        fresh_choropleth_gdf = fresh_data["choropleth_gdf"]
        fresh_province_summary = fresh_data.get("province_summary", pd.DataFrame())
        # Ensure every admin1 region has a row and a color (no blanks): admin1 left-merge with summary, fill NaN
        if fresh_admin1 is not None and len(fresh_admin1) > 0 and "province" in fresh_admin1.columns:
            if fresh_province_summary is not None and len(fresh_province_summary) > 0 and "province" in fresh_province_summary.columns:
                merge_gdf = fresh_admin1[["province", "geometry"]].merge(
                    fresh_province_summary,
                    on="province",
                    how="left",
                )
                merge_gdf = merge_gdf.drop(columns=[c for c in merge_gdf.columns if c.endswith("_y")], errors="ignore")
                for col in ["pop_with_access", "pop_without_access", "total", "access_pct", "facility_count"]:
                    if col in merge_gdf.columns:
                        merge_gdf[col] = pd.to_numeric(merge_gdf[col], errors="coerce").fillna(0)
                if "total" not in merge_gdf.columns and "pop_with_access" in merge_gdf.columns and "pop_without_access" in merge_gdf.columns:
                    merge_gdf["total"] = merge_gdf["pop_with_access"] + merge_gdf["pop_without_access"]
                if "access_pct" not in merge_gdf.columns and "total" in merge_gdf.columns:
                    merge_gdf["access_pct"] = (100.0 * merge_gdf["pop_with_access"] / merge_gdf["total"]).fillna(0).replace([float("inf")], 0)
                import geopandas as gpd
                fresh_choropleth_gdf = gpd.GeoDataFrame(merge_gdf, geometry="geometry", crs=fresh_admin1.crs)
            elif fresh_choropleth_gdf is None or len(fresh_choropleth_gdf) == 0:
                fresh_choropleth_gdf = fresh_admin1.copy()
                for col in ["pop_with_access", "pop_without_access", "total", "access_pct", "facility_count"]:
                    fresh_choropleth_gdf[col] = 0.0
                fresh_choropleth_gdf["total"] = 0.0
        _CHORO_DIAG["last_call_ts"] = time.time()
        _CHORO_DIAG["admin1_count"] = len(fresh_admin1) if fresh_admin1 is not None else 0
        _CHORO_DIAG["choropleth_count"] = len(fresh_choropleth_gdf) if fresh_choropleth_gdf is not None else 0
        
        if len(fresh_choropleth_gdf) == 0 or len(fresh_admin1) == 0:
            fig = go.Figure()
            msg = "No summary data for this country." if (fresh_admin1 is not None and len(fresh_admin1) > 0) else "Loading map data..."
            fig.update_layout(
                xaxis=dict(visible=False), yaxis=dict(visible=False),
                annotations=[dict(text=msg, xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)]
            )
            _CHORO_DIAG["last_ok"] = False
            _CHORO_DIAG["last_error"] = "empty admin1/choropleth"
            return fig
        
        try:
            province = province or "all"
            GREEN_SCALE = [
                [0.00, "#005c00"], [0.20, "#227d22"], [0.40, "#008200"],
                [0.60, "#4faa4f"], [0.80, "#339b33"], [1.00, "#8ac68a"],
            ]
            
            choropleth_geojson = json.loads(fresh_choropleth_gdf.to_json())
            for f in choropleth_geojson["features"]:
                f["id"] = f["properties"]["province"]
            
            minx, miny, maxx, maxy = fresh_admin1.total_bounds
            map_center = {"lat": float((miny + maxy) / 2.0), "lon": float((minx + maxx) / 2.0)}
            use_mapbox = os.getenv("USE_MAPBOX_STYLE", "0") == "1"
            if use_mapbox:
                fig = px.choropleth_mapbox(
                    fresh_choropleth_gdf,
                    geojson=choropleth_geojson,
                    locations="province",
                    featureidkey="properties.province",
                    color="access_pct",
                    hover_name=None,
                    hover_data={},
                    color_continuous_scale=GREEN_SCALE,
                    mapbox_style="open-street-map",
                    center=map_center,
                    zoom=6.8,
                    opacity=0.85,
                )
                
                fig.update_layout(
                    margin={"r": 0, "t": 0, "l": 0, "b": 0},
                    paper_bgcolor="rgba(0,0,0,0)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    coloraxis_showscale=False,
                    clickmode="event+select",
                )
            else:
                fig = px.choropleth(
                    fresh_choropleth_gdf,
                    geojson=choropleth_geojson,
                    locations="province",
                    featureidkey="properties.province",
                    color="access_pct",
                    hover_name=None,
                    hover_data={},
                    color_continuous_scale=GREEN_SCALE,
                )
                fig.update_geos(
                    fitbounds="locations",
                    center=map_center,
                    showframe=False,
                    showcoastlines=False,
                    showland=True,
                    landcolor="#eef2f7",
                    bgcolor="rgba(0,0,0,0)",
                )
                fig.update_layout(
                    margin={"r": 0, "t": 0, "l": 0, "b": 0},
                    paper_bgcolor="rgba(0,0,0,0)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    coloraxis_showscale=False,
                    clickmode="event+select",
                )
            
            if "access_pct" in fresh_choropleth_gdf.columns:
                fresh_choropleth_gdf = fresh_choropleth_gdf.copy()
                fresh_choropleth_gdf["__prov__"] = fresh_choropleth_gdf["province"]
                fresh_choropleth_gdf["__acc__"] = pd.to_numeric(fresh_choropleth_gdf["access_pct"], errors="coerce").fillna(0.0)
                fresh_choropleth_gdf["__pop__"] = pd.to_numeric(fresh_choropleth_gdf["total"], errors="coerce").fillna(0.0) if "total" in fresh_choropleth_gdf.columns else 0.0
                fresh_choropleth_gdf["__fac__"] = pd.to_numeric(fresh_choropleth_gdf["facility_count"], errors="coerce").fillna(0.0) if "facility_count" in fresh_choropleth_gdf.columns else 0.0
                
                fig.update_traces(
                    customdata=fresh_choropleth_gdf[["__prov__", "__acc__", "__pop__", "__fac__"]].to_numpy(),
                    hovertemplate=(
                        "<b>%{customdata[0]}</b><br>"
                        "%{customdata[1]:.1f}% with access (30 min driving)<br>"
                        "Population: %{customdata[2]:,.0f}<br>"
                        "Facilities: %{customdata[3]:,.0f}<extra></extra>"
                    ),
                    marker_line_width=0.8,
                    marker_line_color="rgba(60,60,60,0.6)"
                )
            try:
                vals = pd.to_numeric(fresh_choropleth_gdf["access_pct"], errors="coerce").dropna()
                if len(vals):
                    _CHORO_DIAG["access_pct_min"] = float(vals.min())
                    _CHORO_DIAG["access_pct_max"] = float(vals.max())
            except Exception:
                _CHORO_DIAG["access_pct_min"] = None
                _CHORO_DIAG["access_pct_max"] = None
            _CHORO_DIAG["last_ok"] = True
            _CHORO_DIAG["last_error"] = None
            return fig
        except Exception as e:
            print(f"Error updating choropleth map: {e}")
            import traceback
            traceback.print_exc()
            _CHORO_DIAG["last_ok"] = False
            _CHORO_DIAG["last_error"] = str(e)
            fig = go.Figure()
            fig.update_layout(
                xaxis=dict(visible=False), yaxis=dict(visible=False),
                annotations=[dict(text="Error loading map", xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False)]
            )
            return fig
    
    # Map frame (PyDeck) and related UI callbacks
    @app.callback(
        Output("choropleth-graph", "style"),
        Output("map-frame", "srcDoc"),
        Output("map-frame", "style"),
        Output("map-frame", "key"),
        Output("country-map-wrap", "style"),
        Output("planner-card", "style"),
        Output("dist-group", "style"),
        Input("province-dropdown", "value"),
        Input("mode-dd", "value"),
        Input("time-radio", "value"),
        Input("dist-radio", "value"),
        Input("new-facilities-input", "value"),
        Input("recommend-btn", "n_clicks"),
        Input("data-refresh-interval", "n_intervals"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False
    )
    def _update_map_display(province, mode, time_sec, dist_km, n_new, recommend_clicks, n_intervals, country_value):
        country = _norm_country(country_value)
        fresh_data = get_fresh_data(country)
        fresh_admin1 = fresh_data["admin1"]
        fresh_current_fac = fresh_data["current_fac"]
        fresh_pop_all = fresh_data["pop_all"]
        
        province = _norm_province(province) or "all"
        mode = (mode or "driving").lower()
        
        # Default: show choropleth, hide PyDeck
        choropleth_style = {"display": "block", "height": "88vh", "width": "100%"}
        map_frame_style = {"display": "none", "width": "100%", "height": "88vh", "border": "none", "backgroundColor": "#FFFFFF"}
        map_frame_key = "deck-initial"
        map_wrap_style = {"width": "100%", "padding": "12px 12px 12px", "background": "#FFFFFF",
                          "display": "grid", "gridTemplateColumns": "1fr", "gap": "12px", "alignItems": "start"}
        planner_style = {"display": "none", "height": "88vh", "borderRadius": "14px",
                        "border": "1px solid rgba(0,0,0,0.10)", "background": "#ffffff",
                        "boxShadow": "0 2px 12px rgba(0,0,0,0.08)", "overflowY": "auto",
                        "overflowX": "hidden", "padding": "14px"}
        dist_group_style = {"display": "flex", "gap": "16px", "alignItems": "end", "marginTop": "10px"}
        
        # If province is selected (not "all"), show PyDeck map
        if province != "all" and len(fresh_admin1) > 0:
            try:
                province_boundary = fresh_admin1[fresh_admin1["province"] == province]
                if len(province_boundary) > 0:
                    proposed_points = _proposed_points_for(province, mode, time_sec, dist_km, n_new or 0, country)
                    deck_html = generate_province_deck(
                        province, province_boundary,
                        mode=mode,
                        time_sec=time_sec,
                        dist_km=dist_km,
                        proposed_points=proposed_points,
                        current_fac_data=fresh_current_fac,
                        pop_all_data=fresh_pop_all,
                        country=country,
                    )
                    choropleth_style = {"display": "none", "height": "88vh", "width": "100%"}
                    map_frame_style = {"display": "block", "width": "100%", "height": "88vh", "border": "none", "backgroundColor": "#FFFFFF"}
                    map_frame_key = f"deck-{country}-{province}-{mode}-{time_sec}-{dist_km}-{n_new}"
                    map_wrap_style = {"width": "100%", "padding": "12px 12px 12px", "background": "#FFFFFF",
                                      "display": "grid", "gridTemplateColumns": "1fr 360px", "gap": "12px", "alignItems": "start"}
                    planner_style = {"display": "block", "height": "88vh", "borderRadius": "14px",
                                      "border": "1px solid rgba(0,0,0,0.10)", "background": "#ffffff",
                                      "boxShadow": "0 2px 12px rgba(0,0,0,0.08)", "overflowY": "auto",
                                      "overflowX": "hidden", "padding": "14px"}
                    if mode == "walking":
                        dist_group_style = {"display": "none"}
                    return choropleth_style, deck_html, map_frame_style, map_frame_key, map_wrap_style, planner_style, dist_group_style
            except Exception as e:
                print(f"Error generating PyDeck map: {e}")
                import traceback
                traceback.print_exc()
        
        return choropleth_style, "", map_frame_style, map_frame_key, map_wrap_style, planner_style, dist_group_style
    
    # Admin table, legend, and threshold radio buttons callback
    @app.callback(
        Output("chloro-legend", "style"),
        Output("legend-max", "children"),
        Output("legend-mid", "children"),
        Output("legend-min", "children"),
        Output("admin-table", "columns"),
        Output("admin-table", "data"),
        Output("country-table-section", "style"),
        Input("province-dropdown", "value"),
        Input("page-mode", "data"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False
    )
    def _update_legend_and_table(province, page_mode, country_value):
        from dash import html, dash_table as dt
        try:
            country = _norm_country(country_value)
            fresh_data = get_fresh_data(country)
            fresh_choropleth_gdf = fresh_data["choropleth_gdf"]
            fresh_province_summary = fresh_data["province_summary"]
            
            province = _norm_province(province) or "all"
            
            # Legend visibility
            if province == "all" and len(fresh_choropleth_gdf) > 0 and page_mode != "province":
                legend_style = {"position": "absolute", "right": "22px", "bottom": "22px", "background": "#ffffff",
                               "padding": "14px 16px", "borderRadius": "10px", "boxShadow": "0 2px 12px rgba(0,0,0,0.12)",
                               "color": "#0c0a09", "fontSize": "14px", "display": "block", "zIndex": 10,
                               "minWidth": "160px", "border": "1px solid rgba(0,0,0,0.12)"}
                
                if "access_pct" in fresh_choropleth_gdf.columns:
                    max_val = float(fresh_choropleth_gdf["access_pct"].max())
                    min_val = float(fresh_choropleth_gdf["access_pct"].min())
                    mid_val = (max_val + min_val) / 2.0
                    legend_max = html.Div(f"{max_val:.1f}%", style={"fontWeight": 700, "fontSize": "13px"})
                    legend_mid = html.Div(f"{mid_val:.1f}%", style={"fontWeight": 600, "fontSize": "12px"})
                    legend_min = html.Div(f"{min_val:.1f}%", style={"fontWeight": 700, "fontSize": "13px"})
                else:
                    legend_max = html.Div("100%", style={"fontWeight": 700, "fontSize": "13px"})
                    legend_mid = html.Div("50%", style={"fontWeight": 600, "fontSize": "12px"})
                    legend_min = html.Div("0%", style={"fontWeight": 700, "fontSize": "13px"})
            else:
                legend_style = {"display": "none"}
                legend_max = ""
                legend_mid = ""
                legend_min = ""
            
            # Admin table
            if province == "all" and len(fresh_province_summary) > 0 and page_mode != "province":
                df = fresh_province_summary.copy()
                needed = ["province", "pop_with_access", "pop_without_access", "total", "access_pct", "facility_count", "area_km2"]
                for col in needed:
                    if col not in df.columns:
                        df[col] = 0
                df = df[needed].sort_values("province")
                df.insert(0, "NO", range(1, len(df) + 1))
                df.rename(
                    columns={
                        "province": "ADMINISTRATIVE UNIT",
                        "total": "POPULATION",
                        "access_pct": "HEALTH ACCESSIBILITY (%)",
                        "facility_count": "FACILITIES",
                        "area_km2": "AREA (KM²)",
                        "pop_with_access": "POP WITH ACCESS",
                        "pop_without_access": "POP WITHOUT ACCESS",
                    },
                    inplace=True,
                )
                for col in ["POPULATION", "FACILITIES", "POP WITH ACCESS", "POP WITHOUT ACCESS"]:
                    df[col] = df[col].apply(fmt_int)
                df["HEALTH ACCESSIBILITY (%)"] = df["HEALTH ACCESSIBILITY (%)"].map(lambda v: f"{float(v):.2f} %")
                df["AREA (KM²)"] = df["AREA (KM²)"].map(lambda v: f"{float(v):,.2f}")
                columns = [{"name": c, "id": c} for c in df.columns]
                table_data = df.to_dict("records")
                table_style = {"background": "#FFFFFF", "paddingTop": "8px", "paddingBottom": "32px", "display": "block"}
            else:
                columns = []
                table_data = []
                table_style = {"display": "none"}
            
            return legend_style, legend_max, legend_mid, legend_min, columns, table_data, table_style
        except Exception:
            return {"display": "none"}, "", "", "", [], [], {"display": "none"}
    
    # Province page: list facilities available in the selected province
    @app.callback(
        Output("province-facilities-section", "children"),
        Input("province-dropdown", "value"),
        Input("page-mode", "data"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False
    )
    def _update_province_facilities_list(province, page_mode, country_value):
        from dash import html, dash_table as dt
        import geopandas as gpd
        if page_mode != "province" or not province or province == "all":
            return []
        country = _norm_country(country_value)
        try:
            fresh_data = get_fresh_data(country)
            current_fac = fresh_data.get("current_fac")
            admin1 = fresh_data.get("admin1")
            if current_fac is None or len(current_fac) == 0 or admin1 is None or len(admin1) == 0:
                return html.Div("No facility data for this province.", style={"fontSize": "14px", "color": INK})
            province = _norm_province(province)
            admin1_clean = admin1[["province", "geometry"]].copy()
            for c in ("index_left", "index_right"):
                if c in admin1_clean.columns:
                    admin1_clean.drop(columns=[c], inplace=True, errors="ignore")
            fac_joined = gpd.sjoin(
                current_fac.copy(),
                admin1_clean,
                how="left",
                predicate="within"
            )
            fac_in_prov = fac_joined[fac_joined["province"] == province].copy()
            for c in ("index_left", "index_right"):
                if c in fac_in_prov.columns:
                    fac_in_prov.drop(columns=[c], inplace=True, errors="ignore")
            n = len(fac_in_prov)
            if n == 0:
                return html.Div(f"No facilities in {province}.", style={"fontSize": "14px", "color": INK})
            name_col = None
            for c in ["name", "NAME", "Name", "facility_name", "amenity"]:
                if c in fac_in_prov.columns:
                    name_col = c
                    break
            if name_col:
                rows = fac_in_prov[name_col].fillna("—").astype(str).tolist()
            else:
                rows = [f"Facility {i+1}" for i in range(n)]
            header = html.Div(
                [html.Strong("Facilities in this province: "), html.Span(f"{n} facility(ies)", style={"fontWeight": 600})],
                style={"marginBottom": "8px", "fontSize": "16px", "color": INK}
            )
            list_items = [html.Li(r, style={"marginBottom": "4px"}) for r in (rows[:50] if len(rows) > 50 else rows)]
            if len(rows) > 50:
                list_items.append(html.Li(f"... and {len(rows) - 50} more", style={"opacity": 0.8}))
            return html.Div(
                [header, html.Ul(list_items, style={"margin": "0", "paddingLeft": "20px", "maxHeight": "200px", "overflowY": "auto"})],
                style={"background": "#f8fafc", "borderRadius": "10px", "padding": "12px 14px", "border": "1px solid rgba(0,0,0,0.08)"}
            )
        except Exception as e:
            return html.Div(f"Could not load facilities: {e}", style={"fontSize": "14px", "color": "#b91c1c"})
    
    # Threshold radio buttons callback - exclusive thresholds
    @app.callback(
        Output("time-radio", "value"),
        Output("dist-radio", "value"),
        Input("mode-dd", "value"),
        Input("time-radio", "value"),
        Input("dist-radio", "value"),
        prevent_initial_call=False
    )
    def _exclusive_thresholds(mode, time_val, dist_val):
        trig = callback_context.triggered[0]["prop_id"].split(".")[0] if callback_context.triggered else None
        
        if (mode or "").lower() == "walking":
            return (time_val or 1800), None
        
        if trig == "dist-radio":
            return None, (dist_val if dist_val is not None else 5)
        if trig == "time-radio":
            return (time_val if time_val is not None else 1800), None
        if trig == "mode-dd":
            return 1800, None
        
        return (time_val if time_val is not None else 1800), (None if time_val is not None else dist_val)
    
    # Pareto graph callback - updated to sync inputs
    @app.callback(
        Output("pareto-graph", "figure"),
        Output("pareto-note", "children"),
        Output("target-access-input", "value"),
        Output("new-facilities-input", "value"),
        Input("province-dropdown", "value"),
        Input("mode-dd", "value"),
        Input("time-radio", "value"),
        Input("dist-radio", "value"),
        Input("new-facilities-input", "value"),
        Input("target-access-input", "value"),
        Input("country-dropdown", "value"),
        prevent_initial_call=False
    )
    def _update_pareto_graph(province, mode, time_sec, dist_km, n_new, target_pct, country_value):
        from dash import html
        province = _norm_province(province) or "all"
        country = _norm_country(country_value)
        fresh_pareto_df = load_pareto_pocket(province, country=country)
        mode = (mode or "driving").lower()
        
        if province == "all":
            return _empty_pareto_fig(), "National view: choose a province to render the Pareto curve.", target_pct, n_new
        
        if mode != "driving":
            return _empty_pareto_fig("Pareto available for Driving only."), "Switch to Driving to view the curve.", target_pct, n_new
        
        rtype, rval = _active_metric(time_sec, dist_km)
        if rtype is None:
            return _empty_pareto_fig("Pick either a time OR a distance (not both)."), "Select one metric to plot the curve.", target_pct, n_new
        
        if fresh_pareto_df is None or len(fresh_pareto_df) == 0:
            return _empty_pareto_fig("Pareto dataset not loaded."), "pareto_df is empty or missing.", target_pct, n_new
        
        df = fresh_pareto_df.copy()
        df = df[
            (df["province"].astype(str).str.strip() == str(province)) &
            (df["profile"].astype(str).str.lower() == "driving") &
            (df["range_type"].astype(str).str.lower() == rtype) &
            (pd.to_numeric(df["range_value"], errors="coerce") == float(rval))
        ].copy()
        
        if df.empty:
            return _empty_pareto_fig("No data for the selected metric."), "No rows matched these filters.", target_pct, n_new
        
        df["num_facilities"] = pd.to_numeric(df["num_facilities"], errors="coerce")
        df["coverage_pct"] = pd.to_numeric(df["coverage_pct"], errors="coerce")
        df = df.dropna(subset=["num_facilities", "coverage_pct"]).sort_values("num_facilities")
        if df.empty:
            return _empty_pareto_fig("No numeric data to plot."), "Filtered dataset has no numeric points.", target_pct, n_new
        
        baseline = float(df["num_facilities"].iloc[0])
        max_x = max(1, int(df["num_facilities"].max()))
        
        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=df["num_facilities"],
            y=df["coverage_pct"],
            mode="lines",
            name="Pareto",
            hovertemplate="Facilities: %{x}<br>Access: %{y:.1f}%<extra></extra>",
        ))
        fig.update_layout(
            template="plotly_white",
            paper_bgcolor="#ffffff",
            plot_bgcolor="#ffffff",
            margin=dict(l=54, r=20, t=18, b=50),
            xaxis_title="Number of Healthcare Facilities",
            yaxis_title="Population with access (%)",
            xaxis=dict(range=[0, max_x], rangemode="tozero", showline=True, zeroline=True),
            yaxis=dict(range=[0, 100], rangemode="tozero", showline=True, zeroline=True),
            height=420,
            uirevision="pareto-lock",
        )
        
        trig = callback_context.triggered[0]["prop_id"].split(".")[0] if callback_context.triggered else None
        note = "Adjust inputs to select a point."
        target_out = target_pct
        n_new_out = n_new
        
        sel = None
        try:
            if trig == "new-facilities-input" and n_new is not None and float(n_new) >= 0:
                target_total = baseline + float(n_new)
                match = df.loc[df["num_facilities"] == target_total]
                if not match.empty:
                    sel = match.iloc[0]
                    target_out = round(float(sel["coverage_pct"]), 1)
            
            elif trig == "target-access-input" and target_pct is not None and float(target_pct) >= 0:
                cutoff = float(target_pct)
                under = df[df["coverage_pct"] <= cutoff]
                sel = under.iloc[under["coverage_pct"].argmax()] if not under.empty else df.iloc[0]
                n_new_out = max(0, int(round(float(sel["num_facilities"] - baseline))))
            
            else:
                if n_new is not None and float(n_new) > 0:
                    target_total = baseline + float(n_new)
                    match = df.loc[df["num_facilities"] == target_total]
                    if not match.empty:
                        sel = match.iloc[0]
                        target_out = round(float(sel["coverage_pct"]), 1)
                elif target_pct is not None and float(target_pct) > 0:
                    cutoff = float(target_pct)
                    under = df[df["coverage_pct"] <= cutoff]
                    sel = under.iloc[under["coverage_pct"].argmax()] if not under.empty else df.iloc[0]
                    n_new_out = max(0, int(round(float(sel["num_facilities"] - baseline))))
        except Exception:
            sel = None
        
        if sel is not None:
            fig.add_trace(go.Scatter(
                x=[sel["num_facilities"]],
                y=[sel["coverage_pct"]],
                mode="markers",
                marker=dict(size=10),
                name="Selected",
                hovertemplate="Selected<br>Facilities: %{x}<br>Access: %{y:.1f}%<extra></extra>",
            ))
            note = f"Selected: {int(sel['num_facilities'])} facilities → {float(sel['coverage_pct']):.1f}% access."
        
        return fig, note, target_out, n_new_out
    
    # Info modal callback
    @app.callback(
        Output("info-modal-overlay", "style"),
        Output("info-modal-body", "children"),
        Output("info-tab-data", "style"),
        Output("info-tab-method", "style"),
        Output("info-modal-tab", "data"),
        Input("menu-data-sources", "n_clicks"),
        Input("menu-methodology", "n_clicks"),
        Input("home-data-sources", "n_clicks"),
        Input("home-methodology", "n_clicks"),
        Input("info-tab-data", "n_clicks"),
        Input("info-tab-method", "n_clicks"),
        Input("info-modal-close", "n_clicks"),
        State("info-modal-tab", "data"),
        prevent_initial_call=True,
    )
    def _info_modal_controller(ms_ds, ms_m, hs_ds, hs_m, tab_ds, tab_m, close_n, current_tab):
        from dash import html
        from .ui_components import _overlay_style, _MODAL_BODY_STYLE, _TAB_BTN_BASE
        
        trig = callback_context.triggered[0]["prop_id"].split(".")[0] if callback_context.triggered else None
        
        tab = (current_tab or "data-sources")
        is_open = True
        
        if trig == "info-modal-close":
            is_open = False
        elif trig in ("menu-data-sources", "home-data-sources", "info-tab-data"):
            tab = "data-sources"
            is_open = True
        elif trig in ("menu-methodology", "home-methodology", "info-tab-method"):
            tab = "methodology"
            is_open = True
        
        active = {**_TAB_BTN_BASE, "borderBottom": f"3px solid {GREEN_PRIMARY}"}
        inactive = {**_TAB_BTN_BASE, "borderBottom": "3px solid transparent", "opacity": 0.70}
        
        data_style = active if tab == "data-sources" else inactive
        meth_style = active if tab == "methodology" else inactive
        
        if tab == "methodology":
            body_content = html.Div([
                html.H3("Methodology", style={"fontWeight": 800, "fontSize": "20px", "marginBottom": "16px", "color": INK}),
                html.P([
                    "A three-stage Airflow pipeline processes healthcare accessibility data:",
                ], style={"marginBottom": "12px", "lineHeight": "1.6", "color": INK}),
                html.Ol([
                    html.Li("Data Fetching: Retrieves OpenStreetMap healthcare facilities, GADM administrative boundaries, and WorldPop population estimates."),
                    html.Li("Accessibility Analysis: Uses OpenRouteService to compute isochrones and determine population coverage within travel thresholds."),
                    html.Li("Optimization: Applies maximum-coverage optimization algorithms to recommend new facility locations."),
                ], style={"marginLeft": "20px", "lineHeight": "1.8", "color": INK}),
                html.P([
                    "Outputs are persisted to Azure Blob Storage for visualization in this dashboard.",
                ], style={"marginTop": "16px", "lineHeight": "1.6", "color": INK}),
            ])
        else:
            body_content = html.Div([
                html.H3("Data Sources", style={"fontWeight": 800, "fontSize": "20px", "marginBottom": "16px", "color": INK}),
                html.P([
                    "This dashboard combines open datasets to quantify healthcare access:",
                ], style={"marginBottom": "12px", "lineHeight": "1.6", "color": INK}),
                html.Ul([
                    html.Li([
                        html.Strong("OpenStreetMap: "),
                        "Healthcare facility locations and attributes."
                    ]),
                    html.Li([
                        html.Strong("GADM: "),
                        "Administrative boundaries for geographic units."
                    ]),
                    html.Li([
                        html.Strong("WorldPop: "),
                        "Population estimates at high spatial resolution."
                    ]),
                ], style={"marginLeft": "20px", "lineHeight": "1.8", "color": INK}),
                html.P([
                    "All datasets are processed to calculate population coverage within chosen travel thresholds (time or distance).",
                ], style={"marginTop": "16px", "lineHeight": "1.6", "color": INK}),
            ])
        
        return _overlay_style(is_open), body_content, data_style, meth_style, tab
    
    # NOTE: Removed duplicate navigation callback to avoid duplicate outputs.
