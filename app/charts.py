"""Plotly figures for the app.

THE RULE BOTH FIGURES FOLLOW: AN EXCLUDED WELL IS DRAWN, NEVER DROPPED.

A curve fitted to a shortened series looks exactly like a curve fitted to a
complete one. If the app simply omitted excluded wells, a reader could not
tell that anything had been removed, and silent exclusion is the single most
dangerous thing a screening app can do -- it invents drug effect that is not
there. So excluded wells appear as hollow red markers with the reason on
hover, and the viewer judges for themselves.

The fitted line is evaluated from the parameters STORED in dose_response,
using the pipeline's own `four_param_logistic`. The app never refits anything,
so a curve on screen cannot disagree with the row in the table beneath it.
"""

from __future__ import annotations

import numpy as np
import plotly.graph_objects as go

from pipeline.fit import four_param_logistic
from pipeline.validation import well_grid

INCLUDED = "#2563eb"
EXCLUDED = "#dc2626"
FLAGGED = "#d97706"     # amber: doubted by a person, still in the calculations
FIT_LINE = "#111827"


def plate_heatmap(wells, *, value_col: str, title: str) -> go.Figure:
    """16x24 plate map, with excluded wells outlined in red.

    Rows run A at the top to P at the bottom, the way a plate sits on the
    bench and the way the reader exports it, so a technician comparing the
    screen to the physical plate is not mentally flipping it.
    """
    # Plate dimensions come from config, like every parser's do, so a lab
    # moving to another plate format changes one file rather than finding
    # the heatmap quietly truncated.
    rows, _, n_cols = well_grid()
    cols = list(range(1, n_cols + 1))

    grid = np.full((len(rows), len(cols)), np.nan)
    hover = [["" for _ in cols] for _ in rows]
    excluded_x, excluded_y = [], []
    flagged_x, flagged_y = [], []

    row_index = {r: i for i, r in enumerate(rows)}
    for record in wells.to_dict("records"):
        i = row_index.get(record["well_row"])
        j = record["well_col"] - 1
        if i is None or not 0 <= j < len(cols):
            continue
        value = record.get(value_col)
        grid[i][j] = np.nan if value is None else value

        compound = record.get("compound") or record.get("well_type") or "-"
        conc = record.get("concentration_um")
        dose = f"{conc:g} µM" if conc else "—"
        raw = record.get("raw_rlu")
        viability = record.get("viability_pct")
        token = record.get("token")
        lines = [
            f"<b>{record['well']}</b>  ({record.get('well_type', '')})",
            f"compound: {compound}",
            f"dose: {dose}",
            f"raw: {'—' if raw is None else f'{raw:,.0f}'} RLU"
            + (f"  [{token}]" if token else ""),
            f"viability: {'—' if viability is None else f'{viability:.1f}%'}",
        ]
        if record.get("is_excluded"):
            lines.append(
                f"<b style='color:#dc2626'>EXCLUDED</b>: "
                f"{record.get('exclusion_reason') or 'no reason recorded'}")
            excluded_x.append(record["well_col"])
            excluded_y.append(record["well_row"])
        flag = record.get("flag_reason")
        if isinstance(flag, str) and flag:
            lines.append(f"<b style='color:{FLAGGED}'>FLAGGED</b> "
                         f"(still in the calculations): {flag}")
            flagged_x.append(record["well_col"])
            flagged_y.append(record["well_row"])
        hover[i][j] = "<br>".join(lines)

    figure = go.Figure(go.Heatmap(
        z=grid, x=cols, y=rows, customdata=hover,
        hovertemplate="%{customdata}<extra></extra>",
        colorscale="Viridis", colorbar=dict(title=value_col.replace("_", " ")),
    ))

    if excluded_x:
        # Drawn ON TOP of the heatmap rather than blanked out of it: the
        # reading is still visible, and so is the fact that it was excluded.
        figure.add_trace(go.Scatter(
            x=excluded_x, y=excluded_y, mode="markers",
            marker=dict(symbol="square-open", size=13, color=EXCLUDED,
                        line=dict(width=2.5)),
            name="excluded", hoverinfo="skip", showlegend=True,
        ))
    if flagged_x:
        figure.add_trace(go.Scatter(
            x=flagged_x, y=flagged_y, mode="markers",
            marker=dict(symbol="diamond-open", size=11, color=FLAGGED,
                        line=dict(width=2.5)),
            name="flagged (kept)", hoverinfo="skip", showlegend=True,
        ))

    figure.update_layout(
        title=title, height=560,
        xaxis=dict(title="column", side="top", dtick=1, showgrid=False),
        yaxis=dict(title="row", autorange="reversed", showgrid=False),
        margin=dict(l=50, r=20, t=90, b=30),
        legend=dict(orientation="h", yanchor="bottom", y=-0.12),
    )
    return figure


def dose_response(points, curve, *, title: str) -> go.Figure:
    """Individual wells plus the stored fit, on a log concentration axis.

    Points are individual wells, not per-dose means, because that is what the
    pipeline fitted. Showing means here while fitting wells there would make
    the picture disagree with the number.
    """
    figure = go.Figure()

    kept = points[~points["is_excluded"]]
    dropped = points[points["is_excluded"]]

    if not kept.empty:
        figure.add_trace(go.Scatter(
            x=kept["concentration_um"], y=kept["viability_pct"],
            mode="markers", name="wells in the fit",
            marker=dict(size=9, color=INCLUDED, opacity=0.75),
            customdata=kept[["well", "plate_barcode"]].to_numpy(),
            hovertemplate=("%{customdata[0]} on %{customdata[1]}<br>"
                           "%{x:.4g} µM<br>%{y:.1f}% viability<extra></extra>"),
        ))

    if not dropped.empty:
        figure.add_trace(go.Scatter(
            x=dropped["concentration_um"], y=dropped["viability_pct"],
            mode="markers", name="excluded (not fitted)",
            marker=dict(size=11, color=EXCLUDED, symbol="x-open",
                        line=dict(width=2)),
            customdata=dropped[["well", "exclusion_reason"]].to_numpy(),
            hovertemplate=("%{customdata[0]} — EXCLUDED<br>"
                           "%{customdata[1]}<br>%{x:.4g} µM<br>"
                           "%{y:.1f}% viability<extra></extra>"),
        ))

    if "flag_reason" in points:
        flagged = points[points["flag_reason"].notna()
                         & (points["flag_reason"] != "")]
        if not flagged.empty:
            # A ring around the point, not a replacement for it: a flagged
            # well is still in the fit, and the plot must say both things.
            figure.add_trace(go.Scatter(
                x=flagged["concentration_um"], y=flagged["viability_pct"],
                mode="markers", name="flagged (still fitted)",
                marker=dict(size=17, color="rgba(0,0,0,0)", symbol="circle",
                            line=dict(width=2.5, color=FLAGGED)),
                customdata=flagged[["well", "flag_reason"]].to_numpy(),
                hovertemplate=("%{customdata[0]} — FLAGGED, still fitted<br>"
                               "%{customdata[1]}<br>%{x:.4g} µM<br>"
                               "%{y:.1f}% viability<extra></extra>"),
            ))

    if curve is not None and _fittable(curve):
        low = float(points["concentration_um"].min())
        high = float(points["concentration_um"].max())
        xs = np.logspace(np.log10(low), np.log10(high), 200)
        ys = four_param_logistic(
            np.log10(xs), float(curve["fit_top_pct"]),
            float(curve["fit_bottom_pct"]),
            float(np.log10(curve["ic50_relative_um"])),
            float(curve["hill_slope"]))
        figure.add_trace(go.Scatter(
            x=xs, y=ys, mode="lines", name="fitted 4PL",
            line=dict(color=FIT_LINE, width=2), hoverinfo="skip"))

    figure.add_hline(y=50, line=dict(color="#9ca3af", width=1, dash="dot"),
                     annotation_text="50% viability",
                     annotation_position="right")

    # The reported IC50, but ONLY when it is a measurement. A censored row
    # holds the range bound, and drawing a line there would present the edge
    # of the tested range as though the drug had been shown to act at it.
    if (curve is not None and curve.get("ic50_qualifier") == "="
            and curve.get("ic50_um")):
        figure.add_vline(
            x=float(curve["ic50_um"]),
            line=dict(color=FIT_LINE, width=1, dash="dash"),
            annotation_text=f"IC50 {float(curve['ic50_um']):.4g} µM",
            annotation_position="top")

    figure.update_layout(
        title=title, height=480,
        xaxis=dict(title="concentration (µM, log scale)", type="log"),
        yaxis=dict(title="viability (% of vehicle)",
                   range=y_range(points["viability_pct"])),
        margin=dict(l=60, r=30, t=70, b=50),
        legend=dict(orientation="h", yanchor="bottom", y=-0.3),
        hovermode="closest",
    )
    return figure


def y_range(values) -> list[float]:
    """Axis bounds that always contain every point.

    A fixed 0-125 axis would draw 24 wells in this batch off the top of the
    figure -- viability reaches 200% where a well is brighter than twice the
    vehicle median. An invisible measurement is a deleted one as far as the
    reader is concerned, and hiding wells above 100% is exactly the bias that
    makes an inert drug look as though it killed something. So the axis
    stretches to the data instead of the data being cropped to the axis.
    """
    floor, ceiling = -5.0, 110.0
    try:
        observed_high = float(max(values))
        observed_low = float(min(values))
    except (TypeError, ValueError):
        return [floor, ceiling]
    return [min(floor, observed_low - 5.0),
            max(ceiling, observed_high + 5.0)]


def _fittable(curve) -> bool:
    keys = ("fit_top_pct", "fit_bottom_pct", "ic50_relative_um", "hill_slope")
    return all(curve.get(k) is not None and not _isnan(curve.get(k))
               for k in keys) and float(curve["ic50_relative_um"]) > 0


def _isnan(value) -> bool:
    try:
        return bool(np.isnan(float(value)))
    except (TypeError, ValueError):
        return True
