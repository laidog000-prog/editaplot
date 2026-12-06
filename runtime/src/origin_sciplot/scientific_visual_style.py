"""Deterministic visual-only overrides for immutable scientific-table plans."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from .scientific_visual import (
    LEGEND_POSITIONS,
    ORIGIN_LINE_STYLE_CODES,
    ORIGIN_SYMBOL_INTERIOR_CODES,
    ORIGIN_SYMBOL_KIND_CODES,
    ORIGIN_TICK_DIRECTION_CODES,
    VALID_FONT_FAMILY_RE,
    AdaptiveOriginStyle,
    validate_display_label,
)
from .scientific_workflow import (
    ScientificPreparation,
    ScientificSeries,
    ScientificWorkflowError,
    _legend_label_length,
    _scientific_plan_digest,
    apply_scientific_palette_override,
    apply_scientific_text_overrides,
)

SCIENTIFIC_VISUAL_STYLE_REPORT_VERSION = "1.0"
SCIENTIFIC_VISUAL_STYLE_KEYS = frozenset({
    "font_family", "page_size_cm", "box_aspect", "font_scale", "axis_title_size_pt",
    "tick_label_size_pt", "legend_size_pt", "line_width_pt", "frame_line_width_pt",
    "bar_border_width_pt", "error_bar_width_pt", "fill_transparency_percent", "palette_id",
    "series_colors", "plot_mode", "series_plot_types", "line_style", "symbol_kind",
    "symbol_interior", "marker_size_pt", "x_from", "x_to", "x_step", "y_from", "y_to",
    "y_step", "y2_from", "y2_to", "y2_step", "x_minor_ticks", "y_minor_ticks",
    "y2_minor_ticks", "tick_direction", "top_ticks", "right_ticks",
    "category_label_rotation_deg", "legend_visible", "legend_frame", "legend_position",
    "legend_columns", "legend_labels", "transparent_background", "export_svg",
})

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_PLOT_TYPE_ALIASES = {
    "line": "l", "l": "l", "line_symbol": "y", "y": "y", "scatter": "s", "s": "s", "bar": "c", "c": "c",
}
_DEFAULT_SYMBOL_CYCLE = (2, 1, 5, 3, 4, 18, 15, 16, 17, 19)
_VALID_LINE_INTS = frozenset(ORIGIN_LINE_STYLE_CODES.values())
_VALID_SYMBOL_INTS = frozenset(ORIGIN_SYMBOL_KIND_CODES.values())
_VALID_INTERIOR_INTS = frozenset(ORIGIN_SYMBOL_INTERIOR_CODES.values())
_WIDE_LEFT_KINDS = frozenset({"horizontal_bar", "forest", "heatmap", "shap_summary"})
_FLOAT_BOUNDS: dict[str, tuple[float, float]] = {
    "box_aspect": (0.3, 4.0), "font_scale": (0.4, 2.0), "axis_title_size_pt": (6.0, 48.0),
    "tick_label_size_pt": (6.0, 42.0), "legend_size_pt": (6.0, 42.0), "line_width_pt": (0.3, 8.0),
    "frame_line_width_pt": (0.3, 6.0), "bar_border_width_pt": (0.2, 6.0),
    "error_bar_width_pt": (0.2, 6.0), "fill_transparency_percent": (0.0, 95.0),
    "category_label_rotation_deg": (0.0, 90.0),
}
_AXIS_LIMIT_KEYS = (
    "x_from", "x_to", "x_step", "y_from", "y_to", "y_step", "y2_from", "y2_to", "y2_step",
)
_BOOL_KEYS = (
    "top_ticks", "right_ticks", "legend_visible", "legend_frame", "transparent_background", "export_svg",
)


class ScientificVisualStyleError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ScientificVisualStyleApplication:
    preparation: ScientificPreparation
    report: dict[str, Any]


def _canonical_hash(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _fail(message: str, *, code: str = "visual_style_invalid") -> ScientificVisualStyleError:
    return ScientificVisualStyleError(code, message)


def _finite_float(value: Any, key: str, *, lo: float | None = None, hi: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise _fail(f"{key} must be a finite number.")
    num = float(value)
    if (lo is not None and num < lo) or (hi is not None and num > hi):
        raise _fail(f"{key} must be in [{lo:g}, {hi:g}].")
    return round(num, 4)


def _bounded_int(value: Any, key: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise _fail(f"{key} must be an integer from {lo} to {hi}.")
    return int(value)


def _norm_code(value: Any, key: str, names: Mapping[str, int], valid: frozenset[int]) -> int:
    if isinstance(value, bool):
        raise _fail(f"{key} does not accept booleans.")
    if isinstance(value, int) and value in valid:
        return int(value)
    if isinstance(value, str):
        cleaned = value.strip().lower().replace("-", "_").replace(" ", "_")
        if cleaned in names:
            return names[cleaned]
    raise _fail(f"{key} has an unsupported value: {value!r}.")


def _norm_series_or_scalar(value: Any, key: str, parse_item: Any) -> Any:
    if isinstance(value, Mapping):
        if not value:
            raise _fail(f"{key} mapping must not be empty.")
        out: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str) or not k.strip():
                raise _fail(f"{key} keys must be non-empty strings.")
            out[k.strip()] = parse_item(v, key)
        return dict(sorted(out.items()))
    if isinstance(value, (list, tuple)):
        if not value:
            raise _fail(f"{key} list must not be empty.")
        return [parse_item(item, key) for item in value]
    return parse_item(value, key)


def normalize_scientific_visual_tokens(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if payload is None:
        return {}
    if not isinstance(payload, Mapping):
        raise _fail("Visual style must be a JSON object.")
    unknown = set(payload) - SCIENTIFIC_VISUAL_STYLE_KEYS
    if unknown:
        raise _fail(f"Unsupported visual style keys: {sorted(unknown)}.")
    result: dict[str, Any] = {}
    for key, value in payload.items():
        if key == "palette_id":
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise _fail("palette_id must be a non-empty string or null.")
            result[key] = value.strip() if isinstance(value, str) else None
        elif key == "font_family":
            if not isinstance(value, str) or not VALID_FONT_FAMILY_RE.fullmatch(value.strip()):
                raise _fail("font_family must be a safe font name (e.g. 'Arial' or 'Times New Roman').")
            result[key] = value.strip()
        elif key == "page_size_cm":
            if isinstance(value, Mapping):
                w, h = value.get("width"), value.get("height")
            elif isinstance(value, (list, tuple)) and len(value) == 2:
                w, h = value
            else:
                raise _fail("page_size_cm must be [width, height] or {width, height}.")
            result[key] = {
                "width": round(_finite_float(w, "page_size_cm.width", lo=8.0, hi=60.0), 3),
                "height": round(_finite_float(h, "page_size_cm.height", lo=8.0, hi=60.0), 3),
            }
        elif key in _FLOAT_BOUNDS:
            lo, hi = _FLOAT_BOUNDS[key]
            result[key] = round(_finite_float(value, key, lo=lo, hi=hi), 3)
        elif key in _AXIS_LIMIT_KEYS:
            val = _finite_float(value, key)
            if key.endswith("_step") and val == 0.0:
                raise _fail(f"{key} must be non-zero.")
            result[key] = val
        elif key in {"x_minor_ticks", "y_minor_ticks", "y2_minor_ticks"}:
            result[key] = _bounded_int(value, key, 0, 10)
        elif key == "legend_columns":
            result[key] = _bounded_int(value, key, 1, 8)
        elif key == "tick_direction":
            if not isinstance(value, str) or value.strip().lower() not in ORIGIN_TICK_DIRECTION_CODES:
                raise _fail(f"tick_direction must be one of {sorted(ORIGIN_TICK_DIRECTION_CODES)}.")
            result[key] = value.strip().lower()
        elif key == "legend_position":
            if not isinstance(value, str) or value.strip() not in LEGEND_POSITIONS:
                raise _fail(f"legend_position must be one of {list(LEGEND_POSITIONS)}.")
            result[key] = value.strip()
        elif key == "plot_mode":
            if not isinstance(value, str) or value.strip() not in {"line", "line_symbol", "scatter"}:
                raise _fail("plot_mode must be 'line', 'line_symbol', or 'scatter'.")
            result[key] = value.strip()
        elif key == "series_plot_types":
            if not isinstance(value, Mapping) or not value:
                raise _fail("series_plot_types must map series names to plot types.")
            parsed: dict[str, str] = {}
            for col, kind in value.items():
                if not isinstance(col, str) or not col.strip() or not isinstance(kind, str):
                    raise _fail("series_plot_types keys and values must be strings.")
                code = _PLOT_TYPE_ALIASES.get(kind.strip().lower())
                if code is None:
                    raise _fail(f"Unsupported plot type {kind!r} for {col!r}.")
                parsed[col.strip()] = code
            result[key] = dict(sorted(parsed.items()))
        elif key == "series_colors":
            if not isinstance(value, Mapping) or not value:
                raise _fail("series_colors must map series names to #RRGGBB values.")
            colors: dict[str, str] = {}
            for col, hv in value.items():
                if (
                    not isinstance(col, str)
                    or not col.strip()
                    or not isinstance(hv, str)
                    or not _HEX_COLOR_RE.fullmatch(hv.strip())
                ):
                    raise _fail("series_colors must map series names to #RRGGBB hex strings.")
                colors[col.strip()] = hv.strip().upper()
            result[key] = dict(sorted(colors.items()))
        elif key == "legend_labels":
            if not isinstance(value, Mapping) or not value:
                raise _fail("legend_labels must map source columns to display labels.")
            labels: dict[str, str] = {}
            for col, text in value.items():
                if not isinstance(col, str) or not col.strip():
                    raise _fail("legend_labels keys must be source column names.")
                try:
                    labels[col.strip()] = validate_display_label(text, field=f"legend_labels[{col!r}]")
                except ValueError as exc:
                    raise _fail(str(exc)) from exc
            result[key] = dict(sorted(labels.items()))
        elif key == "line_style":
            result[key] = _norm_series_or_scalar(
                value, key, lambda v, k: _norm_code(v, k, ORIGIN_LINE_STYLE_CODES, _VALID_LINE_INTS)
            )
        elif key == "symbol_kind":
            result[key] = _norm_series_or_scalar(
                value, key, lambda v, k: _norm_code(v, k, ORIGIN_SYMBOL_KIND_CODES, _VALID_SYMBOL_INTS)
            )
        elif key == "symbol_interior":
            result[key] = _norm_series_or_scalar(
                value, key, lambda v, k: _norm_code(v, k, ORIGIN_SYMBOL_INTERIOR_CODES, _VALID_INTERIOR_INTS)
            )
        elif key == "marker_size_pt":
            result[key] = _norm_series_or_scalar(
                value, key, lambda v, k: round(_finite_float(v, k, lo=0.0, hi=24.0), 3)
            )
        elif key in _BOOL_KEYS:
            if not isinstance(value, bool):
                raise _fail(f"{key} must be true or false.")
            result[key] = value
    return result


def _item(
    key: str,
    requested: object,
    *,
    resolved: object,
    reason: str,
    implementation: str | None = None,
) -> dict[str, object]:
    entry: dict[str, object] = {
        "token": key, "requested": requested, "resolved": resolved, "reason": reason,
    }
    if implementation is not None:
        entry["implementation"] = implementation
    return entry


def _resolve_series_mapping(
    series: tuple[ScientificSeries, ...],
    mapping: Mapping[str, Any],
    *,
    field_name: str,
    source: str,
    rejected: list[dict[str, object]],
) -> dict[str, Any]:
    by_source = {item.source_column: item.source_column for item in series}
    by_label = {item.label: item.source_column for item in series}
    accepted: dict[str, Any] = {}
    refused: dict[str, Any] = {}
    for key, val in mapping.items():
        target = by_source.get(key) or by_label.get(key)
        if target is None:
            refused[key] = val
        else:
            accepted[target] = val
    if refused:
        if source == "explicit_user":
            bad = sorted(refused)[0]
            raise _fail(
                f"Unknown visible series column or label in {field_name}: {bad!r}.",
                code="visual_style_unknown_series",
            )
        rejected.append(_item(field_name, refused, resolved={}, reason="unknown_series_column"))
    return accepted


def _apply_series_attr(
    series: tuple[ScientificSeries, ...],
    value: Any,
    attr: str,
    *,
    field_name: str,
    source: str,
    rejected: list[dict[str, object]],
) -> tuple[ScientificSeries, ...]:
    if isinstance(value, Mapping):
        resolved = _resolve_series_mapping(
            series, value, field_name=field_name, source=source, rejected=rejected
        )
        return tuple(
            replace(item, **{attr: resolved[item.source_column]})
            if item.source_column in resolved
            else item
            for item in series
        )
    if isinstance(value, list):
        return tuple(replace(item, **{attr: value[idx % len(value)]}) for idx, item in enumerate(series))
    return tuple(replace(item, **{attr: value}) for item in series)


def _resize_scientific_page(
    style: AdaptiveOriginStyle,
    *,
    plot_kind: str,
    dual_y: bool,
    rotation_deg: float,
    page_size: Mapping[str, float] | None,
    box_aspect: float | None,
    legend_label_len: int,
) -> AdaptiveOriginStyle:
    external = style.profile_name.endswith("-external-legend")
    cur_left = style.page_width_cm * style.layer_left_percent / 100.0
    cur_data_w = style.page_width_cm * style.layer_width_percent / 100.0
    cur_right = max(0.6, style.page_width_cm - cur_left - cur_data_w)
    cur_top = style.page_height_cm * style.layer_top_percent / 100.0
    cur_data_h = style.page_height_cm * style.layer_height_percent / 100.0
    cur_bottom = max(1.4, style.page_height_cm - cur_top - cur_data_h)

    pt_cm = 2.54 / 72.0
    typ_left = max(1.8, (style.tick_label_size_pt * 2.6 + style.axis_title_size_pt * 1.9) * pt_cm + 0.5)
    typ_bottom = max(
        1.7,
        (style.tick_label_size_pt * 1.6 + style.axis_title_size_pt * 1.8) * pt_cm
        + (1.5 if rotation_deg > 0 else 0.55),
    )
    typ_top = 1.6 if style.legend_position == "top" else max(0.55, style.tick_label_size_pt * pt_cm * 0.9)
    legend_col = max(5.2, min(14.0, 2.2 + legend_label_len * style.legend_size_pt * pt_cm * 0.52))
    dual_gutter = max(2.2, (style.tick_label_size_pt * 2.4 + style.axis_title_size_pt * 1.8) * pt_cm + 0.5)
    typ_right = (
        (dual_gutter + legend_col)
        if (external and dual_y)
        else legend_col
        if external
        else dual_gutter
        if dual_y
        else max(0.65, style.tick_label_size_pt * pt_cm * 1.1)
    )

    if page_size is not None:
        width_cm, height_cm = float(page_size["width"]), float(page_size["height"])
        left_m = min(
            max(1.4, min(cur_left, typ_left)),
            width_cm * (0.46 if plot_kind in _WIDE_LEFT_KINDS else 0.30),
        )
        right_m = min(
            max(0.55, min(cur_right, typ_right) if not external else typ_right),
            width_cm * (0.42 if external else 0.28 if dual_y else 0.12),
        )
        top_m = min(max(0.45, min(cur_top, typ_top)), height_cm * 0.18)
        bottom_m = min(max(1.3, min(cur_bottom, typ_bottom)), height_cm * 0.34)
        avail_w, avail_h = width_cm - left_m - right_m, height_cm - top_m - bottom_m
        if avail_w < 2.0 or avail_h < 2.0:
            raise _fail(
                "Requested page_size_cm is too small for readable axis titles and margins.",
                code="page_size_too_small_for_margins",
            )
        if box_aspect is not None:
            if avail_w / avail_h > box_aspect:
                data_h, data_w = avail_h, avail_h * box_aspect
                left_m += (avail_w - data_w) / 2.0
            else:
                data_w, data_h = avail_w, avail_w / box_aspect
                top_m += (avail_h - data_h) / 2.0
        else:
            data_w, data_h = avail_w, avail_h
    else:
        aspect = float(box_aspect if box_aspect is not None else 1.0)
        left_m = max(1.8, min(cur_left, typ_left) if plot_kind not in _WIDE_LEFT_KINDS else cur_left)
        right_m = typ_right if not external else max(cur_right, typ_right)
        top_m = max(0.55, min(cur_top, typ_top))
        bottom_m = max(1.6, min(cur_bottom, typ_bottom))
        data_h = cur_data_h
        data_w = data_h * aspect
        width_cm, height_cm = data_w + left_m + right_m, data_h + top_m + bottom_m
        if width_cm > 60.0:
            scale = (60.0 - left_m - right_m) / data_w
            data_w, data_h, width_cm = data_w * scale, data_h * scale, 60.0
            height_cm = max(8.0, data_h + top_m + bottom_m)
        elif width_cm < 8.0:
            width_cm = 8.0
            data_w = max(2.0, width_cm - left_m - right_m)
            data_h = data_w / aspect
            height_cm = max(8.0, data_h + top_m + bottom_m)

    return replace(
        style,
        page_width_cm=round(width_cm, 2),
        page_height_cm=round(height_cm, 2),
        layer_left_percent=round(left_m / width_cm * 100.0, 2),
        layer_top_percent=round(top_m / height_cm * 100.0, 2),
        layer_width_percent=round(data_w / width_cm * 100.0, 2),
        layer_height_percent=round(data_h / height_cm * 100.0, 2),
    )


def apply_scientific_visual_style(
    preparation: ScientificPreparation,
    tokens: Mapping[str, Any] | None,
    *,
    source: str = "explicit_user",
    locked_tokens: Mapping[str, Any] | None = None,
) -> ScientificVisualStyleApplication:
    """Apply style-only overrides without mutating source data or column roles."""

    if not isinstance(preparation, ScientificPreparation):
        raise _fail("Scientific visual style requires a ScientificPreparation.",
                    code="visual_style_preparation_invalid")
    requested = normalize_scientific_visual_tokens(tokens)
    locked = dict(locked_tokens or {})
    if set(locked) - SCIENTIFIC_VISUAL_STYLE_KEYS:
        raise _fail("Locked visual tokens contain unsupported fields.")
    input_digest = preparation.plan_digest
    semantic_snapshot = (
        preparation.source_sha256,
        preparation.source_columns,
        preparation.assignments,
        tuple(item.source_column for item in preparation.plot_spec.series),
        tuple(item.axis for item in preparation.plot_spec.series),
    )
    applied: list[dict[str, object]] = []
    retained: list[dict[str, object]] = []
    rejected: list[dict[str, object]] = []

    def take(key: str) -> tuple[bool, Any]:
        if key not in requested:
            return False, None
        val = requested[key]
        if key in locked:
            rejected.append(
                _item(key, val, resolved=locked[key], reason="explicit_user_visual_setting_has_precedence")
            )
            return False, None
        return True, val

    current = preparation
    # 1. Display-only legend labels first so downstream series lookup & legend width stay in sync.
    ok, labels_val = take("legend_labels")
    if ok:
        try:
            current = apply_scientific_text_overrides(current, legend_labels=labels_val)
        except ScientificWorkflowError as exc:
            if source == "explicit_user":
                raise _fail(str(exc), code=exc.code) from exc
            rejected.append(_item("legend_labels", labels_val, resolved={}, reason=exc.code))
        else:
            applied.append(
                _item("legend_labels", labels_val, resolved=labels_val,
                      reason="explicit_display_only_legend_labels",
                      implementation="immutable_source_columns_updated_series_labels")
            )

    spec = current.plot_spec
    style = spec.display_plan.figure_style
    if style is None:
        raise _fail("The selected template has no adaptive Origin style to customize.",
                    code="visual_style_profile_missing")
    series = spec.series
    marker_size_default = spec.display_plan.marker_size_pt
    rotation_deg = spec.display_plan.category_label_rotation_deg
    plot_mode_val = spec.plot_mode

    # 2. Plot mode, series plot types, line/symbol/marker settings (before palette so T2=A sees them).
    ok, mode_val = take("plot_mode")
    if ok:
        mode = str(mode_val)
        code = _PLOT_TYPE_ALIASES[mode]
        updated_series: list[ScientificSeries] = []
        for idx, item in enumerate(series):
            if spec.plot_kind == "bar_error" and item.axis == "left":
                updated_series.append(item)
            elif mode == "line":
                updated_series.append(replace(item, plot_type="l", symbol_kind=None, marker_size_pt=0.0))
            elif mode == "line_symbol":
                updated_series.append(
                    replace(
                        item,
                        plot_type="y",
                        line_style=0 if item.line_style is None else item.line_style,
                        symbol_kind=(
                            _DEFAULT_SYMBOL_CYCLE[idx % len(_DEFAULT_SYMBOL_CYCLE)]
                            if item.symbol_kind is None
                            else item.symbol_kind
                        ),
                        symbol_interior=0 if item.symbol_interior is None else item.symbol_interior,
                    )
                )
            else:
                updated_series.append(
                    replace(
                        item,
                        plot_type=code,
                        symbol_kind=(
                            _DEFAULT_SYMBOL_CYCLE[idx % len(_DEFAULT_SYMBOL_CYCLE)]
                            if item.symbol_kind is None
                            else item.symbol_kind
                        ),
                        symbol_interior=0 if item.symbol_interior is None else item.symbol_interior,
                    )
                )
        series = tuple(updated_series)
        if mode in {"line_symbol", "scatter"} and marker_size_default <= 0.0:
            marker_size_default = 5.5
        if current.template_id == "trend" and mode in {"line", "line_symbol"}:
            plot_mode_val = "line_symbol" if mode == "line_symbol" else "default"
        applied.append(
            _item("plot_mode", mode, resolved=mode, reason="explicit_series_plot_mode",
                  implementation="shared_preview_origin_plot_type")
        )

    ok, spt_val = take("series_plot_types")
    if ok:
        series = _apply_series_attr(
            series, spt_val, "plot_type", field_name="series_plot_types", source=source, rejected=rejected
        )
        applied.append(
            _item("series_plot_types", spt_val,
                  resolved={s.source_column: s.plot_type for s in series if s.plot_type},
                  reason="explicit_per_series_plot_type")
        )

    for field_name in ("line_style", "symbol_kind", "symbol_interior"):
        ok, field_val = take(field_name)
        if not ok:
            continue
        series = _apply_series_attr(
            series, field_val, field_name, field_name=field_name, source=source, rejected=rejected
        )
        if field_name == "symbol_kind":
            series = tuple(
                replace(
                    item,
                    plot_type=(
                        "y"
                        if (
                            item.plot_type in {None, "l"}
                            and (spec.plot_kind == "line" or item.axis == "right")
                        )
                        else item.plot_type
                    ),
                    symbol_interior=0 if item.symbol_interior is None else item.symbol_interior,
                )
                if item.symbol_kind not in {None, 0}
                else item
                for item in series
            )
            if marker_size_default <= 0.0 and any(
                item.symbol_kind not in {None, 0} and item.plot_type in {"y", "s"} for item in series
            ):
                marker_size_default = 5.5
        applied.append(
            _item(field_name, field_val, resolved={s.source_column: getattr(s, field_name) for s in series},
                  reason=f"explicit_{field_name}", implementation="shared_preview_origin_series_style")
        )

    ok, ms_val = take("marker_size_pt")
    if ok:
        if isinstance(ms_val, (int, float)):
            marker_size_default = float(ms_val)
            series = tuple(
                replace(item, marker_size_pt=float(ms_val)) if item.marker_size_pt is not None else item
                for item in series
            )
        else:
            series = _apply_series_attr(
                series, ms_val, "marker_size_pt", field_name="marker_size_pt",
                source=source, rejected=rejected,
            )
        applied.append(
            _item("marker_size_pt", ms_val, resolved=ms_val, reason="explicit_marker_size_pt",
                  implementation="origin_symbol_size_pt_and_preview_markersize")
        )

    series_changed = (
        series != spec.series
        or marker_size_default != spec.display_plan.marker_size_pt
        or plot_mode_val != spec.plot_mode
    )
    if series_changed:
        spec = replace(
            spec,
            plot_mode=plot_mode_val,
            series=series,
            display_plan=replace(spec.display_plan, marker_size_pt=marker_size_default),
        )
        current = replace(current, plot_spec=spec)

    # 3. Palette override (after redundant encoding is active).
    ok, pid = take("palette_id")
    if ok:
        if pid is None:
            retained.append(
                _item("palette_id", None, resolved=style.palette_name, reason="template_palette_retained")
            )
        else:
            try:
                current = apply_scientific_palette_override(current, palette_id=str(pid))
            except (ScientificWorkflowError, KeyError, ValueError) as exc:
                if source == "explicit_user":
                    raise _fail(str(exc), code=getattr(exc, "code", "palette_invalid")) from exc
                rejected.append(
                    _item("palette_id", pid, resolved=style.palette_name,
                          reason=getattr(exc, "code", "palette_invalid"))
                )
            else:
                spec = current.plot_spec
                style = spec.display_plan.figure_style  # type: ignore[assignment]
                applied.append(
                    _item("palette_id", pid, resolved=pid, reason="compatible_registered_palette",
                          implementation="shared_preview_origin_palette_name")
                )

    # 4. Exact per-series hex colors.
    ok, sc_val = take("series_colors")
    if ok:
        resolved_colors = _resolve_series_mapping(
            spec.series, sc_val, field_name="series_colors", source=source, rejected=rejected
        )
        if resolved_colors:
            spec = replace(
                spec,
                series=tuple(
                    replace(item, color=resolved_colors[item.source_column])
                    if item.source_column in resolved_colors
                    else item
                    for item in spec.series
                ),
            )
            applied.append(
                _item("series_colors", sc_val, resolved=resolved_colors,
                      reason="explicit_per_series_hex_colors", implementation="shared_preview_origin_hex_map")
            )

    # 5. Typography, strokes, ticks, rotation, axis limits.
    ok, font_val = take("font_family")
    if ok:
        style = replace(style, font_family=str(font_val))
        applied.append(
            _item("font_family", style.font_family, resolved=style.font_family,
                  reason="explicit_font_family", implementation="origin_labtalk_font_and_preview_font")
        )

    ok, fscale = take("font_scale")
    if ok:
        scale = float(fscale)
        style = replace(
            style,
            axis_title_size_pt=round(min(48.0, max(6.0, style.axis_title_size_pt * scale)), 2),
            tick_label_size_pt=round(min(42.0, max(6.0, style.tick_label_size_pt * scale)), 2),
            legend_size_pt=round(min(42.0, max(6.0, style.legend_size_pt * scale)), 2),
            inset_axis_title_size_pt=round(min(36.0, max(6.0, style.inset_axis_title_size_pt * scale)), 2),
            inset_tick_label_size_pt=round(min(32.0, max(6.0, style.inset_tick_label_size_pt * scale)), 2),
        )
        applied.append(
            _item("font_scale", scale, resolved={
                "axis_title_size_pt": style.axis_title_size_pt,
                "tick_label_size_pt": style.tick_label_size_pt,
                "legend_size_pt": style.legend_size_pt,
            }, reason="explicit_font_scale")
        )

    for key, style_field in (
        ("axis_title_size_pt", "axis_title_size_pt"),
        ("tick_label_size_pt", "tick_label_size_pt"),
        ("legend_size_pt", "legend_size_pt"),
        ("line_width_pt", "plot_line_width_pt"),
        ("frame_line_width_pt", "frame_line_width_pt"),
        ("bar_border_width_pt", "bar_border_width_pt"),
        ("error_bar_width_pt", "error_bar_width_pt"),
        ("fill_transparency_percent", "fill_transparency_percent"),
        ("tick_direction", "tick_direction"),
        ("top_ticks", "top_ticks"),
        ("right_ticks", "right_ticks"),
        ("x_minor_ticks", "x_minor_ticks"),
        ("y_minor_ticks", "y_minor_ticks"),
        ("y2_minor_ticks", "y2_minor_ticks"),
    ):
        ok, val = take(key)
        if ok:
            style = replace(style, **{style_field: val})
            applied.append(_item(key, val, resolved=val, reason=f"explicit_{key}"))

    ok, rot_val = take("category_label_rotation_deg")
    if ok:
        new_rot = float(rot_val)
        if new_rot == 0.0 and rotation_deg > 0.0 and style.layer_height_percent <= 68.5:
            style = replace(style, layer_height_percent=78.0)
        rotation_deg = new_rot
        applied.append(_item("category_label_rotation_deg", new_rot, resolved=new_rot,
                             reason="explicit_category_label_rotation"))

    axis_plan = spec.axis_plan
    axis_updates: dict[str, float | None] = {}
    for prefix in ("x", "y", "y2"):
        keys = (f"{prefix}_from", f"{prefix}_to", f"{prefix}_step")
        if not any(k in requested for k in keys):
            continue
        if prefix == "x" and spec.category_column is not None:
            raise _fail("Numeric X axis bounds/steps cannot be applied to categorical axes.",
                        code="visual_style_axis_incompatible")
        if prefix == "y2" and spec.y2_title is None:
            raise _fail("y2 axis bounds/steps require a dual-Y plot.",
                        code="visual_style_axis_incompatible")
        cur_from, cur_to, cur_step = (getattr(axis_plan, k) for k in keys)
        vals = [take(k) for k in keys]
        new_from = vals[0][1] if vals[0][0] else cur_from
        new_to = vals[1][1] if vals[1][0] else cur_to
        new_step = vals[2][1] if vals[2][0] else cur_step
        if new_from is not None and new_to is not None:
            if math.isclose(float(new_from), float(new_to)):
                raise _fail(f"{prefix}_from and {prefix}_to must differ.")
            if new_step is not None:
                mag = abs(float(new_step))
                new_step = -mag if float(new_from) > float(new_to) else mag
        for k, (is_set, req_v), resolved_v in zip(keys, vals, (new_from, new_to, new_step), strict=True):
            if is_set:
                axis_updates[k] = resolved_v
                applied.append(_item(k, req_v, resolved=resolved_v, reason=f"explicit_{k}"))
        if keys[2] not in axis_updates and new_step != cur_step:
            axis_updates[keys[2]] = new_step
    if axis_updates:
        axis_plan = replace(axis_plan, **axis_updates)  # type: ignore[arg-type]

    # 6. Legend visibility, frame, position, columns.
    legend_visible, legend_position = style.legend_visible, style.legend_position
    legend_frame, legend_columns = style.legend_frame, style.legend_columns
    ok, lp_val = take("legend_position")
    if ok:
        legend_position = str(lp_val)
        if legend_position == "none":
            legend_visible = False
        elif legend_position != "adaptive" and legend_visible is None:
            legend_visible = True
        applied.append(_item("legend_position", legend_position, resolved=legend_position,
                             reason="explicit_legend_position"))
    ok, lv_val = take("legend_visible")
    if ok:
        legend_visible = bool(lv_val)
        if not legend_visible:
            legend_position = "none"
        elif legend_position == "none":
            legend_position = "adaptive"
        applied.append(_item("legend_visible", legend_visible, resolved=legend_visible,
                             reason="explicit_legend_visible"))
    ok, lf_val = take("legend_frame")
    if ok:
        legend_frame = bool(lf_val)
        applied.append(_item("legend_frame", legend_frame, resolved=legend_frame,
                             reason="explicit_legend_frame",
                             implementation="origin_legend_showframe_and_preview_frameon"))
    ok, lc_val = take("legend_columns")
    if ok:
        legend_columns = int(lc_val)
        applied.append(_item("legend_columns", legend_columns, resolved=legend_columns,
                             reason="explicit_legend_columns"))

    was_ext = style.profile_name.endswith("-external-legend")
    wants_ext = legend_position == "outside_right" or (
        legend_position == "adaptive" and was_ext and legend_visible is not False
    )
    if wants_ext != was_ext:
        profile_name = (
            f"{style.profile_name}-external-legend"
            if wants_ext
            else style.profile_name.removesuffix("-external-legend")
        )
        if "page_size_cm" not in requested:
            left_cm = style.page_width_cm * style.layer_left_percent / 100.0
            data_cm = style.page_width_cm * style.layer_width_percent / 100.0
            if wants_ext:
                add_w = max(6.5, min(14.0, 2.5 + _legend_label_length(spec.series) * 0.30))
                new_w = round(style.page_width_cm + add_w, 2)
            else:
                new_w = round(max(12.0, left_cm + data_cm + (3.2 if spec.y2_title else 1.2)), 2)
            style = replace(
                style,
                profile_name=profile_name,
                page_width_cm=new_w,
                layer_left_percent=round(left_cm / new_w * 100.0, 2),
                layer_width_percent=round(data_cm / new_w * 100.0, 2),
            )
        else:
            style = replace(style, profile_name=profile_name)

    style = replace(
        style,
        legend_visible=legend_visible,
        legend_frame=legend_frame,
        legend_position=legend_position,
        legend_columns=legend_columns,
    )

    # 7. Physical page size and/or plot-box aspect ratio.
    ok_page, page_req = take("page_size_cm")
    ok_aspect, aspect_req = take("box_aspect")
    if ok_page or ok_aspect:
        style = _resize_scientific_page(
            style,
            plot_kind=spec.plot_kind,
            dual_y=spec.y2_title is not None,
            rotation_deg=rotation_deg,
            page_size=page_req if ok_page else None,
            box_aspect=float(aspect_req) if ok_aspect else None,
            legend_label_len=_legend_label_length(spec.series),
        )
        if ok_page:
            applied.append(_item(
                "page_size_cm", page_req,
                resolved={"width": style.page_width_cm, "height": style.page_height_cm},
                reason="explicit_physical_page_size",
                implementation="origin_page_width_height_and_preview_figsize",
            ))
        if ok_aspect:
            applied.append(_item("box_aspect", aspect_req, resolved=float(aspect_req),
                                 reason="explicit_plot_box_aspect"))

    # 8. Background transparency & optional SVG export.
    ok, tb_val = take("transparent_background")
    if ok:
        style = replace(style, transparent_background=bool(tb_val))
        applied.append(_item("transparent_background", bool(tb_val), resolved=bool(tb_val),
                             reason="explicit_transparent_background",
                             implementation="origin_basecolor_layer_color_0_and_rgba_export"))
    ok, svg_val = take("export_svg")
    if ok:
        style = replace(style, export_svg=bool(svg_val))
        applied.append(_item("export_svg", bool(svg_val), resolved=bool(svg_val),
                             reason="explicit_svg_export", implementation="origin_expgraph_type_svg"))

    updated_spec = replace(
        spec,
        axis_plan=axis_plan,
        display_plan=replace(spec.display_plan, category_label_rotation_deg=rotation_deg, figure_style=style),
    )
    updated = replace(
        current,
        plot_spec=updated_spec,
        plan_digest=_scientific_plan_digest(current, updated_spec),
    )
    if semantic_snapshot != (
        updated.source_sha256,
        updated.source_columns,
        updated.assignments,
        tuple(item.source_column for item in updated.plot_spec.series),
        tuple(item.axis for item in updated.plot_spec.series),
    ):
        raise _fail("A visual override attempted to change frozen scientific semantics.",
                    code="visual_style_semantics_changed")
    report: dict[str, Any] = {
        "report_version": SCIENTIFIC_VISUAL_STYLE_REPORT_VERSION,
        "source": source,
        "input_plan_digest": input_digest,
        "output_plan_digest": updated.plan_digest,
        "requested_tokens": requested,
        "locked_tokens": locked,
        "applied": applied,
        "retained_template_default": retained,
        "rejected": rejected,
        "execution_allowed": True,
        "safety": {
            "style_only": True,
            "source_values_changed": False,
            "scientific_elements_changed": False,
            "series_visibility_changed": False,
            "source_columns_changed": False,
            "unverified_origin_parameter_added": False,
        },
    }
    report["report_hash"] = _canonical_hash(report)
    return ScientificVisualStyleApplication(updated, report)


__all__ = [
    "SCIENTIFIC_VISUAL_STYLE_KEYS",
    "SCIENTIFIC_VISUAL_STYLE_REPORT_VERSION",
    "ScientificVisualStyleApplication",
    "ScientificVisualStyleError",
    "apply_scientific_visual_style",
    "normalize_scientific_visual_tokens",
]
