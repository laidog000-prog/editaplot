from __future__ import annotations

import hashlib
import io
import re
import sys
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from PIL import Image

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
RUNTIME = PRODUCT_ROOT / "runtime"
sys.path.insert(0, str(PRODUCT_ROOT / "skill" / "editaplot" / "scripts"))
sys.path.insert(0, str(RUNTIME / "src"))

from editaplot_core import (  # noqa: E402
    EditaPlotError,
    build_plan,
    build_worker_command,
    understand_data,
    validate_plan,
)
from origin_sciplot.origin_backend.export_utils import export_graph  # noqa: E402
from origin_sciplot.origin_backend.scientific_renderer import (  # noqa: E402
    _axis_ticks_code,
    _pack_legend_columns,
    _prepare_origin_table,
    _series_report_keys,
    _verify_plots,
)
from origin_sciplot.origin_backend.verify_utils import (  # noqa: E402
    apply_transparent_background,
    labtalk_font_expr,
    origin_font_code,
    verify_background_state,
    verify_plot_y_axis,
)
from origin_sciplot.reference_style import _payload_hash, apply_reference_style  # noqa: E402
from origin_sciplot.scientific_preview import render_scientific_preview_png  # noqa: E402
from origin_sciplot.scientific_visual import (  # noqa: E402
    origin_label_to_matplotlib,
    series_palette_colors,
    text_span_cm,
    validate_display_label,
)
from origin_sciplot.scientific_visual_style import (  # noqa: E402
    ScientificVisualStyleError,
    apply_scientific_visual_style,
)
from origin_sciplot.scientific_workflow import (  # noqa: E402
    ScientificColumnMapping,
    ScientificWorkflowError,
    apply_scientific_palette_override,
    prepare_scientific,
)
from origin_sciplot.xps_visual_style import apply_xps_visual_style  # noqa: E402
from origin_sciplot.xps_workflow import prepare_xps  # noqa: E402


def _write_trend_csv(path: Path, n_series: int = 8) -> Path:
    cols = ["Time_ps", *[f"S{i}" for i in range(1, n_series + 1)], "NELECT_sum", "Total_q"]
    rows = [",".join(cols)]
    for step in range(6):
        vals = [f"{0.1 * (i + 1) + 0.05 * step * ((-1) ** i):.3f}" for i in range(n_series)]
        rows.append(",".join([f"{step * 0.2:.1f}", *vals, "561.0", "-1.0"]))
    path.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    return path


def _write_dual_bar_csv(path: Path) -> Path:
    rows = [
        "Angle_bin,Count_A,Count_B,Pct_A,Pct_B",
        "120-130,12,8,15.0,10.0",
        "130-140,24,18,45.0,32.5",
        "140-150,30,26,82.5,65.0",
        "150-160,10,16,95.0,85.0",
        "160-170,3,8,98.8,95.0",
        "170-180,1,4,100.0,100.0",
    ]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    return path


class _FakeLayer:
    def __init__(self, op: _FakeOp, props: dict[str, float]) -> None:
        self.op, self.props = op, props
        self.int_props = {"color": 18}

    def set_int(self, key: str, value: int) -> None:
        self.int_props[key] = value

    def get_int(self, key: str) -> int:
        return self.int_props[key]

    def LT_execute(self, command: str) -> bool:
        m = re.search(r"get rr (-[a-z]+) ([A-Za-z0-9_]+);", command)
        if not m:
            return False
        self.op.vars[m.group(2)] = self.props[m.group(1)]
        return True


class _FakePlot:
    def __init__(self, op: _FakeOp, idx: int, props: dict[str, float]) -> None:
        self.layer = _FakeLayer(op, props)
        self._range = f"[Graph1]1!{idx}"
        self.transparency = 0.0

    def lt_range(self) -> str:
        return self._range


class _FakeOp:
    def __init__(self) -> None:
        self.vars: dict[str, float] = {}
        self.fonts = {"font(Arial)": 75.0, 'font("Times New Roman")': 340.0}
        self.exec_log: list[str] = []

    def lt_float(self, expr: str) -> float:
        return self.vars.get(expr, self.fonts.get(expr, 0.0))

    def ocolor(self, html: str) -> int:
        return int(html.lstrip("#"), 16)

    def lt_exec(self, command: str) -> bool:
        self.exec_log.append(command)
        return True


class _FakeGraph:
    def __init__(self) -> None:
        self.int_props = {"BaseColor": 18}

    def activate(self) -> None:
        return None

    def set_int(self, key: str, value: int) -> None:
        self.int_props[key] = value

    def get_int(self, key: str) -> int:
        return self.int_props[key]


def _trend_mapping(n_series: int, plot_mode: str = "default") -> ScientificColumnMapping:
    return ScientificColumnMapping(
        assignments={
            "Time_ps": "x",
            **{f"S{i}": "series" for i in range(1, n_series + 1)},
            "NELECT_sum": "ignored",
            "Total_q": "ignored",
        },
        plot_mode=plot_mode,
    )


def test_trend_line_symbol_styles_preview_and_origin_verify(tmp_path: Path) -> None:
    csv_path = _write_trend_csv(tmp_path / "t.csv", 3)
    base = prepare_scientific(csv_path, "trend", column_mapping=_trend_mapping(3, "line_symbol"))
    app = apply_scientific_visual_style(
        base,
        {
            "plot_mode": "line_symbol",
            "line_style": {"S1": "solid", "S2": "dash_dot", "S3": 5},
            "symbol_kind": {"S1": "circle", "S2": "diamond", "S3": "star"},
            "symbol_interior": {"S1": "solid", "S2": "open", "S3": "hollow"},
            "marker_size_pt": {"S1": 6.0, "S2": 7.5, "S3": 8.0},
        },
    )
    table = _prepare_origin_table(pd.read_csv(csv_path), app.preparation)
    by_col = {s.source_column: s for s in table.series}
    assert (by_col["S1"].plot_type, by_col["S1"].line_style, by_col["S1"].symbol_kind,
            by_col["S1"].symbol_interior, by_col["S1"].marker_size_pt) == ("y", 0, 2, 0, 6.0)
    assert (by_col["S2"].line_style, by_col["S2"].symbol_kind, by_col["S2"].symbol_interior) == (3, 5, 1)
    assert (by_col["S3"].line_style, by_col["S3"].symbol_kind, by_col["S3"].symbol_interior) == (5, 18, 3)
    assert render_scientific_preview_png(app.preparation).startswith(b"\x89PNG")

    op = _FakeOp()
    style = app.preparation.plot_spec.display_plan.figure_style
    assert style is not None
    main_plots = {
        s.source_column: _FakePlot(
            op,
            idx,
            {
                "-d": float(s.line_style), "-w": style.plot_line_width_pt * 500.0,
                "-z": float(s.marker_size_pt), "-kh": 50.0,
                "-k": float(s.symbol_kind or 0), "-kf": float(s.symbol_interior),
                "-c": float(op.ocolor(s.color)),
            },
        )
        for idx, s in enumerate(table.series, start=1)
    }
    verified = _verify_plots(op, table, main_plots, {}, {}, style)
    assert verified["line_styles"] == {"S1": 0.0, "S2": 3.0, "S3": 5.0}
    sym3 = verified["symbols"]["S3"]
    assert (sym3["symbol_kind"], sym3["symbol_interior"]) == (18.0, 3.0)


def test_trend_palette_unlock_redundant_cap_and_series_colors(tmp_path: Path) -> None:
    small_csv = _write_trend_csv(tmp_path / "s.csv", 3)
    prep_small = prepare_scientific(small_csv, "trend", column_mapping=_trend_mapping(3))
    for pid in ("navy_ember", "ocean_coral", "blue_coral", "navy_cyan_gold", "sky_terra"):
        st = apply_scientific_palette_override(prep_small, palette_id=pid).plot_spec.display_plan.figure_style
        assert st is not None and st.palette_name == pid

    plain_many = prepare_scientific(
        _write_trend_csv(tmp_path / "m.csv", 7), "trend", column_mapping=_trend_mapping(7)
    )
    with pytest.raises(ScientificWorkflowError):
        apply_scientific_palette_override(plain_many, palette_id="blue_coral")

    unlocked = apply_scientific_visual_style(
        plain_many, {"plot_mode": "line_symbol", "palette_id": "navy_ember"}
    )
    assert unlocked.preparation.plot_spec.display_plan.figure_style is not None
    assert unlocked.preparation.plot_spec.display_plan.figure_style.palette_name == "navy_ember"
    ember8 = series_palette_colors("navy_ember", 8)
    assert len(ember8) == 8 and "#DFE8F6" not in ember8 and ember8[-1] == "#F6D48A"

    colored = apply_scientific_visual_style(prep_small, {"series_colors": {"S1": "#112233", "S2": "#AABBCC"}})
    table = _prepare_origin_table(pd.read_csv(small_csv), colored.preparation)
    colors = {s.source_column: s.color for s in table.series}
    assert colors["S1"] == "#112233" and colors["S2"] == "#AABBCC"
    with pytest.raises(ScientificVisualStyleError):
        apply_scientific_visual_style(prep_small, {"series_colors": {"MissingCol": "#112233"}})


def test_font_helpers_times_new_roman_and_text_span(tmp_path: Path) -> None:
    assert labtalk_font_expr("Arial") == "font(Arial)"
    assert labtalk_font_expr("Times New Roman") == 'font("Times New Roman")'
    for bad in ("Arial); doc -e", "Times'Roman", "", "123Bad"):
        with pytest.raises(ValueError):
            labtalk_font_expr(bad)

    op = _FakeOp()
    assert origin_font_code(op, "Times New Roman") == 340
    with pytest.raises(RuntimeError):
        origin_font_code(op, "NonExistentFontXYZ")

    clean_span = text_span_cm("O\\-(2) cm\\+(-2)", 18.0, font_family="Times New Roman")
    raw_span = text_span_cm("O\\\\-(2) cm\\\\+(-2)", 18.0, font_family="Times New Roman")
    assert 0.5 < clean_span < raw_span

    prep = prepare_scientific(
        _write_trend_csv(tmp_path / "f.csv", 2), "trend", column_mapping=_trend_mapping(2)
    )
    styled = apply_scientific_visual_style(
        prep, {"font_family": "Times New Roman", "legend_labels": {"S1": "Cu@CIPS 界面 *O\\-(2)"}}
    ).preparation
    assert render_scientific_preview_png(styled).startswith(b"\x89PNG")


def test_generic_visual_style_transparent_svg_reference_and_xps(tmp_path: Path) -> None:
    base = prepare_scientific(
        _write_trend_csv(tmp_path / "v.csv", 6), "trend", column_mapping=_trend_mapping(6)
    )
    base_style = base.plot_spec.display_plan.figure_style
    assert base_style is not None

    styled = apply_scientific_visual_style(
        base,
        {
            "font_family": "Times New Roman", "box_aspect": 1.25, "font_scale": 0.9,
            "tick_direction": "out", "top_ticks": False, "right_ticks": False,
            "x_minor_ticks": 1, "y_minor_ticks": 2, "legend_visible": True,
            "legend_frame": True, "legend_position": "inside_top_left", "legend_columns": 2,
            "transparent_background": True, "export_svg": True,
        },
    )
    st = styled.preparation.plot_spec.display_plan.figure_style
    assert st is not None and not st.profile_name.endswith("-external-legend")
    assert st.page_width_cm < base_style.page_width_cm
    box_w = st.page_width_cm * st.layer_width_percent / 100.0
    box_h = st.page_height_cm * st.layer_height_percent / 100.0
    assert abs((box_w / box_h) - 1.25) < 0.06
    assert (
        _axis_ticks_code(show_ticks=True, minor_ticks=1, style=replace(st, tick_direction="out")),
        _axis_ticks_code(show_ticks=True, minor_ticks=0, style=replace(st, tick_direction="in")),
        _axis_ticks_code(show_ticks=True, minor_ticks=2, style=replace(st, tick_direction="both")),
        _axis_ticks_code(show_ticks=True, minor_ticks=1, style=replace(st, tick_direction="none")),
    ) == (10, 1, 15, 0)

    packed = _pack_legend_columns(["\\L(1) A", "\\L(2) LongLabel", "\\L(3) C", "\\L(4) D"], 2)
    assert "\t" not in packed and packed.count("\n") == 1

    with Image.open(io.BytesIO(render_scientific_preview_png(styled.preparation))) as img:
        assert img.mode == "RGBA"
        w, h = img.size
        assert all(img.getpixel(pt)[3] == 0 for pt in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)))

    sized = apply_scientific_visual_style(
        base, {"page_size_cm": [20.0, 14.0], "legend_visible": False}
    ).preparation.plot_spec.display_plan.figure_style
    assert sized is not None and (sized.page_width_cm, sized.page_height_cm) == (20.0, 14.0)
    assert sized.legend_visible is False

    op, graph = _FakeOp(), _FakeGraph()
    layer = _FakeLayer(op, {})
    with pytest.raises(RuntimeError):
        verify_background_state(graph, [layer], transparent=True)
    apply_transparent_background(graph, [layer])
    bg = verify_background_state(graph, [layer], transparent=True)
    assert bg["page_base_color"] == 0 and bg["layer_colors"] == [0]

    out_png, out_pdf = tmp_path / "fig.png", tmp_path / "fig.pdf"
    out_tif, out_svg = tmp_path / "fig.tif", tmp_path / "fig.svg"

    def _fake_exec(cmd: str) -> bool:
        op.exec_log.append(cmd)
        if "type:=png" in cmd:
            Image.new("RGBA", (8, 8), (0, 0, 0, 0)).save(out_png)
        elif "type:=tif" in cmd:
            Image.new("RGBA", (8, 8), (0, 0, 0, 0)).save(out_tif)
        elif "type:=pdf" in cmd:
            out_pdf.write_bytes(b"%PDF-1.4\n/FontFile2\n%%EOF")
        elif "type:=svg" in cmd:
            out_svg.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>')
        return True

    op.lt_exec = _fake_exec  # type: ignore[method-assign]
    assert export_graph(
        op, graph, out_png, out_pdf, out_tif, transparent_background=True, output_svg=out_svg
    ) == {"png": True, "pdf": True, "tif": True, "svg": True}
    assert any("tr2.PNG.tb:=1" in c for c in op.exec_log)
    assert any("expG2img type:=tif" in c and "tb:=1" in c for c in op.exec_log)
    assert any("expGraph type:=svg" in c for c in op.exec_log)

    ref_payload = {
        "schema_version": "1.0", "route": "template_adaptation", "template_id": "trend",
        "layout": {"archetype": "single_chart", "aspect_ratio_class": "wide", "panels": [{"id": "main"}]},
        "reference_image_sha256": "0" * 64, "rejected_from_reference": [],
        "style_tokens": {
            "palette_family": None, "palette_id": "ocean_coral", "line_weight": "heavy",
            "marker_density": "medium", "fill_transparency": "none", "legend_position": "outside_right",
            "legend_frame": False, "grid": "none", "background": "white",
            "typography_hierarchy": "publication_informed",
        },
    }
    ref_app = apply_reference_style(
        styled.preparation,
        {**ref_payload, "plan_hash": _payload_hash(ref_payload)},
        locked_style_tokens={"palette_id": "navy_ember", "line_width_pt": 2.4},
    )
    assert {"palette_id", "line_weight"} <= {item["token"] for item in ref_app.report["rejected"]}

    xps_base = prepare_xps(RUNTIME / "templates" / "xps_adaptive" / "example_standard.csv")
    xps_app = apply_xps_visual_style(
        xps_base,
        {"font_family": "Times New Roman", "transparent_background": True, "export_svg": True},
        source="explicit_user",
    )
    vc = xps_app.preparation.visual_contract
    assert (vc.font_family, vc.transparent_background, vc.export_svg) == ("Times New Roman", True, True)
    assert xps_app.preparation.plan_digest != xps_base.plan_digest


def test_dual_axis_bar_line_preview_origin_table_and_y_axis_verify(tmp_path: Path) -> None:
    csv_path = _write_dual_bar_csv(tmp_path / "dual.csv")
    mapping = {
        "assignments": {"Pct_A": "series_right", "Pct_B": "series_right"},
        "plot_mode": "dual_axis_bar_line",
    }
    understood = understand_data(csv_path, template_id="bar", mapping=mapping, engine_home=RUNTIME)
    gate = understood["confirmation_gate"]
    assert gate["can_confirm_now"] is True
    plan = build_plan(
        csv_path,
        template_id="bar",
        claim="Counts and cumulative share across proton-transfer angle bins.",
        evidence_role="comparison",
        mapping=mapping,
        y_title="Frames",
        y2_title="Cumulative (%)",
        visual_style={
            "font_family": "Times New Roman", "category_label_rotation_deg": 0,
            "box_aspect": 1.25, "legend_position": "inside_top_left",
        },
        semantic_confirmation=gate["confirmation_payload_template"],
        engine_home=RUNTIME,
    )
    validate_plan(plan)
    assert plan["figure_contract"]["axis_title_overrides"]["y2_title"] == "Cumulative (%)"

    prep = prepare_scientific(
        csv_path,
        "bar",
        column_mapping=ScientificColumnMapping(
            assignments={
                "Angle_bin": "category", "Count_A": "series", "Count_B": "series",
                "Pct_A": "series_right", "Pct_B": "series_right",
            },
            plot_mode="dual_axis_bar_line",
        ),
    )
    styled = apply_scientific_visual_style(prep, {"category_label_rotation_deg": 0}).preparation
    assert styled.plot_spec.plot_mode == "dual_axis_bar_line"
    assert styled.plot_spec.display_plan.category_label_rotation_deg == 0.0
    table = _prepare_origin_table(pd.read_csv(csv_path), styled)
    left_bars = [s for s in table.series if s.axis == "left"]
    right_lines = [s for s in table.series if s.axis == "right"]
    assert len(left_bars) == 2 and all(s.plot_type == "c" for s in left_bars)
    assert len(right_lines) == 2 and all(s.plot_type == "y" for s in right_lines)
    assert styled.plot_spec.display_plan.bar_group_span == pytest.approx(0.76, abs=0.05)
    assert render_scientific_preview_png(styled).startswith(b"\x89PNG")

    op = _FakeOp()
    p_left, p_right = _FakePlot(op, 1, {"-ay": 1.0}), _FakePlot(op, 3, {"-ay": 2.0})
    assert verify_plot_y_axis(op, p_left, "left", variable_name="__ay1") == 1
    assert verify_plot_y_axis(op, p_right, "right", variable_name="__ay2") == 2
    with pytest.raises(RuntimeError):
        verify_plot_y_axis(op, p_left, "right", variable_name="__ay_bad")


def test_legend_labels_and_exclude_columns_gate_and_dups(tmp_path: Path) -> None:
    assert validate_display_label("Cu@CIPS *O\\-(2) cm\\+(-2)") == "Cu@CIPS *O\\-(2) cm\\+(-2)"
    assert "$_{\\mathrm{2}}$" in origin_label_to_matplotlib("H\\-(2)O\\-(2)")
    for bad in ("bad\nline", "%(1, @W)", "\\l(1) injected", "O\\-(2"):
        with pytest.raises(ValueError):
            validate_display_label(bad)

    csv_path = _write_trend_csv(tmp_path / "bader.csv", 3)
    before_sha = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    understood = understand_data(
        csv_path, template_id="trend", exclude_columns=["NELECT_sum,Total_q"], engine_home=RUNTIME
    )
    by_col = {item["source_column"]: item for item in understood["understanding"]["column_decisions"]}
    assert by_col["NELECT_sum"]["semantic_role"] == "ignored"
    assert by_col["Total_q"]["disposition"] == "retain_not_render"
    gate = understood["confirmation_gate"]
    assert gate["can_confirm_now"] is True

    base_plan = build_plan(
        csv_path, template_id="trend", claim="Bader charge evolution along reaction coordinate.",
        evidence_role="comparison", exclude_columns=["NELECT_sum", "Total_q"],
        semantic_confirmation=gate["confirmation_payload_template"], engine_home=RUNTIME,
    )
    labeled_plan = build_plan(
        csv_path, template_id="trend", claim="Bader charge evolution along reaction coordinate.",
        evidence_role="comparison", exclude_columns=["NELECT_sum", "Total_q"],
        legend_labels={"S1": "*O\\-(2)", "S2": "*O\\-(2)", "S3": "H\\-(2)O\\-(2)"},
        semantic_confirmation=gate["confirmation_payload_template"], engine_home=RUNTIME,
    )
    assert labeled_plan["template"]["plan_digest"] != base_plan["template"]["plan_digest"]
    assert hashlib.sha256(csv_path.read_bytes()).hexdigest() == before_sha
    validate_plan(labeled_plan)
    worker_cmd, _env, _root = build_worker_command(labeled_plan, engine_home=RUNTIME)
    assert "--text-overrides-json" in worker_cmd

    prep_dup = prepare_scientific(csv_path, "trend", column_mapping=_trend_mapping(3))
    dup_styled = apply_scientific_visual_style(
        prep_dup, {"legend_labels": {"S1": "Same", "S2": "Same"}}
    ).preparation
    dup_table = _prepare_origin_table(pd.read_csv(csv_path), dup_styled)
    assert len(set(_series_report_keys(dup_table.series).values())) == 3

    partial_u = understand_data(
        csv_path, template_id="trend", mapping={"ignored_columns": ["NELECT_sum", "Total_q"]},
        engine_home=RUNTIME,
    )
    assert partial_u["confirmation_gate"]["can_confirm_now"] is True

    with pytest.raises(EditaPlotError) as bad_col:
        understand_data(csv_path, template_id="trend", exclude_columns=["DoesNotExist"], engine_home=RUNTIME)
    assert bad_col.value.code == "mapping_unknown_column"

    with pytest.raises(EditaPlotError) as bad_anchor:
        understand_data(csv_path, template_id="trend", exclude_columns=["Time_ps"], engine_home=RUNTIME)
    assert bad_anchor.value.code == "mapping_anchor_excluded"
