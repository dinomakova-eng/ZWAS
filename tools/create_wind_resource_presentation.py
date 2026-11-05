#!/usr/bin/env python3
"""Create the 10-slide Wind Resource Monitoring System presentation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

DEPS = Path("/private/tmp/wrms-pptx-deps")
if DEPS.exists():
    sys.path.insert(0, str(DEPS))

from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt


ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "presentations"
ASSET_DIR = OUT_DIR / "wind_resource_assets"
OUTPUT = OUT_DIR / "Wind_Resource_Monitoring_System_Presentation.pptx"

SLIDE_W = 13.333
SLIDE_H = 7.5

NAVY = "06182F"
NAVY_2 = "09213E"
CARD = "0D2B4D"
CARD_2 = "11375E"
CYAN = "2EC5FF"
CYAN_2 = "68DDFE"
TEAL = "31D0AA"
AMBER = "FFC857"
RED = "FF6B78"
WHITE = "F4F9FF"
PALE = "C7D8E8"
MUTED = "89A5BF"
LINE = "24547B"
INK = "08203D"


def rgb(value: str) -> RGBColor:
    return RGBColor.from_string(value)


def crop_for_ratio(image: Image.Image, target_ratio: float, focus=(0.5, 0.5)) -> Image.Image:
    width, height = image.size
    current = width / height
    fx, fy = focus
    if current > target_ratio:
        new_width = max(1, round(height * target_ratio))
        left = round((width - new_width) * fx)
        left = min(max(0, left), width - new_width)
        return image.crop((left, 0, left + new_width, height))
    new_height = max(1, round(width / target_ratio))
    top = round((height - new_height) * fy)
    top = min(max(0, top), height - new_height)
    return image.crop((0, top, width, top + new_height))


def prepare_image(
    source: Path,
    output_name: str,
    target_ratio: float,
    *,
    box: tuple[int, int, int, int] | None = None,
    focus=(0.5, 0.5),
    darken: float = 1.0,
    rounded: int = 30,
    size=(1800, 1100),
) -> Path:
    image = Image.open(source).convert("RGB")
    if box is not None:
        image = image.crop(box)
    image = crop_for_ratio(image, target_ratio, focus)
    if darken != 1.0:
        image = ImageEnhance.Brightness(image).enhance(darken)
        image = ImageEnhance.Contrast(image).enhance(1.05)
    image.thumbnail(size, Image.Resampling.LANCZOS)
    rgba = image.convert("RGBA")
    if rounded:
        mask = Image.new("L", rgba.size, 0)
        from PIL import ImageDraw

        ImageDraw.Draw(mask).rounded_rectangle((0, 0, rgba.width - 1, rgba.height - 1), radius=rounded, fill=255)
        rgba.putalpha(mask)
    destination = ASSET_DIR / output_name
    rgba.save(destination, optimize=True)
    return destination


def add_text(
    slide,
    text: str,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    size: float = 18,
    color: str = WHITE,
    bold: bool = False,
    font: str = "Arial",
    align=PP_ALIGN.LEFT,
    valign=MSO_ANCHOR.TOP,
    margin: float = 0,
    line_spacing: float | None = None,
    fit: bool = False,
):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = box.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = Inches(margin)
    frame.margin_top = frame.margin_bottom = Inches(margin)
    frame.vertical_anchor = valign
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    if line_spacing is not None:
        paragraph.line_spacing = line_spacing
    run = paragraph.add_run()
    run.text = text
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = rgb(color)
    if fit:
        frame.fit_text(font_family=font, max_size=Pt(size))
    return box


def add_rect(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill: str = CARD,
    line: str | None = None,
    radius: bool = True,
    transparency: int = 0,
):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill)
    shape.fill.transparency = transparency
    if line:
        shape.line.color.rgb = rgb(line)
        shape.line.width = Pt(1)
    else:
        shape.line.fill.background()
    return shape


def add_circle(slide, x, y, d, fill=CYAN, line=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(fill)
    if line:
        shape.line.color.rgb = rgb(line)
    else:
        shape.line.fill.background()
    return shape


def add_line(slide, x1, y1, x2, y2, color=LINE, width=1.4, dash=None):
    line = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)
    )
    line.line.color.rgb = rgb(color)
    line.line.width = Pt(width)
    if dash is not None:
        line.line.dash_style = dash
    return line


def add_picture(slide, path: Path, x, y, w, h, border=True):
    if border:
        add_rect(slide, x - 0.03, y - 0.03, w + 0.06, h + 0.06, fill=CARD_2, line=LINE)
    slide.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w), Inches(h))


def add_footer(slide, page: int):
    add_line(slide, 0.65, 7.12, 12.68, 7.12, LINE, 0.8)
    add_text(slide, "WIND RESOURCE MONITORING SYSTEM", 0.7, 7.18, 4.2, 0.16, size=7.5, color=MUTED, bold=True)
    add_text(slide, f"{page:02d}", 12.15, 7.16, 0.45, 0.18, size=8, color=MUTED, bold=True, align=PP_ALIGN.RIGHT)


def add_header(slide, eyebrow: str, title: str, subtitle: str | None = None):
    add_text(slide, eyebrow.upper(), 0.7, 0.42, 4.8, 0.22, size=9, color=CYAN, bold=True)
    add_text(slide, title, 0.7, 0.68, 11.8, 0.52, size=27, color=WHITE, bold=True)
    if subtitle:
        add_text(slide, subtitle, 0.7, 1.20, 11.7, 0.35, size=11, color=PALE)


def add_bullet(slide, text, x, y, w, accent=CYAN, size=13):
    add_circle(slide, x, y + 0.12, 0.09, accent)
    add_text(slide, text, x + 0.22, y, w - 0.22, 0.52, size=size, color=PALE)


def add_kpi(slide, x, y, w, label, value, accent=CYAN):
    add_rect(slide, x, y, w, 0.88, fill=CARD, line=LINE)
    add_text(slide, label.upper(), x + 0.18, y + 0.13, w - 0.36, 0.18, size=7.5, color=MUTED, bold=True)
    add_text(slide, value, x + 0.18, y + 0.35, w - 0.36, 0.34, size=18, color=accent, bold=True)


def build_assets() -> dict[str, Path]:
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    screenshots = ROOT / "system-screenshots"
    points = ROOT / "frontend" / "public" / "wind-points"

    assets = {
        "hero": prepare_image(
            points / "guruve-2.jpeg", "hero_mast.png", 5.35 / 7.5,
            focus=(0.55, 0.34), darken=0.84, rounded=0, size=(1600, 2100)
        ),
        "map": prepare_image(
            screenshots / "02-overview-page.png", "network_map.png", 2.50,
            box=(270, 270, 1410, 670), focus=(0.54, 0.48), rounded=34, size=(2000, 1300)
        ),
        "dashboard": prepare_image(
            screenshots / "02-overview-page.png", "operations_dashboard.png", 8.1 / 4.75,
            box=(248, 82, 1420, 1028), focus=(0.50, 0.44), rounded=34, size=(2000, 1300)
        ),
        "reports": prepare_image(
            screenshots / "03-reports-page.png", "reports_snapshot.png", 8.05 / 4.85,
            box=(270, 292, 1405, 1070), focus=(0.50, 0.42), rounded=34, size=(2000, 1300)
        ),
        "predictions": prepare_image(
            screenshots / "04-predictions-page.png", "predictions_snapshot.png", 8.1 / 4.78,
            box=(250, 66, 1420, 805), focus=(0.52, 0.48), rounded=34, size=(2000, 1300)
        ),
        "history": prepare_image(
            screenshots / "05-history-page.png", "history_snapshot.png", 8.0 / 4.75,
            box=(250, 78, 1420, 790), focus=(0.52, 0.45), rounded=34, size=(2000, 1300)
        ),
        "site_1": prepare_image(
            points / "mt-darwin-dotito-2.jpeg", "site_mast_one.png", 2.48 / 3.65,
            focus=(0.50, 0.37), darken=0.82, rounded=38, size=(1000, 1500)
        ),
        "site_2": prepare_image(
            points / "mangwe.jpeg", "site_mast_two.png", 2.48 / 3.65,
            focus=(0.50, 0.35), darken=0.82, rounded=38, size=(1000, 1500)
        ),
    }
    solar_source = ROOT / "frontend" / "public" / "gis" / "zimbabwe-solar-ghi.png"
    solar_image = Image.open(solar_source).convert("RGBA")
    solar_image.thumbnail((1150, 850), Image.Resampling.LANCZOS)
    solar_path = ASSET_DIR / "solar_irradiance_map.png"
    solar_image.save(solar_path, optimize=True)
    assets["solar"] = solar_path
    actual_wind_path = ASSET_DIR / "irena_vortex_wind_resource_100m.png"
    if not actual_wind_path.exists():
        raise FileNotFoundError(f"Missing actual wind-resource map: {actual_wind_path}")
    assets["actual_wind"] = actual_wind_path
    daily_predictions_path = ASSET_DIR / "daily_predictions_popup.png"
    if not daily_predictions_path.exists():
        raise FileNotFoundError(f"Missing daily-predictions snapshot: {daily_predictions_path}")
    assets["daily_predictions"] = daily_predictions_path
    return assets


def new_slide(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    background = slide.background.fill
    background.solid()
    background.fore_color.rgb = rgb(NAVY)
    return slide


def slide_cover(prs, assets):
    slide = new_slide(prs)
    slide.shapes.add_picture(str(assets["hero"]), Inches(8.0), 0, Inches(5.333), Inches(7.5))
    add_rect(slide, 7.93, 0, 0.07, 7.5, fill=CYAN, radius=False)
    add_text(slide, "SYSTEM CAPABILITY PRESENTATION", 0.75, 0.72, 4.7, 0.24, size=9, color=CYAN, bold=True)
    add_text(slide, "Wind Resource\nMonitoring System", 0.75, 1.25, 6.6, 1.55, size=38, color=WHITE, bold=True)
    add_text(
        slide,
        "A unified view of field measurements, geographic intelligence, analytics, forecasts and operational alerts.",
        0.77, 3.08, 6.35, 0.92, size=17, color=PALE
    )
    labels = [("MONITOR", CYAN), ("FORECAST", TEAL), ("ALERT", AMBER)]
    for index, (label, accent) in enumerate(labels):
        x = 0.77 + index * 1.75
        add_rect(slide, x, 4.48, 1.48, 0.42, fill=CARD, line=accent)
        add_circle(slide, x + 0.15, 4.64, 0.08, accent)
        add_text(slide, label, x + 0.34, 4.59, 0.92, 0.15, size=8.5, color=WHITE, bold=True)
    add_text(slide, "From mast to decision", 0.77, 6.36, 4.4, 0.28, size=13, color=CYAN_2, bold=True)
    add_text(slide, "Operational visibility for every monitored wind point.", 0.77, 6.72, 5.5, 0.3, size=10.5, color=MUTED)
    add_text(slide, "01", 12.1, 7.12, 0.5, 0.2, size=8, color=PALE, bold=True, align=PP_ALIGN.RIGHT)


def slide_at_glance(prs):
    slide = new_slide(prs)
    add_header(slide, "Platform overview", "One operational chain — from field data to action", "Six core capabilities work together without fragmenting the user journey.")
    labels = [
        ("01", "Measure", "Mast sensors", CYAN),
        ("02", "Ingest", "Validated telemetry", CYAN_2),
        ("03", "Monitor", "Maps & dashboards", TEAL),
        ("04", "Analyse", "Reports & history", AMBER),
        ("05", "Predict", "Site forecasts", CYAN),
        ("06", "Act", "Alerts & audit", RED),
    ]
    start_x = 0.82
    gap = 0.18
    card_w = 1.82
    for i, (number, name, detail, accent) in enumerate(labels):
        x = start_x + i * (card_w + gap)
        if i < len(labels) - 1:
            add_line(slide, x + card_w, 2.75, x + card_w + gap, 2.75, color=LINE, width=1.4)
        add_rect(slide, x, 1.92, card_w, 1.75, fill=CARD, line=LINE)
        add_circle(slide, x + 0.18, 2.13, 0.36, accent)
        add_text(slide, number, x + 0.18, 2.205, 0.36, 0.12, size=7.5, color=NAVY, bold=True, align=PP_ALIGN.CENTER)
        add_text(slide, name, x + 0.18, 2.69, card_w - 0.36, 0.25, size=14, color=WHITE, bold=True)
        add_text(slide, detail, x + 0.18, 3.10, card_w - 0.36, 0.28, size=9.5, color=MUTED)

    summaries = [
        ("Live visibility", "A single operational picture across every wind point.", CYAN),
        ("Decision support", "Measured evidence, comparisons and forward outlooks.", TEAL),
        ("Controlled response", "Targeted multi-channel alerts with delivery history.", AMBER),
    ]
    for i, (title, body, accent) in enumerate(summaries):
        x = 0.82 + i * 4.06
        add_rect(slide, x, 4.35, 3.72, 1.5, fill=NAVY_2, line=LINE)
        add_rect(slide, x, 4.35, 0.07, 1.5, fill=accent, radius=False)
        add_text(slide, title, x + 0.28, 4.65, 3.15, 0.26, size=14, color=WHITE, bold=True)
        add_text(slide, body, x + 0.28, 5.08, 3.05, 0.5, size=10.5, color=PALE)
    add_footer(slide, 2)


def slide_map(prs, assets):
    slide = new_slide(prs)
    add_header(slide, "Geographic intelligence", "Actual wind and solar resource maps", "Select locations for resource screening, predictive analysis and site-level investigation.")

    # Wind map card
    add_rect(slide, 0.72, 1.65, 6.02, 4.58, fill=CARD, line=LINE)
    add_circle(slide, 0.98, 1.93, 0.22, CYAN)
    add_text(slide, "ACTUAL WIND RESOURCE MAP", 1.32, 1.90, 2.55, 0.18, size=8.5, color=CYAN, bold=True)
    add_text(slide, "Annual mean wind speed · 100 m", 0.98, 2.21, 4.90, 0.26, size=14, color=WHITE, bold=True)
    add_rect(slide, 0.98, 2.57, 5.50, 2.53, fill=NAVY_2, line=LINE)
    slide.shapes.add_picture(str(assets["actual_wind"]), Inches(2.39), Inches(2.67), Inches(2.68), Inches(2.34))
    add_text(slide, "IRENA / VORTEX · ANNUAL MEAN", 1.10, 5.27, 4.94, 0.16, size=7.4, color=MUTED, bold=True)
    wind_colors = ["FFFFFF", "1616D8", "006CFF", "00E9EE", "4EE36B", "F1F500", "FF8900", "F51616", "7B0000"]
    wind_x = 1.10
    wind_w = 4.94 / len(wind_colors)
    for index, color in enumerate(wind_colors):
        add_rect(slide, wind_x + index * wind_w, 5.54, wind_w + 0.01, 0.14, fill=color, radius=False)
    add_text(slide, "0", 1.10, 5.76, 0.50, 0.14, size=7.3, color=PALE)
    add_text(slide, "7.5", 3.34, 5.76, 0.60, 0.14, size=7.3, color=PALE, align=PP_ALIGN.CENTER)
    add_text(slide, "15 m/s", 5.35, 5.76, 0.70, 0.14, size=7.3, color=PALE, align=PP_ALIGN.RIGHT)

    # Solar resource card
    add_rect(slide, 6.94, 1.65, 5.66, 4.58, fill=CARD, line=LINE)
    add_circle(slide, 7.20, 1.93, 0.22, AMBER)
    add_text(slide, "ACTUAL SOLAR IRRADIANCE MAP", 7.54, 1.90, 2.90, 0.18, size=8.5, color=AMBER, bold=True)
    add_text(slide, "Global horizontal irradiation (GHI)", 7.20, 2.21, 4.72, 0.26, size=14, color=WHITE, bold=True)
    add_rect(slide, 7.20, 2.57, 5.14, 2.53, fill=NAVY_2, line=LINE)
    slide.shapes.add_picture(str(assets["solar"]), Inches(8.46), Inches(2.72), Inches(2.60), Inches(2.20))
    add_text(slide, "GLOBAL SOLAR ATLAS · LONG-TERM DAILY GHI", 7.42, 5.27, 4.70, 0.16, size=7.3, color=MUTED, bold=True)
    gradient_colors = ["2B2C7C", "006DBA", "00A6A6", "F5D547", "F59E0B", "EF4444"]
    gradient_x = 7.42
    gradient_w = 4.70 / len(gradient_colors)
    for index, color in enumerate(gradient_colors):
        add_rect(slide, gradient_x + index * gradient_w, 5.54, gradient_w + 0.01, 0.14, fill=color, radius=False)
    add_text(slide, "4.0", 7.42, 5.76, 0.55, 0.15, size=7.3, color=PALE)
    add_text(slide, "5.5", 9.52, 5.76, 0.55, 0.15, size=7.3, color=PALE, align=PP_ALIGN.CENTER)
    add_text(slide, "7.0 kWh/m²/day", 10.78, 5.76, 1.34, 0.15, size=7.3, color=PALE, align=PP_ALIGN.RIGHT)

    # Map-driven prediction callout
    add_rect(slide, 0.72, 6.39, 11.88, 0.53, fill=NAVY_2, line=CYAN)
    add_text(slide, "MAP-BASED PREDICTION ACCESS", 0.98, 6.56, 2.55, 0.14, size=7.8, color=CYAN, bold=True)
    add_text(slide, "Select a location for a 7-day wind forecast; use GHI, DNI and PVOUT layers for solar-resource and PV-potential estimates.", 3.55, 6.51, 8.62, 0.22, size=9.1, color=PALE)
    add_footer(slide, 3)


def slide_dashboard(prs, assets):
    slide = new_slide(prs)
    add_header(slide, "Live operations", "An immediate view of fleet performance", "Headline indicators, map status and site comparison are available in one screen.")
    add_picture(slide, assets["dashboard"], 4.42, 1.66, 8.12, 4.82)
    features = [
        ("Fleet KPIs", "Active points, wind speed, energy and availability", CYAN),
        ("Measured status", "Latest readings with clear data-source context", TEAL),
        ("Site comparison", "Spot outliers and prioritise investigation", AMBER),
    ]
    for i, (title, body, accent) in enumerate(features):
        y = 1.73 + i * 1.45
        add_circle(slide, 0.78, y + 0.04, 0.34, accent)
        add_text(slide, str(i + 1), 0.78, y + 0.115, 0.34, 0.11, size=7.5, color=NAVY, bold=True, align=PP_ALIGN.CENTER)
        add_text(slide, title, 1.28, y, 2.75, 0.28, size=14, color=WHITE, bold=True)
        add_text(slide, body, 1.28, y + 0.42, 2.75, 0.58, size=10.5, color=PALE)
    add_rect(slide, 0.76, 6.10, 3.12, 0.42, fill=CARD_2, line=LINE)
    add_text(slide, "MEASURED DATA  •  CLEAR PROVENANCE", 0.93, 6.25, 2.78, 0.12, size=7.2, color=CYAN_2, bold=True, align=PP_ALIGN.CENTER)
    add_footer(slide, 4)


def slide_telemetry(prs, assets):
    slide = new_slide(prs)
    add_header(slide, "Wind-point monitoring", "Field telemetry with site-level context", "Each mast contributes a traceable stream of environmental and wind measurements.")
    add_picture(slide, assets["site_1"], 7.58, 1.63, 2.32, 4.78)
    add_picture(slide, assets["site_2"], 10.12, 1.63, 2.32, 4.78)
    add_text(slide, "MEASUREMENT CHANNELS", 0.75, 1.75, 3.1, 0.2, size=8.5, color=CYAN, bold=True)
    channels = [
        ("Wind speed & direction", "Core resource signal", CYAN),
        ("Temperature & humidity", "Environmental context", TEAL),
        ("Air pressure", "Atmospheric condition", AMBER),
        ("Availability & quality", "Trust in every record", RED),
    ]
    for i, (title, detail, accent) in enumerate(channels):
        y = 2.10 + i * 0.83
        add_rect(slide, 0.74, y, 5.86, 0.65, fill=CARD, line=LINE)
        add_rect(slide, 0.74, y, 0.055, 0.65, fill=accent, radius=False)
        add_text(slide, title, 1.02, y + 0.14, 2.85, 0.2, size=11.5, color=WHITE, bold=True)
        add_text(slide, detail, 3.86, y + 0.15, 2.45, 0.19, size=9.5, color=MUTED, align=PP_ALIGN.RIGHT)
    add_line(slide, 1.05, 6.07, 6.38, 6.07, color=LINE, width=1.2)
    stages = [("SENSORS", CYAN), ("LOGGER", CYAN_2), ("API", TEAL), ("DASHBOARD", AMBER)]
    for i, (name, accent) in enumerate(stages):
        x = 0.78 + i * 1.63
        add_circle(slide, x, 5.90, 0.22, accent)
        add_text(slide, name, x + 0.34, 5.96, 1.03, 0.12, size=7.4, color=PALE, bold=True)
    add_text(slide, "FIELD MAST 01", 7.73, 6.56, 2.0, 0.16, size=7.5, color=MUTED, bold=True, align=PP_ALIGN.CENTER)
    add_text(slide, "FIELD MAST 02", 10.28, 6.56, 2.0, 0.16, size=7.5, color=MUTED, bold=True, align=PP_ALIGN.CENTER)
    add_footer(slide, 5)


def slide_reports(prs, assets):
    slide = new_slide(prs)
    add_header(slide, "Reports & analytics", "Turn measured records into management-ready insight", "Filter-aware summaries expose performance, environment, quality and assessment measures.")
    add_picture(slide, assets["reports"], 0.74, 1.66, 8.12, 4.88)
    callouts = [
        ("Default reports", "Fast access to standard measured-data indicators.", CYAN),
        ("Advanced analytics", "Explore relationships, trends and operating context.", TEAL),
        ("Compare sites", "Benchmark wind points on the same reporting basis.", AMBER),
        ("Export & save", "Carry selected views into review and decision workflows.", RED),
    ]
    for i, (title, body, accent) in enumerate(callouts):
        y = 1.73 + i * 1.18
        add_rect(slide, 9.22, y, 3.28, 0.96, fill=CARD, line=LINE)
        add_circle(slide, 9.46, y + 0.24, 0.18, accent)
        add_text(slide, title, 9.80, y + 0.15, 2.42, 0.21, size=11.5, color=WHITE, bold=True)
        add_text(slide, body, 9.80, y + 0.43, 2.37, 0.39, size=8.8, color=PALE)
    add_footer(slide, 6)


def slide_predictions(prs, assets):
    slide = new_slide(prs)
    add_header(slide, "AI & machine-learning predictions", "Move from observation to forward outlook", "Validated AI/ML models use measured history and live map data to generate site and fleet forecasts.")
    add_picture(slide, assets["predictions"], 0.72, 1.66, 6.15, 3.65)
    add_rect(slide, 0.72, 5.55, 6.15, 0.99, fill=NAVY_2, line=LINE)
    forecast_specs = [("7–180 DAYS", "Flexible horizon", CYAN), ("WIND + DENSITY", "Predictive measures", TEAL), ("SITE OR FLEET", "Selectable scope", AMBER)]
    for index, (value, label, accent) in enumerate(forecast_specs):
        x = 0.98 + index * 1.96
        add_circle(slide, x, 5.82, 0.16, accent)
        add_text(slide, value, x + 0.28, 5.75, 1.48, 0.18, size=8.6, color=WHITE, bold=True)
        add_text(slide, label, x + 0.28, 6.05, 1.48, 0.16, size=7.6, color=MUTED)

    add_rect(slide, 7.14, 1.66, 5.46, 3.29, fill=CARD, line=CYAN)
    add_text(slide, "DAILY PREDICTIONS POPUP", 7.38, 1.83, 2.80, 0.18, size=8.4, color=CYAN, bold=True)
    add_text(slide, "Clearly exposes the predictive model and day-by-day outputs", 9.32, 1.83, 3.02, 0.18, size=7.7, color=MUTED, align=PP_ALIGN.RIGHT)
    slide.shapes.add_picture(str(assets["daily_predictions"]), Inches(7.34), Inches(2.15), Inches(5.06), Inches(3.03))

    add_rect(slide, 7.14, 5.24, 5.46, 1.30, fill=NAVY_2, line=LINE)
    add_circle(slide, 7.42, 5.50, 0.28, TEAL)
    add_text(slide, "AI / ML FORECAST ENGINE", 7.86, 5.43, 2.70, 0.20, size=9.3, color=TEAL, bold=True)
    add_text(slide, "Autoregressive machine-learning regression and statistical baselines are compared by rolling-validation MAE; the best model is selected per wind point.", 7.86, 5.78, 4.34, 0.52, size=8.8, color=PALE)
    add_footer(slide, 7)


def slide_history(prs, assets):
    slide = new_slide(prs)
    add_header(slide, "History & data quality", "Investigate what changed — and when", "Year and month navigation makes long-term measurements accessible without losing site context.")
    add_picture(slide, assets["history"], 4.34, 1.66, 8.18, 4.87)
    add_text(slide, "HISTORICAL WORKSPACE", 0.75, 1.78, 2.8, 0.2, size=8.5, color=CYAN, bold=True)
    entries = [
        ("Metric selection", "Wind, temperature, humidity, pressure, availability and quality", CYAN),
        ("Flexible scope", "Review all sites or isolate a single wind point", TEAL),
        ("Calendar drill-down", "Move from annual overview to monthly and daily detail", AMBER),
        ("Coverage signals", "Separate missing periods from measured observations", RED),
    ]
    for i, (title, body, accent) in enumerate(entries):
        y = 2.12 + i * 1.0
        add_circle(slide, 0.78, y + 0.06, 0.26, accent)
        add_text(slide, str(i + 1), 0.78, y + 0.12, 0.26, 0.09, size=6.6, color=NAVY, bold=True, align=PP_ALIGN.CENTER)
        add_text(slide, title, 1.20, y, 2.75, 0.22, size=11.8, color=WHITE, bold=True)
        add_text(slide, body, 1.20, y + 0.31, 2.75, 0.5, size=9.2, color=PALE)
    add_footer(slide, 8)


def slide_alerts(prs):
    slide = new_slide(prs)
    add_header(slide, "Operational alerting", "Get the right message to the right people", "Outage events can be previewed, targeted, delivered and audited across multiple channels.")

    # Alert flow
    stages = [
        ("1", "EVENT", "Asset unavailable", RED),
        ("2", "AUDIENCE", "Person or workgroup", AMBER),
        ("3", "DELIVERY", "SMS • email • push", CYAN),
        ("4", "AUDIT", "Status and timestamp", TEAL),
    ]
    for i, (number, title, detail, accent) in enumerate(stages):
        y = 1.82 + i * 1.13
        add_rect(slide, 0.75, y, 4.48, 0.90, fill=CARD, line=LINE)
        add_circle(slide, 0.98, y + 0.21, 0.42, accent)
        add_text(slide, number, 0.98, y + 0.31, 0.42, 0.12, size=8, color=NAVY, bold=True, align=PP_ALIGN.CENTER)
        add_text(slide, title, 1.62, y + 0.16, 1.15, 0.18, size=8, color=accent, bold=True)
        add_text(slide, detail, 1.62, y + 0.43, 3.25, 0.26, size=11.5, color=WHITE, bold=True)
        if i < 3:
            add_line(slide, 3.00, y + 0.90, 3.00, y + 1.13, color=LINE, width=1.2)

    # Phone and message
    add_rect(slide, 6.05, 1.58, 3.05, 5.13, fill="020A14", line=LINE)
    add_rect(slide, 6.24, 1.82, 2.67, 4.65, fill="F3F8FC", line=None)
    add_rect(slide, 7.14, 1.70, 0.85, 0.10, fill="1B2B3B", radius=True)
    add_text(slide, "14:35", 6.46, 1.98, 0.6, 0.16, size=7.5, color=INK, bold=True)
    add_text(slide, "●  Wind Alert", 6.46, 2.42, 1.95, 0.22, size=10.5, color=INK, bold=True)
    add_rect(slide, 6.45, 2.86, 2.13, 2.08, fill="D9F4FF", line=None)
    add_text(slide, "MANGWE WIND POINT", 6.67, 3.08, 1.72, 0.20, size=8, color="08759F", bold=True)
    add_text(slide, "Asset unavailable", 6.67, 3.42, 1.68, 0.25, size=12.5, color=INK, bold=True)
    add_text(slide, "29 Oct 2026 · 14:35\nReason: telemetry signal lost", 6.67, 3.88, 1.68, 0.55, size=8.5, color="38546B")
    add_text(slide, "Open dashboard  ›", 6.67, 4.62, 1.62, 0.20, size=8.5, color="08759F", bold=True)
    add_circle(slide, 7.43, 6.06, 0.24, fill="263746")

    add_text(slide, "DELIVERY CHANNELS", 9.64, 1.83, 2.7, 0.18, size=8.5, color=CYAN, bold=True)
    channels = [
        ("SMS", "Mobile-first outage notification", CYAN),
        ("EMAIL", "Detailed operational context", AMBER),
        ("WEB PUSH", "Encrypted browser notification", TEAL),
    ]
    for i, (title, detail, accent) in enumerate(channels):
        y = 2.20 + i * 1.05
        add_rect(slide, 9.62, y, 2.86, 0.82, fill=CARD, line=LINE)
        add_rect(slide, 9.62, y, 0.05, 0.82, fill=accent, radius=False)
        add_text(slide, title, 9.88, y + 0.14, 1.45, 0.18, size=9, color=accent, bold=True)
        add_text(slide, detail, 9.88, y + 0.39, 2.28, 0.25, size=8.3, color=PALE)
    add_rect(slide, 9.62, 5.58, 2.86, 0.78, fill=NAVY_2, line=LINE)
    add_text(slide, "SAFE TESTING", 9.88, 5.73, 2.1, 0.17, size=8, color=CYAN_2, bold=True)
    add_text(slide, "Preview before live delivery", 9.88, 5.99, 2.2, 0.18, size=8.8, color=PALE)
    add_footer(slide, 9)


def slide_close(prs):
    slide = new_slide(prs)
    add_text(slide, "COMPLETE OPERATIONAL LOOP", 0.76, 0.60, 4.4, 0.22, size=9, color=CYAN, bold=True)
    add_text(slide, "One system. Every wind-resource decision.", 0.76, 1.02, 10.9, 0.64, size=31, color=WHITE, bold=True)
    add_text(slide, "A connected platform for monitoring, evidence, planning and response.", 0.78, 1.78, 9.4, 0.36, size=14, color=PALE)

    items = [
        ("MAP", "Know where", CYAN),
        ("MONITOR", "Know now", CYAN_2),
        ("REPORT", "Know why", TEAL),
        ("PREDICT", "Know next", AMBER),
        ("ALERT", "Act early", RED),
    ]
    for i, (title, detail, accent) in enumerate(items):
        x = 0.82 + i * 2.47
        add_rect(slide, x, 2.78, 2.06, 1.58, fill=CARD, line=LINE)
        add_circle(slide, x + 0.20, 3.03, 0.24, accent)
        add_text(slide, title, x + 0.20, 3.46, 1.65, 0.20, size=10.5, color=WHITE, bold=True)
        add_text(slide, detail, x + 0.20, 3.84, 1.65, 0.21, size=9.5, color=MUTED)
    add_line(slide, 1.02, 5.18, 12.30, 5.18, color=LINE, width=1.1)
    add_text(slide, "Operational outcome", 0.82, 5.56, 2.6, 0.24, size=10, color=CYAN, bold=True)
    add_text(slide, "Faster awareness  •  Better evidence  •  Stronger planning  •  Accountable response", 3.10, 5.52, 9.1, 0.32, size=14, color=WHITE, bold=True, align=PP_ALIGN.RIGHT)
    add_rect(slide, 0.82, 6.35, 11.63, 0.33, fill=CARD_2, line=None)
    add_rect(slide, 0.82, 6.35, 8.72, 0.33, fill=CYAN, line=None)
    add_text(slide, "10", 12.1, 7.12, 0.5, 0.2, size=8, color=PALE, bold=True, align=PP_ALIGN.RIGHT)


def validate(prs):
    if len(prs.slides) != 10:
        raise RuntimeError(f"Expected 10 slides, found {len(prs.slides)}")
    all_text = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if hasattr(shape, "text"):
                all_text.append(shape.text)
    text_blob = "\n".join(all_text).lower()
    forbidden = "zet" + "dc"
    if forbidden in text_blob:
        raise RuntimeError("Forbidden organisation reference found in slide text")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    assets = build_assets()

    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W)
    prs.slide_height = Inches(SLIDE_H)
    prs.core_properties.title = "Wind Resource Monitoring System"
    prs.core_properties.subject = "System capability overview"
    prs.core_properties.author = "Systems Team"
    prs.core_properties.keywords = "wind resource, monitoring, maps, reports, predictions, alerts"

    slide_cover(prs, assets)
    slide_at_glance(prs)
    slide_map(prs, assets)
    slide_dashboard(prs, assets)
    slide_telemetry(prs, assets)
    slide_reports(prs, assets)
    slide_predictions(prs, assets)
    slide_history(prs, assets)
    slide_alerts(prs)
    slide_close(prs)
    validate(prs)
    prs.save(OUTPUT)
    print(OUTPUT)


if __name__ == "__main__":
    main()
