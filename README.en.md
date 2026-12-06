<div align="center">
  <img src="runtime/src/origin_sciplot/resources/app_icon.png" width="64" alt="EditaPlot icon">
  <h1>EditaPlot Flex</h1>
  <p><strong>Give Codex the table. Get an editable scientific figure back in Origin.</strong></p>
  <p>Flexible fork of <a href="https://github.com/hang-jin/editaplot">hang-jin/editaplot</a> (<code>editaplot-flex</code>) · Preserves all 45 verified routes while lifting style, palette, font, export, and dual-axis limits</p>
  <p>
    <img alt="Apache-2.0 open source" src="https://img.shields.io/badge/license-Apache--2.0-0f766e?style=flat-square">
    <img alt="Windows 10/11 x64" src="https://img.shields.io/badge/Windows-10%2F11%20x64-315b7d?style=flat-square">
    <img alt="Python 3.11–3.12" src="https://img.shields.io/badge/Python-3.11%E2%80%933.12-315b7d?style=flat-square">
    <a href="https://github.com/hang-jin/editaplot"><img alt="GitHub Stars" src="https://img.shields.io/github/stars/hang-jin/editaplot?style=social"></a>
  </p>
  <p><a href="#what-changed-from-upstream">What Changed</a> · <a href="#get-started">Start</a> · <a href="docs/gallery.en.md">Gallery</a> · <a href="#three-common-requests-to-copy">Prompts</a> · <a href="docs/quickstart.en.md">Guide</a> · <a href="README.md">中文</a></p>
</div>

This repository (**`laidog000-prog/editaplot-flex`**) is a flexible fork of **[`hang-jin/editaplot`](https://github.com/hang-jin/editaplot)** (preserving the Apache-2.0 license, upstream attribution, and all 45 verified plotting routes). It remains a **Codex Skill, not a standalone plotting application**—you still get editable Origin files back, now with far fewer styling and layout restrictions.

**Requirements: a physical Windows 10/11 x64 computer, Codex, and local Origin/OriginPro.** You do not need to open Origin first. macOS, Linux, WSL, and virtual machines are currently unsupported.

### What changed from upstream

While keeping source-data immutability and strict Origin object readback intact, **`editaplot-flex`** adds six verified upgrades (see [CHANGELOG.md](CHANGELOG.md) for details):

1. **`trend` line+symbol & per-series styling**: Adds `plot_mode="line_symbol"`, explicit LabTalk line styles (`solid`/`dash`/`dot`/`dash_dot`, etc.), symbol kinds (`square`, `circle`, `triangle_*`, `diamond`, `hexagon`, `star`, `pentagon`), and symbol interior fill modes.
2. **Unlocked `trend` palettes & `series_colors`**: Enables all 10 registered scientific palettes on `trend`, interpolates multi-stop foreground colors without diluting into background tones, and supports explicit `#RRGGBB` `series_colors` overrides.
3. **Spaced font names (`Times New Roman`)**: Full LabTalk quoting, Origin font-code readback, and embedded TrueType PDF verification across renderers and XPS runners.
4. **Unified `--visual-style-json`, transparent exports & SVG**: Extends visual overrides to all scientific templates and XPS, adding `box_aspect`, font sizing, 4-bit tick direction (`in`/`out`/`both`/`none`), top/right ticks, multi-column/inside legends, RGBA transparent PNG/TIF (`transparent_background`), and optional `result.svg` (`export_svg`).
5. **Dual-axis grouped bar + line (`bar` `dual_axis_bar_line`)**: Adds `series_right` and `--y2-title` with independent left/right Y-axis readback verification.
6. **Display labels & column exclusions**: Adds `--legend-labels-json` (display-only, whitelisted Origin sub/superscripts, immutable CSVs) and `--exclude-columns` / partial `--mapping-json`.

> Upstream context: Originally created by [`hang-jin`](https://github.com/hang-jin) to spend less time repeatedly tuning figures and more time discussing the data itself. Tell Codex what the table contains and what you want to show; it explains each column first, waits for confirmation, then uses local Origin and checks the result.

## See the results

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="assets/gallery/xps-fit.png"><img src="assets/gallery/xps-fit.png" width="420" alt="Native Origin XPS observations and supplied fitted components, synthetic teaching data"></a><br>
      <strong>XPS observations and supplied components</strong><br>
      <sub>Display available backgrounds, envelopes and components without inventing missing peaks.</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="assets/gallery/medical-grouped-box.png"><img src="assets/gallery/medical-grouped-box.png" width="420" alt="Native Origin grouped boxes and raw observations, synthetic teaching data"></a><br>
      <strong>Grouped boxes and raw observations</strong><br>
      <sub>Show each observation alongside the group distribution.</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="assets/gallery/shap-dashboard-blue-red.png"><img src="assets/gallery/shap-dashboard-blue-red.png" width="420" alt="Native Origin SHAP dashboard using synthetic teaching data"></a><br>
      <strong>SHAP importance, contribution, and beeswarm</strong><br>
      <sub>Use upstream per-sample SHAP values; the plotting layer does not train a model.</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="assets/gallery/heatmap-dense-30x30.png"><img src="assets/gallery/heatmap-dense-30x30.png" width="420" alt="Native Origin 30 by 30 dense heatmap with a detached scale and 900 synthetic source values"></a><br>
      <strong>30 × 30 dense heatmap</strong><br>
      <sub>Keep all 900 source values and row/column order, without interpolation or automatic clustering.</sub>
    </td>
  </tr>
</table>

All examples use **synthetic teaching data and real Origin output**. They are not experimental or clinical findings. Click an image for the full-resolution file.

**[Explore all 45 plotting routes →](docs/gallery.en.md)**　[Fluorescence and EEG signals](docs/research_signals.md)　[中文图库](docs/gallery.md)

## Get started

### 1 / Install: give this request to Codex

You do not need to learn Git first. Copy this into Codex:

~~~text
Please install EditaPlot Flex from the latest main branch:
Repository: https://github.com/laidog000-prog/editaplot-flex
Keep the complete repository, including runtime, and run its root editaplot.cmd setup and doctor.
Reuse a compatible 64-bit Python 3.11/3.12 when available; ask before installing Python.
Do not install or modify Origin, change the registry/DCOM, request administrator rights, or use mouse control.
Report whether the environment is ready, then ask me for the dataset.
~~~

Alternatively, [download the complete ZIP](https://github.com/laidog000-prog/editaplot-flex/archive/refs/heads/main.zip), extract it, and let Codex install from that folder.

**Do not copy only <code>skill/editaplot</code>**. It needs the bundled drawing engine.

<details>
<summary>I use Git; show me the installation commands</summary>

~~~powershell
git clone https://github.com/laidog000-prog/editaplot-flex.git
Set-Location editaplot-flex
.\editaplot.cmd setup
.\editaplot.cmd doctor
~~~

If no compatible Python is available, follow the consent and setup steps in the [installation guide](docs/installation.md). Dependencies stay in the project environment, not global Python.

</details>

### 2 / Provide the data: say what you want to compare

Start a new Codex conversation, invoke <code>$editaplot</code>, and attach CSV, TXT, XLS, or XLSX data. For example:

~~~text
Use $editaplot to inspect this dataset. Do not draw yet and do not modify the source file.
Explain each column in plain language, recommend no more than three suitable charts, and tell me what still needs confirmation.
~~~

Chinese headers and file paths are supported. Ask for suggestions if you are unsure, or name a chart such as grouped boxes, XPS comparison, or precomputed SHAP.

If the headers need reorganizing, open the [matching template example](docs/gallery.en.md) or ask Codex to compare your table with it.

Helper columns are created only in memory or the editable Origin workbook. The source file remains unchanged.

### 3 / Confirm and draw: receive files you can keep editing

After confirming groups, units, uncertainty meaning, and visible figure elements, continue with:

~~~text
Use the plan we just confirmed and draw it through Origin. Export an editable OPJU plus PNG, PDF, and TIF.
Check the data mapping, axes, fonts, and exported appearance, then briefly report the output location and verification result.
~~~

EditaPlot has the Skill verify the local drawing path before rendering the formal dataset. It does not invent measurements, fitted components, or uncertainty values missing from the source.

By default, results stay together in a new folder beside the original dataset:

~~~text
my-data.csv
my-data_EditaPlot_<time>/
  render-plan.json
  result.opju
  result.png
  result.pdf
  result.tif
  result.svg   # optional: emitted when export_svg is enabled
  …readback and verification reports
~~~

Add “keep the editable Origin window open” if you want to continue adjusting it.

**A picture alone is not completion.** A formal delivery also needs the real OPJU, other exports, and data and figure checks. See the [full guide](docs/quickstart.en.md).

<details>
<summary>How do I update an existing installation?</summary>

Ask Codex to inspect local changes, preserve your files, safely update the complete repository, and rerun <code>editaplot.cmd setup</code> and <code>doctor</code>.

The secure runtime uses Python 3.11/3.12 and Pillow 13, with 3.12 preferred for new environments. Python 3.10 no longer carries this dependency lock.

Replaced environments and Skills remain as backups. Failed preparation never silently falls back to old dependencies.

If an old plan reports <code>analysis_changed</code>, repeat the understanding and confirmation steps. Generate a new plan instead of editing its JSON.

</details>

## Four common requests to copy

### I am not sure what to plot

~~~text
Use $editaplot to inspect this table read-only. I want to compare differences among groups, but I have not chosen a chart.
Recommend no more than three options, explain the required columns, and wait for my confirmation before drawing.
~~~

### I already know the chart I want

~~~text
Use $editaplot to draw grouped boxplots with the raw observations overlaid.
First confirm the groups, Y-axis unit, meaning of each observation, and sample sizes. Do not add significance marks automatically.
~~~

### I want to follow a reference figure's style

~~~text
Use $editaplot to take color, line-width, and layout cues from this reference. Use only my table for data.
First list what the current template can adopt, what must keep its default, and what cannot be implemented. Wait for my confirmation before drawing.
Do not copy the reference's data, conclusions, sample names, or watermark.
~~~

### Use `editaplot-flex` for line+symbol trends, custom fonts, transparent exports, or dual axes

~~~text
Use $editaplot to plot a line_symbol trend chart with the navy_ember palette, Times New Roman font,
box_aspect 1.242, an inside 2-column borderless legend, transparent_background, and export_svg; exclude helper checksum columns.
Explain the column mapping and visual style plan first, and wait for my confirmation before calling Origin.
~~~

## Choose by your data

This fork retains all **45 public plotting routes** from upstream while unlocking unified styling, dual-axis bar+line, and transparent/SVG exports. One route can accommodate different series counts, headers, and supported display modes.

You do not need a separate template for every material. Inspect the input example before using your own data.

| Your data | Typical views | Input and examples |
|---|---|---|
| Materials, spectra and electrochemistry | XPS, XRD/GSAS, PL/TRPL, UV–Vis/Tauc, FTIR, NMR, DSC, XAS, EIS, CV, LSV | [XPS table](runtime/templates/xps/data_template.csv) · [XRD refinement](runtime/templates/xrd/example_gsas_publication.csv) |
| Grouped observations, uncertainty and composition | Bars, dual-axis grouped bars + line (`dual_axis_bar_line`), raw points, boxes, violins, rainclouds, stacked/percentage composition and forests | [Grouped boxes](runtime/templates/grouped_box/data_template.csv) · [Bars with uncertainty](runtime/templates/bar/data_template.csv) |
| Medical and model evaluation | ROC, PR, calibration, DCA, confusion matrices, Bland–Altman, paired trajectories and precomputed SHAP | [SHAP dashboard table](runtime/templates/shap_dashboard/data_template.csv) · [Gallery](docs/gallery.en.md) |
| Fluorescence, EEG and research signals | G–S phasors, common-amplitude traces, time–frequency matrices and event raster | [Data contracts and usage](docs/research_signals.md) |
| Relationships, flows and 3D | Scatter, bubbles, trends (line or `line_symbol`), radar, Sankey, directed networks and meaningful 3D curves | [Native examples and data](docs/gallery.en.md) |
| Categorical matrices | Heatmaps and density-adaptive matrices, retaining values and order | [Input format](runtime/templates/heatmap/data_template.csv) |

XPS, GSAS, SHAP, lifetime, and bandgap workflows have specific scientific boundaries.

The drawing layer does not silently fit, identify peaks, train models, reconstruct images, or calculate spectra from raw EEG. Required upstream results and unresolved choices are stated first.

Capabilities depend on the route and local checks.

## Choose your reference style and colors

Choose among **template defaults, reference-guided suggestions, and exact custom values**. Your explicit choices take precedence.

A reference provides compatible grammar and style, not borrowed values, conclusions, sample names, or watermarks.

In `editaplot-flex`, verified `--visual-style-json` overrides work across both XPS and general scientific templates—supporting exact series colors, line widths, fill transparency, `box_aspect`, `Times New Roman` and other spaced font names, tick directions, top/right ticks, multi-column/inside legends, RGBA `transparent_background`, and `export_svg`. For XPS, for example: “Raw <code>#173F5F</code>, <code>2.4 pt</code> lines, <code>38%</code> fill transparency, an <code>18 × 18 cm</code> page, and no legend.”

Codex reports each request as applied, default retained, or rejected. It does not present an unsupported parameter as if it worked.

[Chinese palette selector](docs/palette-guide.md) · [Reference and exact-style policy](skill/editaplot/references/reference-figures.md)

## What you need to know before using it

| Item | Current scope |
|---|---|
| OS | Physical Windows 10/11 x64; macOS, Linux, WSL, Wine/CrossOver, Parallels and other VMs are unsupported |
| Python | 64-bit CPython 3.11 / 3.12; 3.12 preferred, with automatic compatible-interpreter discovery |
| Origin | 2021–2026b is the compatibility target, not an assurance for every version/template combination |
| Live baseline | Upstream: Python 3.12.14 + Pillow 13.0.0 + Origin 2024b (10.15.132), six regressions. Fork upgrades: verified end-to-end on Python 3.12 + Origin 2026b SR2 (10.35.0243) plus 2,044 unit tests; other environments still need smoke and template checks |
| Installation | Complete repository and project-local dependencies; Origin is not bundled, installed or modified |

**Grant only task-scoped access.** Read the repository and selected data. Write only to the project, the current user's <code>$HOME\.codex\skills\editaplot</code>, and the data folder.

Allow local commands and a dedicated Origin instance. Network access is needed for downloads and dependency updates.

Normal use needs no administrator rights, mouse control, whole-drive write access, or DCOM, registry, firewall, or Origin-installation changes.

For a protected output directory, permit only the current folder or explicitly choose another writable destination.

<details>
<summary>What if Codex reports an isolated execution context or denied access?</summary>

Have Codex request formal, narrowly scoped local execution for **the original exact Origin command**. Rerun only after approval.

Auto-review neither guarantees approval nor grants all later commands. Do not use administrator PowerShell, change DCOM or registry settings, or loop retries.

See [installation and troubleshooting](docs/installation.md) for the full procedure, queue behavior and timing diagnostics.

</details>

**Deidentify sensitive data first**, including names or IDs left in reference images. EditaPlot does not claim that the Skill finds every sensitive detail.

The local plotting runtime does not initiate a network upload. Files given to Codex remain governed by your account, organization, and retention policies. See [Privacy](PRIVACY.md).

<details>
<summary>Common questions: stalled runs, queues, and reference figures</summary>

- **Installation or drawing appears stuck:** check the last stage instead of submitting repeatedly.
- **How long should it take?** Once setup and confirmation are complete, 4–5 minutes is a reasonable local reference, not a deadline. If progress stops, use the [stage guide](docs/installation.md#runtime-duration).
- **Several tasks are open:** data analysis may run concurrently. Current EditaPlot releases queue the steps that actually call Origin within one Windows session. Do not treat a queue message as failure.
- **The result does not exactly copy a reference:** a reference is a visual brief, not a one-click cloning source. Supported styling can be adapted, while data meaning and verified rendering capabilities remain boundaries.
- **Reporting a problem:** share the Windows and Origin versions, the last short error, and a publishable minimal example. Do not publish full experiments, medical records, credentials, or private paths.

</details>

## Go deeper

| What you want to do | Start here |
|---|---|
| Explore every chart and its input | [English gallery](docs/gallery.en.md) · [中文图库](docs/gallery.md) |
| Complete your first figure | [English quick start](docs/quickstart.en.md) · [中文教程](docs/quickstart.zh-CN.md) |
| Install, update or troubleshoot permissions and slow runs | [Installation guide](docs/installation.md) |
| Plot fluorescence and research signals | [Data and usage guide](docs/research_signals.md) |
| Check Origin-version boundaries | [2021–2026b compatibility](docs/origin-2021-2026-compatibility.md) |
| Understand source, dependencies and release scope | [Release boundaries](docs/release-boundaries.md) · [Dependency inventory](docs/dependency-inventory.md) |

## Upstream Star trend

If EditaPlot saved you time, a Star on the upstream repository [`hang-jin/editaplot`](https://github.com/hang-jin/editaplot) helps other researchers find it. Upstream records only daily repository totals—**not account lists, IDs or personal star timestamps**.

<div align="center">
  <a href="https://github.com/hang-jin/editaplot"><img src="https://raw.githubusercontent.com/hang-jin/editaplot/metrics/assets/star-trend/stars.svg" width="760" alt="EditaPlot aggregate GitHub Star trend"></a>
</div>

## Open source, contributing, and support

Upstream EditaPlot is independently maintained by [`hang-jin`](https://github.com/hang-jin) under [Apache License 2.0](LICENSE); this fork ([`laidog000-prog/editaplot-flex`](https://github.com/laidog000-prog/editaplot-flex)) is distributed under the same Apache License 2.0 while preserving all upstream notices and attribution. It is not affiliated with, sponsored by or endorsed by OriginLab Corporation; product names describe compatibility only.

Useful feedback includes a shareable minimal example and clear reproduction steps. Do not put medical records, private data, credentials or full private paths in Issues.

[Contributing](CONTRIBUTING.md) · [Support scope](SUPPORT.md) · [Security reports](SECURITY.md) · [Privacy](PRIVACY.md)

## Buy me a coffee ☕

> **Attribution note**: This section and the WeChat QR code below are preserved from upstream and belong to the original author [`hang-jin`](https://github.com/hang-jin) (not the fork maintainer).

If EditaPlot helped, you are welcome to buy the upstream author a coffee. Even a small tip encourages continued work on templates and tutorials.

Tips are entirely optional. They do not unlock features, change support priority or affect Apache-2.0 rights. Sharing the project or reporting a useful issue is just as welcome.

<details>
<summary>WeChat support QR (upstream author)</summary>

<p align="center"><a href="assets/support/wechat-tip.png"><img src="assets/support/wechat-tip.png" width="280" alt="Author-provided WeChat support QR code"></a></p>

Please do not include experimental data, medical records or account details in a payment note.

</details>
