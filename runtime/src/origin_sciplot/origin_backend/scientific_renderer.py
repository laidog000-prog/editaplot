"""Shared editable Origin renderer for generic scientific table templates."""

from __future__ import annotations

import math
import re
import tempfile
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from origin_sciplot.logging_utils import RunLogger
from origin_sciplot.output_manager import RunOutput, write_json
from origin_sciplot.scientific_visual import (
    AdaptiveOriginStyle,
    palette_colors,
    series_palette_colors,
)
from origin_sciplot.scientific_workflow import (
    ScientificPreparation,
    log_decade_increment,
    prepare_scientific,
    series_values,
)
from origin_sciplot.template_registry import TemplateManifest

from .base_style_contract import FIXED_ORIGIN_STYLE, page_size_inches, pt_to_origin_width_units
from .export_utils import export_graph
from .safe_errors import OriginDrawError
from .session import OriginSession
from .verify_utils import (
    NativePlotReference,
    apply_column_style,
    apply_transparent_background,
    labtalk_font_expr,
    origin_font_code,
    read_layer_geometry_percent,
    require_nonempty,
    verify_background_state,
    verify_column_border_widths,
    verify_column_colors,
    verify_page_and_layer,
    verify_plot_color,
    verify_plot_line_style,
    verify_plot_line_widths,
    verify_plot_y_axis,
    verify_symbol_style,
    verify_text_fonts,
    verify_text_sizes,
)

GENERAL_LAYER_LEFT_PERCENT = 23.0
GENERAL_LAYER_WIDTH_PERCENT = 76.01
DUAL_Y_LAYER_LEFT_PERCENT = 18.0
DUAL_Y_LAYER_WIDTH_PERCENT = 64.0
ERROR_BAR_WIDTH_PT = 3.0
BAR_BORDER_WIDTH_PT = 3.0
BAR_FILL_TRANSPARENCY_PERCENT = 12.0
MARKER_EDGE_PERCENT = 50.0
XRD_STACK_OFFSET = 1.15
# Origin's documented symbol 10 is a point-sized vertical bar.  Symbol 58 is
# deliberately not used here because it draws a full-height X-position line
# rather than a short Rietveld reflection mark.
ORIGIN_PHASE_TICK_SYMBOL_KIND = 10

# A compact, publication-safe Rietveld grammar.  These are semantic-role
# colors, not a per-file palette: observed points remain neutral, the
# calculated profile carries the main accent, and supporting curves recede.
RIETVELD_ROLE_STYLES: dict[str, tuple[str, str, int]] = {
    "observed": ("s", "#252B31", 0),
    "calculated": ("l", "#C64E59", 0),
    "background": ("l", "#7B8783", 1),
    "difference": ("l", "#3E718C", 0),
}
RIETVELD_PHASE_COLORS = (
    "#5B6F9D",
    "#8A6A9B",
    "#4F8073",
    "#9A7048",
)

NATURE_COLORS = palette_colors("comparison_family")

_ORIGIN_AXIS_FORMAT_SOURCE = r"""#include <Origin.h>
#pragma labtalk(2)
void CleanScientificXAxisLabels()
{
    GraphLayer gl = Project.ActiveLayer();
    if (!gl) return;
    Axis axis_x = gl.XAxis;
    Tree format_tree;
    format_tree.Root.Labels.BottomLabels.ShowMinor.nVal = 0;
    format_tree.Root.Labels.BottomLabels.Table.nVal = 0;
    format_tree.Root.Specials.BottomSpecials.SpecialCount.nVal = 0;
    format_tree.Root.Specials.TopSpecials.SpecialCount.nVal = 0;
    if (axis_x.UpdateThemeIDs(format_tree.Root) == 0)
        axis_x.ApplyFormat(format_tree, true, true, true);
    Page page = gl.GetPage();
    page.Refresh();
}
"""


@dataclass(frozen=True)
class OriginSeriesPlan:
    source_column: str
    plot_column: str
    x_column: str | None
    error_column: str | None
    label: str
    axis: str
    plot_type: str
    color: str
    bar_gap_percent: float | None
    marker_size_pt: float
    is_reference: bool = False
    line_style: int = 0
    transparency_percent: float = 0.0
    series_role: str = "data"
    symbol_kind: int | None = None
    symbol_interior: int = 1
    is_phase_tick: bool = False


@dataclass(frozen=True)
class OriginTablePlan:
    frame: pd.DataFrame
    x_column: str | None
    category_column: str | None
    series: tuple[OriginSeriesPlan, ...]
    helper_columns: tuple[str, ...]
    phase_tick_columns: tuple[str, ...] = ()
    source_frame_unchanged: bool = True


def _figure_style(preparation: ScientificPreparation) -> AdaptiveOriginStyle:
    style = preparation.plot_spec.display_plan.figure_style
    if style is None:  # Compatibility with plans created before adaptive profiles existed.
        return AdaptiveOriginStyle(
            profile_name="legacy-general",
            page_width_cm=FIXED_ORIGIN_STYLE.page_width_cm,
            page_height_cm=FIXED_ORIGIN_STYLE.page_height_cm,
            layer_left_percent=GENERAL_LAYER_LEFT_PERCENT,
            layer_top_percent=FIXED_ORIGIN_STYLE.layer_top_percent,
            layer_width_percent=GENERAL_LAYER_WIDTH_PERCENT,
            layer_height_percent=FIXED_ORIGIN_STYLE.layer_height_percent,
            axis_title_size_pt=FIXED_ORIGIN_STYLE.axis_title_size_pt,
            tick_label_size_pt=FIXED_ORIGIN_STYLE.tick_label_size_pt,
            legend_size_pt=FIXED_ORIGIN_STYLE.legend_size_pt,
            plot_line_width_pt=FIXED_ORIGIN_STYLE.plot_line_width_pt,
            frame_line_width_pt=FIXED_ORIGIN_STYLE.frame_line_width_pt,
            major_tick_length_pt=FIXED_ORIGIN_STYLE.major_tick_length_pt,
            minor_tick_length_pt=FIXED_ORIGIN_STYLE.minor_tick_length_pt,
            bar_border_width_pt=BAR_BORDER_WIDTH_PT,
            error_bar_width_pt=ERROR_BAR_WIDTH_PT,
            fill_transparency_percent=BAR_FILL_TRANSPARENCY_PERCENT,
        )
    return style


def _safe_helper_name(source: str, suffix: str, used: set[str]) -> str:
    base = re.sub(r"[^A-Za-z0-9_]+", "_", source).strip("_") or "Series"
    candidate = f"__{suffix}_{base}"
    index = 2
    while candidate in used:
        candidate = f"__{suffix}_{base}_{index}"
        index += 1
    used.add(candidate)
    return candidate


def _origin_plot_type(plot_kind: str) -> str:
    if plot_kind == "bar_error":
        return "c"
    if plot_kind in {"scatter", "bland_altman"}:
        return "s"
    if plot_kind in {"line_error", "nyquist", "paired_trajectory", "calibration_curve"}:
        return "y"
    if plot_kind in {"pl_spectrum", "uv_vis"}:
        return "y"
    return "l"


def _prepare_origin_table(
    frame: pd.DataFrame,
    preparation: ScientificPreparation,
) -> OriginTablePlan:
    """Add only documented display helpers to a deep copy of the source frame."""
    source_snapshot = frame.copy(deep=True)
    origin_frame = frame.copy(deep=True)
    used = {str(column) for column in origin_frame.columns}
    helpers: list[str] = []
    series_plans: list[OriginSeriesPlan] = []
    spec = preparation.plot_spec
    style = _figure_style(preparation)
    colors = series_palette_colors(style.palette_name, len(spec.series))
    is_bar = spec.plot_kind == "bar_error"
    left_bar_indices = [i for i, item in enumerate(spec.series) if item.axis != "right"] if is_bar else []
    bar_count = max(1, len(left_bar_indices)) if is_bar else 0
    bar_spacing = spec.display_plan.bar_group_span / bar_count if is_bar else 0.0
    bar_gap_percent = (
        round(100.0 - spec.display_plan.bar_inner_width / bar_count * 100.0, 6) if is_bar else None
    )
    right_line_x_column: str | None = None
    if is_bar and any(item.axis == "right" for item in spec.series):
        right_line_x_column = _safe_helper_name("RightAxis", "LineX", used)
        origin_frame[right_line_x_column] = np.arange(1, len(origin_frame) + 1, dtype=float)
        helpers.append(right_line_x_column)
    assignment_roles = dict(preparation.assignments)
    is_rietveld = spec.plot_kind == "rietveld_refinement"
    phase_tick_columns = tuple(getattr(spec, "phase_tick_columns", ()))
    if is_rietveld and spec.display_transform != "identity":
        raise OriginDrawError(
            "Rietveld profiles must use the source values directly; display offsets "
            "and normalization are not allowed."
        )
    observed_color_index = {
        series.source_column: index for index, series in enumerate(spec.series) if series.series_role != "fit"
    }
    for index, series in enumerate(spec.series):
        if is_rietveld and series.series_role not in RIETVELD_ROLE_STYLES:
            raise OriginDrawError(
                "Rietveld rendering only accepts observed, calculated, "
                "background, and difference profile roles."
            )
        if is_rietveld and (series.transform != "identity" or series.display_offset):
            raise OriginDrawError(
                f"Rietveld {series.series_role} values must be plotted directly without a display transform."
            )
        plot_column = series.source_column
        x_column: str | None = None
        values = series_values(frame, series)
        if series.transform != "identity" or series.display_offset:
            plot_column = _safe_helper_name(series.source_column, "Plot", used)
            origin_frame[plot_column] = values
            helpers.append(plot_column)
        elif spec.display_transform == "normalize_max_and_offset":
            finite = values[np.isfinite(values)]
            scale = float(np.max(np.abs(finite))) if finite.size else 1.0
            if math.isclose(scale, 0.0):
                scale = 1.0
            plot_column = _safe_helper_name(series.source_column, "Display", used)
            origin_frame[plot_column] = values / scale + index * XRD_STACK_OFFSET
            helpers.append(plot_column)
        series_bar_gap: float | None = None
        if is_bar and series.axis != "right":
            bar_pos = left_bar_indices.index(index)
            x_column = _safe_helper_name(series.source_column, "BarX", used)
            offset = (bar_pos - (bar_count - 1) / 2.0) * bar_spacing
            origin_frame[x_column] = np.arange(1, len(origin_frame) + 1, dtype=float) + offset
            helpers.append(x_column)
            series_bar_gap = bar_gap_percent
        elif is_bar and series.axis == "right":
            x_column = right_line_x_column
        color_index = (
            observed_color_index.get(series.paired_with, index)
            if series.series_role == "fit"
            else observed_color_index.get(series.source_column, index)
        )
        explicit_color = getattr(series, "color", None)
        color = str(explicit_color) if explicit_color else colors[color_index % len(colors)]
        line_style = 0
        if spec.plot_kind == "decision_curve":
            role = assignment_roles.get(series.source_column)
            if role == "treat_all":
                color = str(explicit_color) if explicit_color else "#6F7478"
                line_style = 1
            elif role == "treat_none":
                color = str(explicit_color) if explicit_color else "#A7ABAE"
                line_style = 2
        explicit_plot_type = getattr(series, "plot_type", None)
        if explicit_plot_type:
            plot_type = str(explicit_plot_type)
        elif is_bar and series.axis == "right":
            plot_type = "y"
        else:
            plot_type = _origin_plot_type(spec.plot_kind)
            if spec.plot_kind == "pl_decay":
                plot_type = "l" if series.series_role == "fit" else "s"
        explicit_line_style = getattr(series, "line_style", None)
        if explicit_line_style is not None:
            line_style = int(explicit_line_style)
        explicit_symbol_kind = getattr(series, "symbol_kind", None)
        symbol_kind: int | None = int(explicit_symbol_kind) if explicit_symbol_kind is not None else None
        explicit_symbol_interior = getattr(series, "symbol_interior", None)
        symbol_interior = int(explicit_symbol_interior) if explicit_symbol_interior is not None else 1
        explicit_marker_size = getattr(series, "marker_size_pt", None)
        if explicit_marker_size is not None:
            marker_size_pt = float(explicit_marker_size)
        else:
            marker_size_pt = 0.0 if series.series_role == "fit" else spec.display_plan.marker_size_pt
        if (
            explicit_plot_type is None
            and marker_size_pt <= 0.0
            and spec.plot_kind in {"pl_spectrum", "uv_vis"}
        ):
            plot_type = "l"
        if plot_type in {"y", "s"} and marker_size_pt <= 0.0:
            marker_size_pt = max(float(spec.display_plan.marker_size_pt), 5.5)
        if is_rietveld:
            plot_type, default_color, default_line_style = RIETVELD_ROLE_STYLES[series.series_role]
            if not explicit_color:
                color = default_color
            if explicit_line_style is None:
                line_style = default_line_style
            if series.series_role == "observed":
                symbol_kind = symbol_kind if symbol_kind is not None else 2
                if explicit_marker_size is None:
                    marker_size_pt = max(2.4, spec.display_plan.marker_size_pt * 0.72)
            elif explicit_marker_size is None:
                marker_size_pt = 0.0
        series_plans.append(
            OriginSeriesPlan(
                source_column=series.source_column,
                plot_column=plot_column,
                x_column=x_column,
                error_column=series.error_column,
                label=series.label,
                axis=series.axis,
                plot_type=plot_type,
                color=color,
                bar_gap_percent=series_bar_gap,
                marker_size_pt=marker_size_pt,
                is_reference=series.series_role == "fit",
                line_style=line_style,
                transparency_percent=(
                    style.fill_transparency_percent if spec.plot_kind == "paired_trajectory" else 0.0
                ),
                series_role=series.series_role,
                symbol_kind=symbol_kind,
                symbol_interior=symbol_interior,
            )
        )
    if is_rietveld:
        y_from = float(spec.axis_plan.y_from)
        y_to = float(spec.axis_plan.y_to)
        y_span = y_to - y_from
        if not math.isfinite(y_span) or y_span <= 0.0:
            raise OriginDrawError("Rietveld phase lanes need a finite positive Y range.")
        phase_step = min(
            0.010,
            0.034 / max(1, len(phase_tick_columns) - 1),
        )
        for index, phase_column in enumerate(phase_tick_columns):
            if phase_column not in frame.columns:
                raise OriginDrawError(f"Rietveld phase-tick column is missing: {phase_column}")
            if any(item.source_column == phase_column for item in spec.series):
                raise OriginDrawError(f"Rietveld phase-tick column cannot also be a profile: {phase_column}")
            phase_x = pd.to_numeric(frame[phase_column], errors="coerce").to_numpy(
                dtype=float,
                copy=True,
            )
            helper_y = _safe_helper_name(phase_column, "PhaseLaneY", used)
            lane_y = np.full(len(origin_frame), np.nan, dtype=float)
            lane_y[np.isfinite(phase_x)] = y_from + y_span * (0.010 + index * phase_step)
            origin_frame[helper_y] = lane_y
            helpers.append(helper_y)
            series_plans.append(
                OriginSeriesPlan(
                    source_column=phase_column,
                    plot_column=helper_y,
                    x_column=phase_column,
                    error_column=None,
                    label=str(phase_column),
                    axis="left",
                    plot_type="s",
                    color=RIETVELD_PHASE_COLORS[index % len(RIETVELD_PHASE_COLORS)],
                    bar_gap_percent=None,
                    marker_size_pt=max(5.0, spec.display_plan.marker_size_pt * 1.10),
                    series_role="phase_tick",
                    symbol_kind=ORIGIN_PHASE_TICK_SYMBOL_KIND,
                    is_phase_tick=True,
                )
            )
    if spec.plot_kind == "calibration_curve":
        if len(spec.series) != 1 or spec.series[0].size_column is None or spec.x_column is None:
            raise OriginDrawError("Calibration plan needs one observed series and one bin-count column.")
        count_column = spec.series[0].size_column
        counts = frame[count_column].to_numpy(dtype=float, copy=True)
        finite = counts[np.isfinite(counts)]
        maximum = float(np.max(finite)) if finite.size else 0.0
        if maximum <= 0.0:
            raise OriginDrawError("Calibration bin counts need at least one positive value.")
        helper_y = _safe_helper_name("PredictionDistribution", "Display", used)
        origin_frame[helper_y] = counts / maximum * 0.12
        helpers.append(helper_y)
        series_plans.append(
            OriginSeriesPlan(
                source_column=count_column,
                plot_column=helper_y,
                x_column=spec.x_column,
                error_column=None,
                label="Prediction distribution",
                axis="left",
                plot_type="c",
                color="#A9CBE8",
                bar_gap_percent=30.0,
                marker_size_pt=0.0,
                is_reference=True,
            )
        )
    if spec.reference_geometry:
        if spec.x_column is None:
            raise OriginDrawError("A reference-line plot needs a numeric X column.")
        helper_x = _safe_helper_name("Reference", "ReferenceX", used)
        x_values = np.full(len(origin_frame), np.nan, dtype=float)
        x_values[:2] = (float(spec.axis_plan.x_from), float(spec.axis_plan.x_to))
        origin_frame[helper_x] = x_values
        helpers.append(helper_x)
        if spec.reference_geometry == "diagonal":
            helper_y = _safe_helper_name("Chance", "ReferenceY", used)
            y_values = np.full(len(origin_frame), np.nan, dtype=float)
            y_values[:2] = (float(spec.axis_plan.y_from), float(spec.axis_plan.y_to))
            origin_frame[helper_y] = y_values
            helpers.append(helper_y)
            series_plans.append(
                OriginSeriesPlan(
                    source_column=helper_y,
                    plot_column=helper_y,
                    x_column=helper_x,
                    error_column=None,
                    label=spec.reference_labels[0] if spec.reference_labels else "Reference",
                    axis="left",
                    plot_type="l",
                    color="#8A8F94",
                    bar_gap_percent=None,
                    marker_size_pt=0.0,
                    is_reference=True,
                    line_style=0,
                )
            )
        elif spec.reference_geometry == "horizontal":
            for index, value in enumerate(spec.reference_values):
                base_label = (
                    spec.reference_labels[index]
                    if index < len(spec.reference_labels)
                    else f"Reference {index + 1}"
                )
                label = f"{base_label} = {value:g}" if spec.plot_kind == "bland_altman" else base_label
                helper_y = _safe_helper_name(base_label, "ReferenceY", used)
                y_values = np.full(len(origin_frame), np.nan, dtype=float)
                y_values[:2] = float(value)
                origin_frame[helper_y] = y_values
                helpers.append(helper_y)
                series_plans.append(
                    OriginSeriesPlan(
                        source_column=helper_y,
                        plot_column=helper_y,
                        x_column=helper_x,
                        error_column=None,
                        label=label,
                        axis="left",
                        plot_type="l",
                        color=("#B65C67" if spec.plot_kind == "bland_altman" and index == 0 else "#8A8F94"),
                        bar_gap_percent=None,
                        marker_size_pt=0.0,
                        is_reference=True,
                        line_style=(0 if spec.plot_kind == "bland_altman" and index == 0 else 1),
                    )
                )
        else:
            raise OriginDrawError(f"Unsupported reference geometry: {spec.reference_geometry}")
    try:
        pd.testing.assert_frame_equal(
            frame,
            source_snapshot,
            check_exact=True,
            check_dtype=True,
            check_names=True,
        )
    except AssertionError as exc:
        raise OriginDrawError("Origin table preparation modified the validated source frame.") from exc
    return OriginTablePlan(
        frame=origin_frame,
        x_column=spec.x_column,
        category_column=spec.category_column,
        series=tuple(series_plans),
        helper_columns=tuple(helpers),
        phase_tick_columns=phase_tick_columns,
        source_frame_unchanged=True,
    )


def _resolve_preparation(
    manifest: TemplateManifest,
    frame: pd.DataFrame,
    output: RunOutput,
    preparation: ScientificPreparation | None,
) -> ScientificPreparation:
    resolved = preparation or prepare_scientific(output.input_copy, manifest.id)
    if resolved.template_id != manifest.id:
        raise OriginDrawError(
            f"Scientific preparation template {resolved.template_id!r} does not match {manifest.id!r}."
        )
    if tuple(map(str, frame.columns)) != resolved.source_columns:
        raise OriginDrawError("Scientific preparation columns do not match the validated source copy.")
    if resolved.requires_confirmation:
        raise OriginDrawError("Column mapping confirmation is required before Origin can run.")
    return resolved


def _apply_page_layer(
    op: Any,
    graph: Any,
    layer: Any,
    *,
    dual_y: bool,
    preparation: ScientificPreparation,
) -> dict[str, float]:
    style = _figure_style(preparation)
    left = max(style.layer_left_percent, 18.0) if dual_y else style.layer_left_percent
    width = min(style.layer_width_percent, 76.0) if dual_y else style.layer_width_percent
    width_in, height_in = page_size_inches(style)
    graph.activate()
    if not graph.obj.LT_execute(
        "page.updatetoprinter=0;page.kar=0;"
        f"page.width=({width_in:g})*page.resx;"
        f"page.height=({height_in:g})*page.resy;doc -uw;"
    ):
        raise OriginDrawError("Origin could not set the adaptive physical page size.")
    layer.set_int("unit", 1)
    layer.set_float("left", left)
    layer.set_float("top", style.layer_top_percent)
    layer.set_float("width", width)
    layer.set_float("height", style.layer_height_percent)
    layer.set_int("fixed", style.layer_fixed)
    layer.set_float("factor", style.layer_factor)
    op.set_show(True)
    return verify_page_and_layer(
        graph,
        layer,
        origin=op,
        style=style,
        expected_layer={"left_percent": left, "width_percent": width},
    )


def _style_label(label: Any, size_pt: float, *, bold: bool = True) -> None:
    if label is None:
        return
    label.set_int("show", 1)
    label.set_float("fsize", size_pt)
    label.set_int("bold", int(bold))
    label.set_int("color", 1)


_ORIGIN_TICK_BITS: dict[str, tuple[int, int]] = {
    "none": (0, 0),
    "in": (5, 1),
    "out": (10, 2),
    "both": (15, 3),
}


def _set_legend_frame(legend: Any, showframe: bool) -> int:
    """Apply and read back Origin's documented ``Legend.SHOWFRAME`` property."""
    if legend is None:
        raise OriginDrawError("Origin legend object is missing.")
    expected = 1 if showframe else 0
    legend.set_int("showframe", expected)
    actual = int(legend.get_int("showframe"))
    if actual != expected:
        msg = (
            "Origin did not keep the verified borderless legend."
            if expected == 0
            else "Origin did not keep the verified framed legend."
        )
        raise OriginDrawError(msg)
    return actual


def _set_borderless_legend(legend: Any) -> int:
    """Apply and read back Origin's documented ``Legend.SHOWFRAME`` property."""
    return _set_legend_frame(legend, False)


def _origin_font_code(op: Any, font_family: str) -> int:
    return origin_font_code(op, font_family)


def _axis_ticks_code(
    *,
    show_ticks: bool,
    minor_ticks: int,
    style: AdaptiveOriginStyle,
) -> int:
    if not show_ticks:
        return 0
    direction = getattr(style, "tick_direction", None)
    if direction is None:
        return 5
    with_minor, major_only = _ORIGIN_TICK_BITS[str(direction)]
    return with_minor if minor_ticks > 0 else major_only


def _apply_axis_label_font(
    op: Any,
    layer: Any,
    axis_names: tuple[str, ...],
    style: AdaptiveOriginStyle,
) -> int:
    """Apply the physical font contract after any axis-label rebinding."""
    font_code = _origin_font_code(op, style.font_family)
    for axis_name in axis_names:
        layer.set_int(f"{axis_name}.label.font", font_code)
        layer.set_float(f"{axis_name}.label.pt", style.tick_label_size_pt)
        layer.set_int(f"{axis_name}.label.color", 1)
    return font_code


def _style_axis(
    layer: Any,
    axis_name: str,
    *,
    visible: bool,
    numeric_labels: bool,
    minor_ticks: int,
    style: AdaptiveOriginStyle,
    font_code: int | None = None,
    show_ticks: bool | None = None,
) -> None:
    show = 1 if visible else 0
    ticks_enabled = visible if show_ticks is None else bool(show_ticks)
    effective_minor = minor_ticks if ticks_enabled else 0
    ticks_code = _axis_ticks_code(show_ticks=ticks_enabled, minor_ticks=effective_minor, style=style)
    layer.set_int(f"{axis_name}.showGrids", 0)
    if axis_name in {"x", "y"}:
        # Origin's Line template can inherit only the opposite axis line.
        # The documented value 3 keeps both bottom/top or left/right frame lines.
        layer.set_int(f"{axis_name}.showAxes", 3)
        layer.set_int(f"{axis_name}.atZero", 0)
    layer.set_int(f"{axis_name}.ticks", ticks_code)
    if axis_name not in {"x2", "y2"} or visible:
        layer.set_int(f"{axis_name}.showLabels", show)
    layer.set_int(f"{axis_name}.showlabel", show)
    layer.set_int(f"{axis_name}.label.show", show)
    if visible:
        if numeric_labels:
            layer.set_int(f"{axis_name}.label.type", 1)
            layer.set_int(f"{axis_name}.label.numFormat", 1)
        layer.set_int(f"{axis_name}.label.align", 1)
        # Origin 2025b can auto-rotate tick labels from Graph Options. Freeze
        # the neutral baseline; categorical renderers apply their planned
        # rotation explicitly after any dataset-backed label binding.
        layer.set_float(f"{axis_name}.label.rotate", 0.0)
    layer.set_int(f"{axis_name}.minorTicks", effective_minor)
    layer.set_float(f"{axis_name}.thickness", style.frame_line_width_pt)
    layer.set_float(f"{axis_name}.tickthickness", style.frame_line_width_pt)
    layer.set_float(f"{axis_name}.mtickthickness", 1.2)
    layer.set_float(f"{axis_name}.ticklength", style.major_tick_length_pt)
    layer.set_float(f"{axis_name}.mticklength", style.minor_tick_length_pt)
    layer.set_float(f"{axis_name}.label.pt", style.tick_label_size_pt)
    if font_code is not None:
        layer.set_int(f"{axis_name}.label.font", font_code)
    font_expr = labtalk_font_expr(style.font_family)
    layer.obj.LT_execute(
        f"layer.{axis_name}.label.font={font_expr};"
        f"layer.{axis_name}.label.color=color(black);"
        f"layer.{axis_name}.label.pt={style.tick_label_size_pt};"
    )


def _style_axes(op: Any, layer: Any, preparation: ScientificPreparation) -> None:
    spec = preparation.plot_spec
    style = _figure_style(preparation)
    categorical = spec.category_column is not None
    dual_y = spec.y2_title is not None
    font_code = _origin_font_code(op, style.font_family)
    x_minor_default = (
        0 if categorical else 8 if spec.x_scale == "log10" else 4 if preparation.template_id == "xrd" else 1
    )
    x_minor_opt = getattr(style, "x_minor_ticks", None)
    y_minor_opt = getattr(style, "y_minor_ticks", None)
    y2_minor_opt = getattr(style, "y2_minor_ticks", None)
    x_minor = x_minor_default if x_minor_opt is None else int(x_minor_opt)
    y_minor = 1 if y_minor_opt is None else int(y_minor_opt)
    y2_minor = 1 if y2_minor_opt is None else int(y2_minor_opt)
    top_ticks = bool(getattr(style, "top_ticks", False))
    right_ticks_opt = getattr(style, "right_ticks", None)
    right_ticks = dual_y if right_ticks_opt is None else bool(right_ticks_opt)
    _style_axis(
        layer,
        "x",
        visible=True,
        numeric_labels=not categorical,
        minor_ticks=x_minor,
        style=style,
        font_code=font_code,
    )
    _style_axis(
        layer,
        "x2",
        visible=False,
        numeric_labels=True,
        minor_ticks=x_minor if top_ticks else 0,
        style=style,
        font_code=font_code,
        show_ticks=top_ticks,
    )
    _style_axis(
        layer,
        "y",
        visible=True,
        numeric_labels=True,
        minor_ticks=y_minor,
        style=style,
        font_code=font_code,
    )
    _style_axis(
        layer,
        "y2",
        visible=dual_y,
        numeric_labels=True,
        minor_ticks=y2_minor if right_ticks else 0,
        style=style,
        font_code=font_code,
        show_ticks=right_ticks,
    )

    # Restore the visible axes last.  Origin 10.15 shares some paired-axis
    # properties, so hidden x2/y2 settings must never be the final writes.
    layer.set_int("x.showLabels", 1)
    layer.set_int("x.showlabel", 1)
    layer.set_int("x.label.show", 1)
    layer.set_int("y.showLabels", 1)
    layer.set_int("y.showlabel", 1)
    layer.set_int("y.label.show", 1)
    if dual_y:
        layer.set_int("y.IndivScale", 1)
        # showLabels is a shared axis-pair bit value: 3 means left and right.
        layer.set_int("y.showLabels", 3)
        layer.set_int("y2.showlabel", 1)
        layer.set_int("y2.label.show", 1)
    _apply_axis_label_font(
        op,
        layer,
        ("x", "y", "y2") if dual_y else ("x", "y"),
        style,
    )


def _set_axis_titles(
    op: Any,
    layer: Any,
    preparation: ScientificPreparation,
) -> dict[str, Any]:
    spec = preparation.plot_spec
    style = _figure_style(preparation)
    layer.axis("x").title = spec.x_title
    layer.axis("y").title = spec.y_title
    layer.axis("x2").title = ""
    layer.axis("y2").title = spec.y2_title or ""
    labels = {
        "x_title": layer.label("xb"),
        "y_title": layer.label("yl"),
    }
    if spec.y2_title:
        labels["y2_title"] = layer.label("yr")
    for name, label in labels.items():
        _style_label(label, style.axis_title_size_pt)
        if label is not None:
            # Prefer page attachment for deterministic placement.  Origin can
            # normalize its special XB/YL/YR axis-title objects back to
            # attach=2 during a refresh; their left/top properties remain
            # physical coordinates and are verified after the final update.
            label.set_int("attach", 1)
            label.set_int("font", _origin_font_code(op, style.font_family))
            text = {
                "x_title": spec.x_title,
                "y_title": spec.y_title,
                "y2_title": spec.y2_title or "",
            }[name]
            label.text = rf"\b({text})"
    font_expr = labtalk_font_expr(style.font_family)
    layer.obj.LT_execute(
        f"xb.font={font_expr};xb.bold=1;xb.color=color(black);"
        f"xb.fsize={style.axis_title_size_pt};"
        f"yl.font={font_expr};yl.bold=1;yl.color=color(black);"
        f"yl.fsize={style.axis_title_size_pt};"
    )
    if spec.y2_title:
        layer.obj.LT_execute(
            f"yr.font={font_expr};yr.bold=1;yr.color=color(black);"
            f"yr.fsize={style.axis_title_size_pt};"
        )
    layer.obj.LT_execute("doc -uw;")
    _position_axis_titles_on_page(op, layer, labels, style=style)
    layer.obj.LT_execute("doc -uw;")
    return labels


def _position_axis_titles_on_page(
    op: Any,
    layer: Any,
    labels: dict[str, Any],
    *,
    style: AdaptiveOriginStyle | None = None,
) -> None:
    """Place standard axis-title objects using physical page coordinates."""

    page_width = float(op.lt_float("page.width"))
    page_height = float(op.lt_float("page.height"))
    geometry = read_layer_geometry_percent(op, layer)
    layer_left = float(geometry["left_percent"])
    layer_top = float(geometry["top_percent"])
    layer_width = float(geometry["width_percent"])
    layer_height = float(geometry["height_percent"])
    layer_right = layer_left + layer_width
    padding_x = page_width * 0.005
    padding_y = page_height * 0.005

    def place(label: Any, desired_left: float, desired_top: float) -> None:
        if label is None:
            return
        label.set_int("attach", 1)
        width = float(label.get_float("width"))
        height = float(label.get_float("height"))
        label.set_float(
            "left",
            min(max(desired_left, padding_x), page_width - width - padding_x),
        )
        label.set_float(
            "top",
            min(max(desired_top, padding_y), page_height - height - padding_y),
        )

    x_title = labels.get("x_title")
    if x_title is not None:
        width = float(x_title.get_float("width"))
        height = float(x_title.get_float("height"))
        place(
            x_title,
            page_width * (layer_left + layer_width / 2.0) / 100.0 - width / 2.0,
            (
                page_height * (layer_top + layer_height + (100.0 - layer_top - layer_height) / 2.0) / 100.0
                - height / 2.0
            ),
        )

    y_title = labels.get("y_title")
    if y_title is not None:
        width = float(y_title.get_float("width"))
        height = float(y_title.get_float("height"))
        place(
            y_title,
            page_width * layer_left * 0.26 / 100.0 - width / 2.0,
            page_height * (layer_top + layer_height / 2.0) / 100.0 - height / 2.0,
        )

    y2_title = labels.get("y2_title")
    if y2_title is not None:
        width = float(y2_title.get_float("width"))
        height = float(y2_title.get_float("height"))
        legend_pos = getattr(style, "legend_position", "adaptive") if style is not None else "adaptive"
        external_leg = legend_pos == "outside_right" or (
            legend_pos == "adaptive" and style is not None and style.profile_name.endswith("-external-legend")
        )
        right_offset = (100.0 - layer_right) * 0.56
        if external_leg:
            right_offset = min(right_offset, 10.5)
        place(
            y2_title,
            (page_width * (layer_right + right_offset) / 100.0 - width / 2.0),
            page_height * (layer_top + layer_height / 2.0) / 100.0 - height / 2.0,
        )


def _position_x_title(
    op: Any,
    label: Any,
    style: AdaptiveOriginStyle | None = None,
) -> None:
    if label is None:
        return
    label.set_int("attach", 1)
    resolved = style or AdaptiveOriginStyle(
        profile_name="legacy-title",
        page_width_cm=FIXED_ORIGIN_STYLE.page_width_cm,
        page_height_cm=FIXED_ORIGIN_STYLE.page_height_cm,
        layer_left_percent=FIXED_ORIGIN_STYLE.layer_left_percent,
        layer_top_percent=FIXED_ORIGIN_STYLE.layer_top_percent,
        layer_width_percent=FIXED_ORIGIN_STYLE.layer_width_percent,
        layer_height_percent=FIXED_ORIGIN_STYLE.layer_height_percent,
        x_title_upshift_page_percent=FIXED_ORIGIN_STYLE.x_title_upshift_page_percent,
    )
    page_height = float(op.lt_float("page.height"))
    label.set_float(
        "top",
        label.get_float("top") - page_height * resolved.x_title_upshift_page_percent / 100.0,
    )


def _position_rotated_category_title(
    op: Any,
    label: Any,
    layer: Any | None = None,
) -> None:
    """Place the X title below 45-degree category tick labels."""
    if label is None:
        raise OriginDrawError("Origin category-axis title is missing.")
    label.set_int("attach", 1)
    page_width = float(op.lt_float("page.width"))
    page_height = float(op.lt_float("page.height"))
    if layer is not None:
        geometry = read_layer_geometry_percent(op, layer)
        layer_center = page_width * (
            float(geometry["left_percent"]) + float(geometry["width_percent"]) / 2.0
        ) / 100.0
    else:
        layer_center = page_width * 0.61005
    width = float(label.get_float("width"))
    padding_x = page_width * 0.005
    label.set_float("left", min(max(layer_center - width / 2.0, padding_x), page_width - width - padding_x))
    label.set_float("top", page_height * 0.90)
    op.lt_exec("doc -uw;")


def _title_geometry(op: Any, labels: dict[str, Any]) -> dict[str, float]:
    state: dict[str, float] = {
        "page.width": float(op.lt_float("page.width")),
        "page.height": float(op.lt_float("page.height")),
    }
    for name, label in labels.items():
        if label is None:
            raise OriginDrawError(f"Origin axis title object is missing: {name}")
        if name in {"x_title", "y_title", "y2_title"}:
            attachment = int(label.get_int("attach"))
            state[f"{name}.attach"] = float(attachment)
            if attachment not in {0, 1, 2}:
                raise OriginDrawError(
                    f"Origin {name.replace('_', ' ')} has an unknown attachment mode ({attachment})."
                )
        for prop in ("left", "top", "width", "height"):
            state[f"{name}.{prop}"] = float(label.get_float(prop))
    for name in labels:
        left = state[f"{name}.left"]
        top = state[f"{name}.top"]
        right = left + state[f"{name}.width"]
        bottom = top + state[f"{name}.height"]
        if left < 0 or top < 0 or right > state["page.width"] or bottom > state["page.height"]:
            raise OriginDrawError(
                f"Origin {name.replace('_', ' ')} is clipped: "
                f"left={left:g}, top={top:g}, right={right:g}, bottom={bottom:g}"
            )
    return state


def _add_plot(
    op: Any,
    layer: Any,
    worksheet: Any,
    series: OriginSeriesPlan,
    x_column: str,
    style: AdaptiveOriginStyle,
) -> tuple[Any, list[Any]]:
    before = {plot.lt_range() for plot in layer.plot_list()}
    plot = layer.add_plot(
        worksheet,
        series.plot_column,
        x_column,
        type=series.plot_type,
        colyerr=series.error_column if series.error_column else -1,
    )
    if plot is None:
        raise OriginDrawError(f"Origin could not add plot: {series.source_column}")
    plot.color = series.color
    if series.plot_type == "c":
        apply_column_style(op, plot, series.color, border_width_pt=style.bar_border_width_pt)
        if series.bar_gap_percent is not None:
            # Official LabTalk set option: -vg sets the column/bar gap percentage.
            plot.set_cmd(f"-vg {series.bar_gap_percent:g}")
    else:
        plot.set_cmd(f"-w {pt_to_origin_width_units(style.plot_line_width_pt)}")
        if series.plot_type in {"l", "y"}:
            plot.set_cmd(f"-d {series.line_style}")
    if series.plot_type in {"s", "y"}:
        plot.symbol_kind = series.symbol_kind if series.symbol_kind is not None else 2
        if not series.is_phase_tick:
            plot.set_cmd(f"-kf {int(series.symbol_interior)}")
        plot.symbol_size = series.marker_size_pt
        if not series.is_phase_tick:
            plot.set_cmd(f"-kh {MARKER_EDGE_PERCENT:g}")
    if series.axis == "right":
        # Official LabTalk set command: -ay assigns a data plot to Y axis 2.
        plot.set_cmd("-ay 2")
    if series.transparency_percent:
        plot.transparency = series.transparency_percent

    additions = [item for item in layer.plot_list() if item.lt_range() not in before]
    error_plots = [item for item in additions if item.lt_range() != plot.lt_range()]
    for error_plot in error_plots:
        error_plot.color = series.color
        error_plot.set_cmd(f"-w {pt_to_origin_width_units(style.error_bar_width_pt)}")
    return plot, error_plots


def _series_report_keys(series_list: tuple[OriginSeriesPlan, ...]) -> dict[str, str]:
    """Use display labels as report keys when unique, else disambiguate with source_column."""
    counts: dict[str, int] = {}
    for item in series_list:
        counts[item.label] = counts.get(item.label, 0) + 1
    return {
        item.source_column: (
            item.label if counts[item.label] == 1 else f"{item.label} [{item.source_column}]"
        )
        for item in series_list
    }


def _set_bar_transparency(
    layer: Any,
    table: OriginTablePlan,
    main_plots: dict[str, Any],
    style: AdaptiveOriginStyle,
) -> dict[str, float]:
    """Set and read back the documented ``layer.plotn.transparency`` property."""
    plot_indices = {plot.lt_range(): index for index, plot in enumerate(layer.plot_list(), start=1)}
    report_keys = _series_report_keys(table.series)
    state: dict[str, float] = {}
    for series in table.series:
        if series.plot_type != "c":
            continue
        plot = main_plots.get(series.source_column, main_plots.get(series.label))
        if plot is None:
            raise OriginDrawError(f"Origin bar plot is missing: {series.label}")
        index = plot_indices.get(plot.lt_range())
        if index is None:
            raise OriginDrawError(f"Origin bar plot index is missing: {series.label}")
        key = f"plot{index}.transparency"
        layer.set_float(key, style.fill_transparency_percent)
        value = float(layer.get_float(key))
        if not math.isfinite(value) or abs(value - style.fill_transparency_percent) > 0.05:
            raise OriginDrawError(
                f"Origin bar transparency is {value:g}%, expected "
                f"{style.fill_transparency_percent:g}%: {series.label}"
            )
        state[report_keys[series.source_column]] = value
    return state


def _apply_axis_limits(
    layer: Any,
    frame: pd.DataFrame,
    table: OriginTablePlan,
    preparation: ScientificPreparation,
) -> None:
    spec = preparation.plot_spec
    plan = spec.axis_plan
    if table.category_column is not None:
        layer.axis("x").scale = "linear"
        layer.axis("x").set_limits(0.5, len(table.frame) + 0.5, 1.0)
    else:
        if spec.x_scale == "log10":
            layer.axis("x").scale = "log10"
            layer.set_int("x.label.numFormat", 2)
            layer.set_int("x.label.decPlaces", 0)
            values = frame[spec.x_column].to_numpy(dtype=float)  # type: ignore[index]
            finite = values[np.isfinite(values) & (values > 0)]
            layer.axis("x").set_limits(float(np.min(finite)) * 0.90, float(np.max(finite)) * 1.10)
            layer.set_float("x.inc", log_decade_increment(finite))
        else:
            layer.axis("x").scale = "linear"
            layer.axis("x").set_limits(plan.x_from, plan.x_to, plan.x_step)

    if spec.plot_kind == "stacked_line":
        upper = max(1.05, (len(table.series) - 1) * XRD_STACK_OFFSET + 1.10)
        layer.axis("y").set_limits(-0.10, upper, 0.5)
        layer.set_int("y.ticks", 0)
        layer.set_int("y.minorTicks", 0)
        layer.set_int("y.showLabels", 0)
        layer.set_int("y.showlabel", 0)
        layer.set_int("y.label.show", 0)
    elif spec.y_scale == "log10":
        layer.axis("y").scale = "log10"
        layer.set_int("y.label.numFormat", 2)
        layer.set_int("y.label.decPlaces", 0)
        left_values = np.concatenate(
            [
                table.frame[item.plot_column].to_numpy(dtype=float)
                for item in table.series
                if item.axis == "left"
            ]
        )
        positive = left_values[np.isfinite(left_values) & (left_values > 0)]
        layer.axis("y").set_limits(float(np.min(positive)) * 0.85, float(np.max(positive)) * 1.15)
        layer.set_float("y.inc", log_decade_increment(positive))
    else:
        layer.axis("y").scale = "linear"
        layer.axis("y").set_limits(plan.y_from, plan.y_to, plan.y_step)
    if spec.y2_title and plan.y2_from is not None and plan.y2_to is not None:
        layer.axis("y2").scale = "linear"
        layer.axis("y2").set_limits(plan.y2_from, plan.y2_to, plan.y2_step)


def _bind_category_labels(layer: Any, worksheet: Any, table: OriginTablePlan) -> None:
    if table.category_column is None:
        return
    column_index = worksheet.lt_col_index(table.category_column)
    if column_index < 1:
        raise OriginDrawError("Origin category column could not be resolved.")
    dataset = f"{worksheet.lt_range(False)}!col({column_index})"
    # Official Axis command: T binds X tick labels to a worksheet dataset.
    if not layer.obj.LT_execute(
        f"range __scientific_categories={dataset};axis -ps X T __scientific_categories;"
    ):
        raise OriginDrawError("Origin could not bind category tick labels.")
    layer.set_int("x.minorTicks", 0)
    if layer.get_int("x.label.type") != 2:
        raise OriginDrawError("Origin did not keep Text from Dataset category labels.")
    if layer.get_int("x.minorTicks") != 0:
        raise OriginDrawError("Origin did not disable categorical minor ticks.")


def _clean_numeric_x_axis(op: Any, graph: Any) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".c", encoding="ascii", delete=False) as handle:
        handle.write(_ORIGIN_AXIS_FORMAT_SOURCE)
        source_path = Path(handle.name)
    try:
        graph.activate()
        op.lt_exec(f'__scientific_axis_oc_error=run.LoadOC("{source_path}", 16);')
        if op.lt_int("__scientific_axis_oc_error") != 0:
            raise OriginDrawError("Origin C scientific axis formatter did not compile")
        if not op.lt_exec("run -oc CleanScientificXAxisLabels;"):
            raise OriginDrawError("Origin C scientific axis formatter did not execute")
    finally:
        source_path.unlink(missing_ok=True)


def _legend_lines(
    entries: list[Any],
    main_plots: dict[str, Any],
    plots: list[Any],
) -> list[str]:
    if main_plots and all(isinstance(plot, NativePlotReference) for plot in main_plots.values()):
        plot_indices = {plot.lt_range(): plot.native_index for plot in main_plots.values()}
    else:
        plot_indices = {plot.lt_range(): index for index, plot in enumerate(plots, start=1)}
    lines: list[str] = []
    for entry in entries:
        label = re.sub(r"\s+", " ", entry.label.replace("×", "x")).strip() or "Series"
        if entry.error_column:
            match = re.search(r"(?i)(SEM|SD|SE|ERR|ERROR)$", entry.error_column)
            kind = match.group(1).upper() if match else "error"
            label = f"{label} (+/-{kind})"
        source_column = getattr(entry, "source_column", None)
        plot = main_plots.get(source_column) if source_column is not None else None
        if plot is None:
            plot = main_plots.get(entry.label)
        if plot is None or plot.lt_range() not in plot_indices:
            raise OriginDrawError(f"Origin legend plot is missing: {entry.label}")
        lines.append(rf"\L({plot_indices[plot.lt_range()]}) {label}")
    return lines


def _legend_display_width(item: str) -> int:
    text = re.sub(r"^\\[L]\(\d+\)\s*", "", item)
    text = re.sub(r"\\[+-]\(([^()]*)\)", r"\1", text)
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


def _pack_legend_columns(items: list[str], columns: int) -> str:
    if columns <= 1 or len(items) <= 1:
        return "\n".join(items)
    ncols = min(columns, len(items))
    rows = [items[idx : idx + ncols] for idx in range(0, len(items), ncols)]
    col_widths = [
        max(_legend_display_width(row[c]) for row in rows if c < len(row))
        for c in range(ncols)
    ]
    packed: list[str] = []
    for row in rows:
        parts: list[str] = []
        for c, item in enumerate(row):
            if c < len(row) - 1:
                pad = max(3, col_widths[c] - _legend_display_width(item) + 4)
                parts.append(item + (" " * pad))
            else:
                parts.append(item)
        packed.append("".join(parts))
    return "\n".join(packed)


def _remove_legend(layer: Any) -> None:
    for name in ("legend", "Legend"):
        with suppress(Exception):
            label = layer.label(name)
            if label is not None:
                label.remove()


def _style_legend(
    op: Any,
    layer: Any,
    entries: list[OriginSeriesPlan],
    main_plots: dict[str, Any],
    style: AdaptiveOriginStyle,
) -> Any | None:
    legend_visible = getattr(style, "legend_visible", None)
    legend_position = str(getattr(style, "legend_position", "adaptive") or "adaptive")
    if not entries or legend_visible is False or legend_position == "none":
        _remove_legend(layer)
        return None
    if legend_visible is None and len(entries) == 1 and entries[0].error_column is None:
        _remove_legend(layer)
        return None
    legend = layer.label("legend")
    if legend is None:
        return None
    legend.set_int("link", 1)
    columns = max(1, int(getattr(style, "legend_columns", 1) or 1))
    legend.text = _pack_legend_columns(_legend_lines(entries, main_plots, layer.plot_list()), columns)
    _style_label(legend, style.legend_size_pt, bold=False)
    font_expr = labtalk_font_expr(style.font_family)
    layer.obj.LT_execute(f"legend.font={font_expr};legend.color=color(black);legend.bold=0;")
    legend.set_int("font", _origin_font_code(op, style.font_family))
    _set_legend_frame(legend, bool(getattr(style, "legend_frame", False)))
    return legend


def _position_publication_legend(
    op: Any,
    layer: Any,
    legend: Any | None,
    style: AdaptiveOriginStyle,
    *,
    dual_y: bool = False,
) -> dict[str, float | int | bool | str]:
    """Explicitly place editable legend text and verify physical page bounds."""
    if legend is None:
        return {}
    legend_position = str(getattr(style, "legend_position", "adaptive") or "adaptive")
    if legend_position == "adaptive":
        mode = "outside_right" if style.profile_name.endswith("-external-legend") else "inside_top_left"
    else:
        mode = legend_position
    external = mode == "outside_right"
    expected_frame = 1 if bool(getattr(style, "legend_frame", False)) else 0
    legend.set_int("attach", 1)
    layer.obj.LT_execute("doc -uw;")
    page_width = float(op.lt_float("page.width"))
    page_height = float(op.lt_float("page.height"))
    leg_width = float(legend.get_float("width"))
    leg_height = float(legend.get_float("height"))
    layer_left = max(style.layer_left_percent, 18.0) if dual_y else style.layer_left_percent
    layer_width = min(style.layer_width_percent, 76.0) if dual_y else style.layer_width_percent
    plot_left = page_width * layer_left / 100.0
    plot_right = page_width * (layer_left + layer_width) / 100.0
    plot_top = page_height * style.layer_top_percent / 100.0
    plot_bottom = page_height * (style.layer_top_percent + style.layer_height_percent) / 100.0
    pad_x = page_width * (0.3 / style.page_width_cm)
    pad_y = page_height * (0.3 / style.page_height_cm)
    if mode == "outside_right":
        gutter = page_width * ((2.4 if dual_y else 0.6) / style.page_width_cm)
        target_left = plot_right + gutter
        if dual_y and target_left + leg_width > page_width * 0.99:
            min_left = plot_right + page_width * (0.6 / style.page_width_cm)
            target_left = max(min_left, page_width * 0.985 - leg_width)
        target_top = plot_top
    elif mode == "inside_top_right":
        target_left = plot_right - leg_width - pad_x
        target_top = plot_top + pad_y
    elif mode == "inside_bottom_left":
        target_left = plot_left + pad_x
        target_top = plot_bottom - leg_height - pad_y
    elif mode == "inside_bottom_right":
        target_left = plot_right - leg_width - pad_x
        target_top = plot_bottom - leg_height - pad_y
    elif mode == "inside_center_right":
        target_left = plot_right - leg_width - pad_x
        target_top = (plot_top + plot_bottom - leg_height) / 2.0
    elif mode == "top":
        target_left = (plot_left + plot_right - leg_width) / 2.0
        target_top = max(page_height * 0.01, plot_top - leg_height - pad_y * 0.5)
    else:
        target_left = plot_left + pad_x
        target_top = plot_top + pad_y
    legend.set_float("left", target_left)
    legend.set_float("top", target_top)
    layer.obj.LT_execute("doc -uw;")
    bounds = {key: float(legend.get_float(key)) for key in ("left", "top", "width", "height")}
    attach = int(legend.get_int("attach"))
    frame = int(legend.get_int("showframe"))
    if (
        not all(math.isfinite(v) for v in (page_width, page_height, *bounds.values()))
        or page_width <= 0
        or page_height <= 0
        or bounds["width"] <= 0
        or bounds["height"] <= 0
        or bounds["left"] < 0
        or (external and bounds["left"] <= plot_right)
        or bounds["top"] < 0
        or bounds["left"] + bounds["width"] > page_width * 0.99
        or bounds["top"] + bounds["height"] > page_height * 0.97
        or attach != 1
        or frame != expected_frame
    ):
        raise OriginDrawError(
            ("The external legend does not fit its reserved column; "
             "use shorter display labels or a larger page.")
            if external else ("The legend does not fit within the physical page; "
                              "use a larger page or shorter display labels.")
        )
    return {
        **{f"legend.{key}": value for key, value in bounds.items()},
        "legend.attach": attach,
        "legend.showframe": frame,
        "legend.outside_data_field": external,
        "legend.position": mode,
    }


def _add_bland_altman_labels(
    op: Any,
    layer: Any,
    preparation: ScientificPreparation,
) -> dict[str, Any]:
    spec = preparation.plot_spec
    if spec.plot_kind != "bland_altman":
        return {}
    style = _figure_style(preparation)
    x_span = float(spec.axis_plan.x_to - spec.axis_plan.x_from)
    y_span = float(spec.axis_plan.y_to - spec.axis_plan.y_from)
    x = float(spec.axis_plan.x_from + x_span * 0.68)
    direct_label_size_pt = float(round(style.legend_size_pt * 0.88))
    labels: dict[str, Any] = {}
    for index, value in enumerate(spec.reference_values):
        base = spec.reference_labels[index] if index < len(spec.reference_labels) else "Reference"
        canonical = re.sub(r"\s+", "", base).casefold()
        if "upper" in canonical:
            y_offset = -0.070
        else:
            y_offset = 0.045
        y = float(value + y_span * y_offset)
        label = layer.add_label(f"{base}  {value:+.2f}", x, y)
        if label is None:
            raise OriginDrawError("Origin could not add Bland-Altman direct labels.")
        _style_label(label, direct_label_size_pt, bold=False)
        label.color = op.ocolor("#A54855" if "bias" in canonical else "#374151")
        labels[f"bland_label_{index + 1}"] = label
    if not op.lt_exec(f"doc -e G {{%B.font={labtalk_font_expr(style.font_family)};}};doc -uw;"):
        raise OriginDrawError("Origin could not apply the Bland-Altman direct-label font.")
    return labels


def _verify_axis_numeric_contract(
    state: dict[str, float | int],
    preparation: ScientificPreparation,
) -> None:
    """Reject an Origin graph whose numeric axis no longer matches the frozen plan."""
    spec = preparation.plot_spec
    plan = spec.axis_plan
    expected: dict[str, tuple[float | None, float | None, float | None]] = {}
    if spec.category_column is None and spec.x_scale == "linear":
        expected["x"] = (plan.x_from, plan.x_to, plan.x_step)
    if spec.plot_kind != "stacked_line" and spec.y_scale == "linear":
        expected["y"] = (plan.y_from, plan.y_to, plan.y_step)
    if spec.y2_title and plan.y2_from is not None and plan.y2_to is not None:
        expected["y2"] = (plan.y2_from, plan.y2_to, plan.y2_step)

    for axis_name, (expected_from, expected_to, expected_inc) in expected.items():
        if expected_from is None or expected_to is None:
            continue
        actual_from = float(state[f"{axis_name}.from"])
        actual_to = float(state[f"{axis_name}.to"])
        actual_inc = float(state[f"{axis_name}.inc"])
        if not all(math.isfinite(value) for value in (actual_from, actual_to, actual_inc)):
            raise OriginDrawError(f"Origin {axis_name} axis returned a non-finite numeric range.")
        if expected_from > expected_to:
            if actual_from <= actual_to or actual_inc >= 0.0:
                raise OriginDrawError(f"Origin {axis_name} axis lost the required descending direction.")
        elif expected_from < expected_to and expected_inc is not None:
            if actual_from >= actual_to or actual_inc <= 0.0:
                raise OriginDrawError(f"Origin {axis_name} axis lost the required ascending direction.")
        for property_name, actual, target in (
            ("from", actual_from, float(expected_from)),
            ("to", actual_to, float(expected_to)),
        ):
            tolerance = max(0.05, abs(target) * 1e-6)
            if abs(actual - target) > tolerance:
                raise OriginDrawError(
                    f"Origin {axis_name}.{property_name} is {actual:g}, expected {target:g}."
                )
        if expected_inc is not None:
            increment_tolerance = max(0.01, abs(float(expected_inc)) * 1e-5)
            if abs(actual_inc - float(expected_inc)) > increment_tolerance:
                raise OriginDrawError(
                    f"Origin {axis_name}.inc is {actual_inc:g}, expected {float(expected_inc):g}."
                )


def _read_axis_state(
    op: Any,
    layer: Any,
    preparation: ScientificPreparation,
) -> dict[str, float | int]:
    state: dict[str, float | int] = {}
    for axis_name in ("x", "y", "y2"):
        for prop in (
            "from",
            "to",
            "inc",
            "type",
            "showAxes",
            "ticks",
            "minorTicks",
            "showLabels",
            "showlabel",
            "label.show",
            "label.table",
            "label.type",
            "label.pt",
            "label.font",
            "label.rotate",
            "thickness",
            "tickthickness",
            "atZero",
        ):
            key = f"{axis_name}.{prop}"
            state[key] = (
                layer.get_int(key)
                if prop
                in {
                    "type",
                    "showAxes",
                    "ticks",
                    "minorTicks",
                    "showLabels",
                    "showlabel",
                    "label.show",
                    "label.table",
                    "label.type",
                    "atZero",
                }
                else layer.get_float(key)
            )
    for key in ("x2.ticks", "x2.showlabel", "x2.label.show"):
        state[key] = layer.get_int(key)

    style = _figure_style(preparation)
    expected_font_code = _origin_font_code(op, style.font_family)
    state["font_code_expected"] = expected_font_code
    expected_y_labels = (
        0 if preparation.plot_spec.plot_kind == "stacked_line" else 3 if preparation.plot_spec.y2_title else 1
    )
    if int(state["x.showLabels"]) != 1 or int(state["y.showLabels"]) != expected_y_labels:
        raise OriginDrawError("Origin did not keep the expected bottom/left axis labels visible.")
    if int(state["x.atZero"]) != 0 or int(state["y.atZero"]) != 0:
        raise OriginDrawError("Origin kept an unwanted zero-axis line inside the plot.")
    if int(state["x.showAxes"]) != 3 or int(state["y.showAxes"]) != 3:
        raise OriginDrawError("Origin did not keep the complete bottom/top and left/right frame.")
    expected_x_label_type = 2 if preparation.plot_spec.category_column else 1
    if int(state["x.label.type"]) != expected_x_label_type:
        raise OriginDrawError("Origin X tick-label type does not match the plot contract.")
    if int(state["x.label.table"]) != 0:
        raise OriginDrawError("Origin kept an inherited X tick-label table.")
    expected_x_axis_type = 2 if preparation.plot_spec.x_scale == "log10" else {0, 1}
    expected_y_axis_type = 2 if preparation.plot_spec.y_scale == "log10" else {0, 1}
    x_axis_type = int(state["x.type"])
    y_axis_type = int(state["y.type"])
    if (
        x_axis_type != expected_x_axis_type
        if isinstance(expected_x_axis_type, int)
        else x_axis_type not in expected_x_axis_type
    ):
        raise OriginDrawError("Origin X scale type does not match the plot contract.")
    if (
        y_axis_type != expected_y_axis_type
        if isinstance(expected_y_axis_type, int)
        else y_axis_type not in expected_y_axis_type
    ):
        raise OriginDrawError("Origin Y scale type does not match the plot contract.")
    _verify_axis_numeric_contract(state, preparation)
    for axis_name in ("x", "y"):
        if abs(float(state[f"{axis_name}.label.pt"]) - style.tick_label_size_pt) > 0.05:
            raise OriginDrawError(f"Origin {axis_name} tick labels are not {style.tick_label_size_pt:g} pt.")
        if abs(float(state[f"{axis_name}.thickness"]) - style.frame_line_width_pt) > 0.05:
            raise OriginDrawError(f"Origin {axis_name} frame is not {style.frame_line_width_pt:g} pt.")
        if int(round(float(state[f"{axis_name}.label.font"]))) != expected_font_code:
            raise OriginDrawError(f"Origin {axis_name} tick-label font does not match {style.font_family}.")
    expected_x_rotation = (
        float(preparation.plot_spec.display_plan.category_label_rotation_deg)
        if preparation.plot_spec.category_column
        else 0.0
    )
    if abs(float(state["x.label.rotate"]) - expected_x_rotation) > 0.05:
        raise OriginDrawError("Origin X tick-label rotation does not match the plot contract.")
    if abs(float(state["y.label.rotate"])) > 0.05:
        raise OriginDrawError("Origin Y tick labels inherited an unwanted rotation.")
    if preparation.plot_spec.y2_title and int(state["y2.showLabels"]) != 3:
        raise OriginDrawError("Origin did not keep the right Y axis labels visible.")
    if preparation.plot_spec.y2_title:
        if abs(float(state["y2.label.pt"]) - style.tick_label_size_pt) > 0.05:
            raise OriginDrawError("Origin right-Y tick-label size verification failed.")
        if int(round(float(state["y2.label.font"]))) != expected_font_code:
            raise OriginDrawError("Origin right-Y tick-label font verification failed.")
    tick_dir = getattr(style, "tick_direction", None)
    top_ticks = bool(getattr(style, "top_ticks", False))
    right_ticks_opt = getattr(style, "right_ticks", None)
    if tick_dir is not None or top_ticks or right_ticks_opt is not None:
        categorical = preparation.plot_spec.category_column is not None
        dual_y = preparation.plot_spec.y2_title is not None
        x_minor_default = (
            0 if categorical else 8 if preparation.plot_spec.x_scale == "log10"
            else 4 if preparation.template_id == "xrd" else 1
        )
        x_minor_opt = getattr(style, "x_minor_ticks", None)
        x_minor = x_minor_default if x_minor_opt is None else int(x_minor_opt)
        y_minor = 1 if getattr(style, "y_minor_ticks", None) is None else int(style.y_minor_ticks)
        y2_minor = 1 if getattr(style, "y2_minor_ticks", None) is None else int(style.y2_minor_ticks)
        right_ticks = dual_y if right_ticks_opt is None else bool(right_ticks_opt)
        expected_ticks: dict[str, int] = {
            "x.ticks": _axis_ticks_code(show_ticks=True, minor_ticks=x_minor, style=style),
            "x2.ticks": _axis_ticks_code(
                show_ticks=top_ticks, minor_ticks=x_minor if top_ticks else 0, style=style
            ),
            "y2.ticks": _axis_ticks_code(
                show_ticks=right_ticks, minor_ticks=y2_minor if right_ticks else 0, style=style
            ),
        }
        if preparation.plot_spec.plot_kind != "stacked_line":
            expected_ticks["y.ticks"] = _axis_ticks_code(show_ticks=True, minor_ticks=y_minor, style=style)
        for key, expected_code in expected_ticks.items():
            if int(state[key]) != expected_code:
                raise OriginDrawError(
                    f"Origin {key} verification failed: got {state[key]}, expected {expected_code}."
                )
    return state


def _verify_plots(
    op: Any,
    table: OriginTablePlan,
    main_plots: dict[str, Any],
    error_plots: dict[str, Any],
    bar_transparency: dict[str, float],
    style: AdaptiveOriginStyle,
) -> dict[str, Any]:
    report_keys = _series_report_keys(table.series)
    has_right_axis = any(item.axis == "right" for item in table.series)
    line_styles: dict[str, float] = {}
    transparency: dict[str, float] = {}
    y_axes: dict[str, int] = {}
    for index, item in enumerate(table.series, start=1):
        rkey = report_keys[item.source_column]
        plot = main_plots.get(item.source_column, main_plots.get(item.label))
        if plot is None:
            raise OriginDrawError(f"Origin plot is missing during verification: {item.label}")
        transparency[rkey] = float(plot.transparency)
        if item.plot_type in {"l", "y"}:
            try:
                line_styles[rkey] = verify_plot_line_style(
                    op,
                    plot,
                    item.line_style,
                    variable_name=f"__osc_line_style_{index}",
                )
            except RuntimeError as exc:
                raise OriginDrawError(
                    f"Origin line style verification failed for {item.label}: {exc}"
                ) from exc
        if has_right_axis:
            try:
                y_axes[rkey] = verify_plot_y_axis(
                    op,
                    plot,
                    item.axis,
                    variable_name=f"__osc_ay_{index}",
                )
            except RuntimeError as exc:
                raise OriginDrawError(f"Origin Y-axis assignment failed for {item.label}: {exc}") from exc
    line_plots = {
        report_keys[item.source_column]: main_plots.get(item.source_column, main_plots.get(item.label))
        for item in table.series
        if item.plot_type in {"l", "y"}
    }
    scatter_keys = {
        item.source_column
        for item in table.series
        if item.plot_type in {"s", "y"} and not item.is_phase_tick
    }
    bar_plots = {
        report_keys[item.source_column]: main_plots.get(item.source_column, main_plots.get(item.label))
        for item in table.series
        if item.plot_type == "c"
    }
    try:
        state: dict[str, Any] = {
            "line_widths": (
                verify_plot_line_widths(op, line_plots, style.plot_line_width_pt) if line_plots else {}
            ),
            "bar_border_widths": (
                verify_column_border_widths(op, bar_plots, style.bar_border_width_pt) if bar_plots else {}
            ),
            "bar_transparency_percent": bar_transparency,
            "error_bar_widths": (
                verify_plot_line_widths(op, error_plots, style.error_bar_width_pt) if error_plots else {}
            ),
            "symbols": {
                report_keys[item.source_column]: verify_symbol_style(
                    op,
                    main_plots.get(item.source_column, main_plots.get(item.label)),
                    expected_size_pt=item.marker_size_pt,
                    expected_edge_percent=MARKER_EDGE_PERCENT,
                    expected_symbol_kind=item.symbol_kind,
                    expected_symbol_interior=None if item.is_phase_tick else item.symbol_interior,
                )
                for item in table.series
                if item.source_column in scatter_keys
            },
            "phase_ticks": {
                report_keys[item.source_column]: {
                    "source_x_column": item.x_column,
                    "helper_y_column": item.plot_column,
                    "origin_range": main_plots.get(item.source_column, main_plots.get(item.label)).lt_range(),
                    "symbol_kind": int(
                        main_plots.get(item.source_column, main_plots.get(item.label)).symbol_kind
                    ),
                    "expected_symbol_kind": int(item.symbol_kind or 0),
                }
                for item in table.series
                if item.is_phase_tick
            },
            "colors": {
                report_keys[item.source_column]: (
                    verify_column_colors if item.plot_type == "c" else verify_plot_color
                )(
                    op,
                    main_plots.get(item.source_column, main_plots.get(item.label)),
                    item.color,
                    variable_name=f"__osc_color_{index}",
                )
                for index, item in enumerate(table.series)
            },
            "line_styles": line_styles,
            "transparency_percent": transparency,
            **({"y_axes": y_axes} if y_axes else {}),
        }
    except RuntimeError as exc:
        raise OriginDrawError(str(exc)) from exc
    for label, phase_state in state["phase_ticks"].items():
        if phase_state["symbol_kind"] != phase_state["expected_symbol_kind"]:
            raise OriginDrawError(
                f"Origin phase-tick symbol for {label} is "
                f"{phase_state['symbol_kind']}, expected "
                f"{phase_state['expected_symbol_kind']}."
            )
    return state


def _add_uv_vis_inset(
    op: Any,
    graph: Any,
    worksheet: Any,
    preparation: ScientificPreparation,
) -> dict[str, Any] | None:
    spec = preparation.plot_spec
    if spec.plot_kind != "uv_vis" or not spec.inset_series:
        return None
    if spec.inset_x_column is None or spec.inset_axis_plan is None:
        raise OriginDrawError("UV-Vis Tauc inset plan is incomplete.")
    graph.activate()
    if not op.lt_exec("layadd type:=inset;"):
        raise OriginDrawError("Origin rejected the verified inset-layer command.")
    if len(graph) != 2:
        raise OriginDrawError(f"Origin created {len(graph)} UV-Vis layers instead of two.")
    inset = graph[1]
    inset.set_int("unit", 1)
    inset.set_float("left", 56.0)
    inset.set_float("top", 9.0)
    inset.set_float("width", 36.0)
    inset.set_float("height", 43.0)
    style = _figure_style(preparation)
    inset_style = replace(
        style,
        axis_title_size_pt=style.inset_axis_title_size_pt,
        tick_label_size_pt=style.inset_tick_label_size_pt,
        frame_line_width_pt=style.inset_frame_line_width_pt,
        plot_line_width_pt=max(1.5, style.plot_line_width_pt * 0.78),
        major_tick_length_pt=max(3.6, style.major_tick_length_pt * 0.72),
        minor_tick_length_pt=max(2.0, style.minor_tick_length_pt * 0.70),
    )
    colors = palette_colors(style.palette_name)
    plots: list[dict[str, Any]] = []
    for series in spec.inset_series:
        plot_type = "l" if series.series_role == "fit" else "y"
        plot = inset.add_plot(
            worksheet,
            series.source_column,
            spec.inset_x_column,
            type=plot_type,
        )
        if plot is None:
            raise OriginDrawError("Origin could not add all Tauc inset plots.")
        color = "#27343D" if series.series_role == "fit" else colors[2 % len(colors)]
        plot.color = color
        plot.set_cmd(
            f"-c color({color})",
            f"-w {pt_to_origin_width_units(inset_style.plot_line_width_pt)}",
            "-d 0",
        )
        if plot_type == "y":
            plot.symbol_kind = 2
            plot.symbol_interior = 2
            plot.symbol_size = 3.8
            plot.set_cmd("-kh 45")
        plots.append(
            {
                "source_column": series.source_column,
                "series_role": series.series_role,
                "plot_range": plot.lt_range(),
                "color": color,
                "plot_type": plot_type,
            }
        )
    inset.rescale()
    _style_axis(
        inset,
        "x",
        visible=True,
        numeric_labels=True,
        minor_ticks=1,
        style=inset_style,
        font_code=_origin_font_code(op, inset_style.font_family),
    )
    _style_axis(
        inset,
        "x2",
        visible=False,
        numeric_labels=True,
        minor_ticks=0,
        style=inset_style,
        font_code=_origin_font_code(op, inset_style.font_family),
    )
    _style_axis(
        inset,
        "y",
        visible=True,
        numeric_labels=True,
        minor_ticks=1,
        style=inset_style,
        font_code=_origin_font_code(op, inset_style.font_family),
    )
    _style_axis(
        inset,
        "y2",
        visible=False,
        numeric_labels=True,
        minor_ticks=0,
        style=inset_style,
        font_code=_origin_font_code(op, inset_style.font_family),
    )
    inset.set_int("x.showLabels", 1)
    inset.set_int("y.showLabels", 1)
    _apply_axis_label_font(op, inset, ("x", "y"), inset_style)
    plan = spec.inset_axis_plan
    inset.axis("x").set_limits(plan.x_from, plan.x_to, plan.x_step)
    inset.axis("y").set_limits(plan.y_from, plan.y_to, plan.y_step)
    inset.axis("x").title = spec.inset_x_title or ""
    inset.axis("y").title = spec.inset_y_title or ""
    x_title = inset.label("xb")
    y_title = inset.label("yl")
    if x_title is None or y_title is None:
        raise OriginDrawError("Origin Tauc inset axis-title objects are missing.")
    x_title.text = rf"\b({spec.inset_x_title or ''})"
    y_title.text = rf"\b({spec.inset_y_title or ''})"
    _style_label(x_title, inset_style.axis_title_size_pt)
    _style_label(y_title, inset_style.axis_title_size_pt)
    x_title.set_int("attach", 1)
    y_title.set_int("attach", 1)
    inset_font_code = _origin_font_code(op, inset_style.font_family)
    inset_font_expr = labtalk_font_expr(inset_style.font_family)
    x_title.set_int("font", inset_font_code)
    y_title.set_int("font", inset_font_code)
    inset.obj.LT_execute(
        f"xb.font={inset_font_expr};xb.bold=1;xb.fsize={inset_style.axis_title_size_pt};"
        f"yl.font={inset_font_expr};yl.bold=1;yl.fsize={inset_style.axis_title_size_pt};"
    )
    if bool(getattr(style, "transparent_background", False)):
        inset.set_int("color", 0)
    inset.obj.LT_execute("doc -uw;")
    _position_axis_titles_on_page(
        op,
        inset,
        {"x_title": x_title, "y_title": y_title},
    )
    inset.obj.LT_execute("doc -uw;")
    for name in ("Legend", "legend"):
        with suppress(Exception):
            label = inset.label(name)
            if label is not None:
                label.remove()
    annotation = None
    if spec.inset_annotation:
        x_span = float(plan.x_to - plan.x_from)
        y_span = float(plan.y_to - plan.y_from)
        annotation = inset.add_label(
            spec.inset_annotation,
            float(plan.x_from + x_span * 0.07),
            float(plan.y_from + y_span * 0.10),
        )
        if annotation is None:
            raise OriginDrawError("Origin could not add the user-provided band-gap annotation.")
        _style_label(annotation, inset_style.tick_label_size_pt, bold=True)
        annotation.set_int("font", _origin_font_code(op, inset_style.font_family))
        annotation.color = op.ocolor("#27343D")
    inset.activate()
    op.lt_exec("doc -uw;")
    geometry_readback = read_layer_geometry_percent(op, inset)
    geometry = {
        "left": float(geometry_readback["left_percent"]),
        "top": float(geometry_readback["top_percent"]),
        "width": float(geometry_readback["width_percent"]),
        "height": float(geometry_readback["height_percent"]),
    }
    if geometry["left"] + geometry["width"] > 100.05 or geometry["top"] + geometry["height"] > 100.05:
        raise OriginDrawError("Origin Tauc inset extends beyond the page.")
    axis_state = {
        key: float(inset.get_float(key))
        for key in (
            "x.from",
            "x.to",
            "x.inc",
            "x.label.pt",
            "x.label.font",
            "x.thickness",
            "y.from",
            "y.to",
            "y.inc",
            "y.label.pt",
            "y.label.font",
            "y.thickness",
        )
    }
    for axis_name in ("x", "y"):
        if abs(axis_state[f"{axis_name}.label.pt"] - inset_style.tick_label_size_pt) > 0.05:
            raise OriginDrawError("Origin Tauc inset tick-label size verification failed.")
        if int(round(axis_state[f"{axis_name}.label.font"])) != _origin_font_code(
            op, inset_style.font_family
        ):
            raise OriginDrawError("Origin Tauc inset tick-label font verification failed.")
    text_state = {
        "x_title_pt": float(x_title.get_float("fsize")),
        "y_title_pt": float(y_title.get_float("fsize")),
        "x_title_attach": int(x_title.get_int("attach")),
        "y_title_attach": int(y_title.get_int("attach")),
        "annotation_pt": float(annotation.get_float("fsize")) if annotation is not None else None,
    }
    if any(
        abs(float(text_state[key]) - inset_style.axis_title_size_pt) > 0.05
        for key in ("x_title_pt", "y_title_pt")
    ):
        raise OriginDrawError("Origin Tauc inset title-size verification failed.")
    if text_state["x_title_attach"] not in {0, 1, 2} or text_state["y_title_attach"] not in {0, 1, 2}:
        raise OriginDrawError("Origin Tauc inset titles use an unknown attachment mode.")
    inset_labels = {"x_title": x_title, "y_title": y_title}
    if annotation is not None:
        inset_labels["annotation"] = annotation
    try:
        text_state.update(verify_text_fonts(op, inset_labels, inset_style.font_family))
    except RuntimeError as exc:
        raise OriginDrawError(str(exc)) from exc
    return {
        "command": "layadd type:=inset;",
        "layer_count": len(graph),
        "geometry_percent": geometry,
        "geometry_readback": geometry_readback,
        "axis_state": axis_state,
        "text_state": text_state,
        "plots": plots,
        "annotation_from_input": spec.inset_annotation,
        "calculation_performed": False,
    }


def _build_origin_graph(
    op: Any,
    frame: pd.DataFrame,
    output: RunOutput,
    preparation: ScientificPreparation,
) -> tuple[Any, dict[str, Any]]:
    table = _prepare_origin_table(frame, preparation)
    style = _figure_style(preparation)
    worksheet = op.new_sheet("w", f"{preparation.template_id.upper()} Input")
    if worksheet is None:
        raise OriginDrawError("Origin could not create the scientific input worksheet.")
    worksheet.from_df(table.frame)
    worksheet.cols_axis()

    graph = op.new_graph(f"{preparation.template_id.upper()} Figure", template="Line")
    if graph is None:
        raise OriginDrawError("Origin could not create a graph from the Line template.")
    layer = graph[0]
    dual_y = preparation.plot_spec.y2_title is not None
    geometry = _apply_page_layer(
        op,
        graph,
        layer,
        dual_y=dual_y,
        preparation=preparation,
    )
    category_rotation = preparation.plot_spec.display_plan.category_label_rotation_deg
    if category_rotation:
        layer_left = max(style.layer_left_percent, 18.0) if dual_y else style.layer_left_percent
        layer_width = min(style.layer_width_percent, 76.0) if dual_y else style.layer_width_percent
        layer.set_float("height", style.layer_height_percent)
        geometry = verify_page_and_layer(
            graph,
            layer,
            origin=op,
            style=style,
            expected_layer={
                "left_percent": layer_left,
                "width_percent": layer_width,
                "height_percent": style.layer_height_percent,
            },
        )

    x_column = table.category_column or table.x_column
    if x_column is None:
        raise OriginDrawError("Scientific plot plan has no X or category column.")
    main_plots: dict[str, Any] = {}
    error_plots: dict[str, Any] = {}
    report_keys = _series_report_keys(table.series)
    for series in table.series:
        main, errors = _add_plot(
            op,
            layer,
            worksheet,
            series,
            series.x_column or x_column,
            style,
        )
        main_plots[series.source_column] = main
        rkey = report_keys[series.source_column]
        for index, error in enumerate(errors, start=1):
            error_plots[f"{rkey} error {index}"] = error
    bar_transparency = _set_bar_transparency(layer, table, main_plots, style)

    layer.rescale()
    _style_axes(op, layer, preparation)
    _apply_axis_limits(layer, frame, table, preparation)
    title_labels = _set_axis_titles(op, layer, preparation)
    legend_entries = [item for item in table.series if not item.is_reference]
    if preparation.plot_spec.plot_kind == "paired_trajectory":
        legend_entries = []
    legend = _style_legend(op, layer, legend_entries, main_plots, style)
    transparent = bool(getattr(style, "transparent_background", False))
    graph.activate()
    if transparent:
        apply_transparent_background(graph, [layer])
    else:
        graph.set_int("background", op.ocolor("#FFFFFF"))
    _clean_numeric_x_axis(op, graph)
    _style_axes(op, layer, preparation)
    _apply_axis_limits(layer, frame, table, preparation)
    _bind_category_labels(layer, worksheet, table)
    _apply_axis_label_font(
        op,
        layer,
        ("x", "y", "y2") if preparation.plot_spec.y2_title else ("x", "y"),
        style,
    )
    if category_rotation:
        # Official LabTalk Layer.Axis.Label.rotate property.  Apply it after
        # dataset-backed category labels are bound because ``axis -ps`` can
        # replace the visible label object.
        if not layer.obj.LT_execute(f"layer.x.label.rotate={category_rotation:g};"):
            raise OriginDrawError("Origin could not rotate category tick labels.")
        if abs(layer.get_float("x.label.rotate") - category_rotation) > 0.05:
            raise OriginDrawError("Origin did not keep the planned category-label rotation.")
    for label in title_labels.values():
        if label is not None:
            label.set_int("show", 1)
    op.lt_exec("doc -uw;")
    _position_axis_titles_on_page(op, layer, title_labels, style=style)
    op.lt_exec("doc -uw;")
    if category_rotation:
        _position_rotated_category_title(op, title_labels["x_title"], layer)
    else:
        _position_x_title(op, title_labels["x_title"], style)
    op.lt_exec("doc -uw;")

    bland_labels = _add_bland_altman_labels(op, layer, preparation)
    title_labels.update(bland_labels)
    legend_geometry = _position_publication_legend(op, layer, legend, style, dual_y=dual_y)

    axis_state = _read_axis_state(op, layer, preparation)
    axis_state["x.label.rotate"] = layer.get_float("x.label.rotate")
    title_state = _title_geometry(op, title_labels)
    expected_text = {name: style.axis_title_size_pt for name in title_labels}
    for name in bland_labels:
        expected_text[name] = float(round(style.legend_size_pt * 0.88))
    if legend is not None:
        title_labels["legend"] = legend
        expected_text["legend"] = style.legend_size_pt
    try:
        text_state = verify_text_sizes(title_labels, expected_text)
        font_state = verify_text_fonts(op, title_labels, style.font_family)
    except RuntimeError as exc:
        raise OriginDrawError(str(exc)) from exc
    plot_state = _verify_plots(
        op,
        table,
        main_plots,
        error_plots,
        bar_transparency,
        style,
    )
    inset_state = _add_uv_vis_inset(op, graph, worksheet, preparation)
    active_layers = [layer, graph[1]] if inset_state is not None and len(graph) > 1 else [layer]
    if transparent:
        apply_transparent_background(graph, active_layers)
        op.lt_exec("doc -uw;")
    try:
        background_state = verify_background_state(graph, active_layers, transparent=transparent)
    except RuntimeError as exc:
        raise OriginDrawError(str(exc)) from exc

    output.result_opju.unlink(missing_ok=True)
    if not op.save(str(output.result_opju)):
        raise OriginDrawError("Origin did not save result.opju")
    require_nonempty(output.result_opju)

    report = {
        **geometry,
        "template_id": preparation.template_id,
        "plan_digest": preparation.plan_digest,
        "plot_spec": asdict(preparation.plot_spec),
        "source_sha256": preparation.source_sha256,
        "source_columns": list(preparation.source_columns),
        "origin_helper_columns": list(table.helper_columns),
        "origin_phase_tick_columns": list(table.phase_tick_columns),
        "origin_series_columns": [asdict(item) for item in table.series],
        "origin_axis_state": axis_state,
        "origin_background_state": background_state,
        "origin_text_state": {
            **legend_geometry,
            **text_state,
            **font_state,
            **title_state,
            "font_family_expected": style.font_family,
            "axis_title_size_pt": style.axis_title_size_pt,
            "tick_label_size_pt": style.tick_label_size_pt,
            "legend_size_pt": style.legend_size_pt,
            "plot_set_w_units": pt_to_origin_width_units(style.plot_line_width_pt),
            "frame_line_width_pt": style.frame_line_width_pt,
            "adaptive_profile": style.to_dict(),
            "legend.showframe": (int(legend.get_int("showframe")) if legend is not None else None),
        },
        "origin_plot_state": plot_state,
        "origin_phase_tick_state": plot_state["phase_ticks"],
        "origin_inset_state": inset_state,
        "source_data_modified": not table.source_frame_unchanged,
    }
    return graph, report


def run_scientific_template(
    manifest: TemplateManifest,
    frame: pd.DataFrame,
    output: RunOutput,
    logger: RunLogger,
    *,
    keep_origin_open: bool = True,
    preparation: ScientificPreparation | None = None,
) -> dict[str, Any]:
    resolved = _resolve_preparation(manifest, frame, output, preparation)
    style = _figure_style(resolved)
    transparent = bool(getattr(style, "transparent_background", False))
    output_svg = (
        getattr(output, "result_svg", output.output_dir / "result.svg")
        if bool(getattr(style, "export_svg", False))
        else None
    )
    with OriginSession(keep_open=keep_origin_open) as session:
        op = session.op
        if op is None or session.environment is None:
            raise OriginDrawError("Origin session was not initialized")
        logger.write(f"Origin connected: version {session.environment.origin_version}")
        graph, verify_report = _build_origin_graph(op, frame, output, resolved)
        exports = export_graph(
            op,
            graph,
            output.result_png,
            output.result_pdf,
            output.result_tif,
            transparent_background=transparent,
            output_svg=output_svg,
        )
        verify_report["exports"] = exports
        write_json(output.origin_verify_report, verify_report)
        write_json(
            output.environment_report,
            {
                "backend": "Origin",
                **session.environment.to_dict(),
            },
        )
        logger.write("Scientific Origin graph verified and exported")
    payload: dict[str, Any] = {
        "opju": str(output.result_opju),
        "png": str(output.result_png),
        "pdf": str(output.result_pdf),
        "tif": str(output.result_tif),
        "verify": verify_report,
    }
    if output_svg is not None and exports.get("svg"):
        payload["svg"] = str(output_svg)
    return payload


__all__ = [
    "DUAL_Y_LAYER_LEFT_PERCENT",
    "DUAL_Y_LAYER_WIDTH_PERCENT",
    "GENERAL_LAYER_LEFT_PERCENT",
    "GENERAL_LAYER_WIDTH_PERCENT",
    "ORIGIN_PHASE_TICK_SYMBOL_KIND",
    "OriginSeriesPlan",
    "OriginTablePlan",
    "_prepare_origin_table",
    "_set_borderless_legend",
    "run_scientific_template",
]
