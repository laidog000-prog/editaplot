"""Origin graph export helpers."""

from __future__ import annotations

from pathlib import Path

from .safe_errors import OriginExportError
from .verify_utils import require_nonempty


def _verify_transparent_raster(path: Path) -> None:
    from PIL import Image

    with Image.open(path) as image:
        if image.mode != "RGBA":
            raise OriginExportError(
                f"Origin transparent export must be RGBA, got {image.mode}: {path.name}"
            )
        width, height = image.size
        corners = (
            image.getpixel((0, 0)),
            image.getpixel((width - 1, 0)),
            image.getpixel((0, height - 1)),
            image.getpixel((width - 1, height - 1)),
        )
        if any(int(pixel[3]) != 0 for pixel in corners):
            raise OriginExportError(
                f"Origin transparent export does not have transparent corners: {path.name}"
            )


def export_graph(
    origin,
    graph,
    output_png: Path,
    output_pdf: Path,
    output_tif: Path | None = None,
    *,
    raster_width: int = 2100,
    transparent_background: bool = False,
    output_svg: Path | None = None,
) -> dict[str, bool]:
    result: dict[str, bool] = {}
    if transparent_background:
        output_png.unlink(missing_ok=True)
        graph.activate()
        png_command = (
            f'expGraph -sw type:=png export:=page filename:="{output_png.stem}" '
            f'path:="{output_png.parent.as_posix()}" overwrite:=replace '
            f"tr1.Unit:=2 tr1.Width:={int(raster_width)} tr2.PNG.tb:=1;"
        )
        if not origin.lt_exec(png_command):
            raise OriginExportError(f"Origin did not export transparent {output_png.name}")
        try:
            require_nonempty(output_png)
        except RuntimeError as exc:
            raise OriginExportError(str(exc)) from exc
        _verify_transparent_raster(output_png)
        result["png"] = True
    else:
        ok = graph.save_fig(str(output_png), type=output_png.suffix[1:].lower(), width=raster_width)
        if not ok:
            raise OriginExportError(f"Origin did not export {output_png.name}")
        try:
            require_nonempty(output_png)
        except RuntimeError as exc:
            raise OriginExportError(str(exc)) from exc
        result["png"] = True

    output_pdf.unlink(missing_ok=True)
    graph.activate()
    pdf_command = (
        f'expGraph type:=pdf export:=page filename:="{output_pdf.stem}" '
        f'path:="{output_pdf.parent.as_posix()}" overwrite:=replace sysopts:=0 keepsize:=1 '
        "tr.Margin:=2 tr2.PDF.Fonts.Embed:=1 tr2.PDF.Fonts.TrueType:=1;"
    )
    if not origin.lt_exec(pdf_command):
        raise OriginExportError(f"Origin did not export {output_pdf.name} with embedded fonts")
    try:
        require_nonempty(output_pdf)
    except RuntimeError as exc:
        raise OriginExportError(str(exc)) from exc
    if b"/FontFile" not in output_pdf.read_bytes():
        raise OriginExportError(f"Origin PDF does not contain embedded fonts: {output_pdf.name}")
    result["pdf"] = True

    if output_tif is not None:
        if transparent_background:
            output_tif.unlink(missing_ok=True)
            graph.activate()
            tif_command = (
                f'expG2img type:=tif name:="{output_tif.stem}" '
                f'path:="{output_tif.parent.as_posix()}" tb:=1 width:={int(raster_width)};'
            )
            if not origin.lt_exec(tif_command):
                raise OriginExportError(f"Origin did not export transparent {output_tif.name}")
            try:
                require_nonempty(output_tif)
            except RuntimeError as exc:
                raise OriginExportError(str(exc)) from exc
            _verify_transparent_raster(output_tif)
            result["tif"] = True
        else:
            ok = graph.save_fig(str(output_tif), type="tif", width=raster_width)
            if not ok:
                raise OriginExportError(f"Origin did not export {output_tif.name}")
            try:
                require_nonempty(output_tif)
            except RuntimeError as exc:
                raise OriginExportError(str(exc)) from exc
            result["tif"] = True

    if output_svg is not None:
        output_svg.unlink(missing_ok=True)
        graph.activate()
        svg_command = (
            f'expGraph type:=svg export:=page filename:="{output_svg.stem}" '
            f'path:="{output_svg.parent.as_posix()}" overwrite:=replace sysopts:=0 keepsize:=1 '
            "tr.Margin:=2;"
        )
        if not origin.lt_exec(svg_command):
            raise OriginExportError(f"Origin did not export {output_svg.name}")
        try:
            require_nonempty(output_svg)
        except RuntimeError as exc:
            raise OriginExportError(str(exc)) from exc
        if b"<svg" not in output_svg.read_bytes():
            raise OriginExportError(f"Origin SVG output is invalid: {output_svg.name}")
        result["svg"] = True
    return result
