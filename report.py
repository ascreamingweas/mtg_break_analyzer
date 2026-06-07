"""HTML report generator for MTG Break Analyzer.

Produces a self-contained HTML page with:
- Break composition summary with set icons
- Digit break rankings with EV bars and top hits
- Hybrid break rankings (color + overflow digits + combined outlook)
- Tab toggle between digit and hybrid views
- Card image hover preview via Scryfall
"""

import html as html_mod
from scryfall import get_card_price, get_set_info
from analysis import compute_hit_or_bust, MONO_COLORS

# MTG color styling
COLOR_STYLES = {
    "White":      {"bg": "#f5f5dc", "fg": "#333", "accent": "#f5f0e0", "icon": "W"},
    "Blue":       {"bg": "#1a6fb5", "fg": "#fff", "accent": "#2980b9", "icon": "U"},
    "Black":      {"bg": "#3d3d3d", "fg": "#eee", "accent": "#555",    "icon": "B"},
    "Red":        {"bg": "#c0392b", "fg": "#fff", "accent": "#e74c3c", "icon": "R"},
    "Green":      {"bg": "#27ae60", "fg": "#fff", "accent": "#2ecc71", "icon": "G"},
    "Multicolor": {"bg": "#c8a415", "fg": "#fff", "accent": "#f1c40f", "icon": "M"},
    "Colorless":  {"bg": "#7f8c8d", "fg": "#fff", "accent": "#95a5a6", "icon": "C"},
    "Land":       {"bg": "#8b7355", "fg": "#fff", "accent": "#a0845c", "icon": "L"},
}

RANK_COLORS = ["#ffd700", "#c0c0c0", "#cd7f32"]  # gold, silver, bronze


def _esc(text):
    return html_mod.escape(str(text))


def _fmt_price(price):
    return f"${price:,.2f}"


def _card_ev(card):
    """Get the display EV for a card — weighted EV if available, else raw price."""
    return card.get("_weighted_ev", get_card_price(card))


def _card_hover_span(card, show_ev=True):
    """Build an HTML span for a card name with hover image support."""
    name = _esc(card["name"])
    img = _esc(card.get("image_uri", ""))
    set_code = _esc(card.get("set", "").upper())
    col_num = _esc(card.get("collector_number", ""))
    market_price = get_card_price(card)
    weighted_ev = card.get("_weighted_ev", 0)
    has_weighting = weighted_ev > 0 and weighted_ev != market_price
    ev_html = ""
    if show_ev and has_weighting:
        ev_html = f' <span class="card-ev">EV: {_fmt_price(weighted_ev)}</span>'
    col_html = f' <span class="card-colnum">#{col_num}</span>' if col_num else ""
    return (
        f'<span class="card-hover" data-img="{img}">'
        f'{name} <span class="card-set">{set_code}</span>{col_html}'
        f'<span class="card-price">{_fmt_price(market_price)}</span>'
        f'{ev_html}</span>'
    )


def _ev_bar_html(ev, max_ev, share_pct):
    """Build an EV bar with value and share."""
    width = (ev / max_ev * 100) if max_ev > 0 else 0
    return (
        f'<div class="ev-cell">'
        f'<div class="ev-amount">{_fmt_price(ev)}</div>'
        f'<div class="ev-bar-wrap"><div class="ev-bar-fill" style="width:{width:.1f}%"></div></div>'
        f'<div class="ev-share">{share_pct:.1f}%</div>'
        f'</div>'
    )


def _verdict_badge(verdict):
    cls = "verdict-bust" if verdict == "hit-or-bust" else "verdict-steady"
    label = "Hit-or-Bust" if verdict == "hit-or-bust" else "Steady"
    icon = "⚠" if verdict == "hit-or-bust" else "✓"
    return f'<span class="verdict {cls}">{icon} {label}</span>'


def _cost_cell_html(ev, spot_cost):
    """Build an HTML cell comparing EV to spot cost."""
    if spot_cost <= 0:
        return ""
    diff = ev - spot_cost
    cls = "profit" if diff >= 0 else "loss"
    sign = "+" if diff >= 0 else ""
    ratio = ev / spot_cost if spot_cost > 0 else 0
    return (
        f'<td class="cost-cell">'
        f'<div class="cost-diff {cls}">{sign}{_fmt_price(diff)}</div>'
        f'<div class="cost-ratio">{ratio:.2f}x return</div>'
        f'</td>'
    )


def _cost_summary_html(evs, spot_cost, label="digit"):
    """Build a summary bar showing profitable vs. unprofitable spots."""
    total = len(evs)
    avg_ev = sum(evs) / total if total else 0

    # Always show avg EV card
    cards = f"""
        <div class="cost-summary-card">
            <div class="val neutral">{_fmt_price(avg_ev)}</div>
            <div class="lbl">Avg EV per {label}</div>
        </div>"""

    if spot_cost > 0:
        profitable = sum(1 for ev in evs if ev >= spot_cost)
        avg_diff = avg_ev - spot_cost
        avg_cls = "profit" if avg_diff >= 0 else "loss"
        cards += f"""
        <div class="cost-summary-card">
            <div class="val neutral">{profitable}/{total}</div>
            <div class="lbl">Spots Above Buy-in</div>
        </div>
        <div class="cost-summary-card">
            <div class="val {avg_cls}">{"+" if avg_diff >= 0 else ""}{_fmt_price(avg_diff)}</div>
            <div class="lbl">Avg vs. Spot Cost</div>
        </div>
        <div class="cost-summary-card">
            <div class="val neutral">{avg_ev / spot_cost:.2f}x</div>
            <div class="lbl">Avg Return</div>
        </div>"""

    return f"""
    <div class="cost-summary">{cards}
    </div>"""


def _top_hits_html(cards, n=3):
    """Build HTML for top N card hits by weighted EV, plus notable high-value pulls."""
    if not cards:
        return '<span class="no-hits">—</span>'

    # Top N by weighted EV (already sorted)
    top_by_ev = cards[:n]
    top_ev_names = {c["name"] for c in top_by_ev}

    rows = []
    for i, card in enumerate(top_by_ev):
        rank_cls = f' class="top-{i+1}"' if i < 3 else ""
        rows.append(f'<div{rank_cls}>{_card_hover_span(card)}</div>')

    # Find notable cards with high market price not in top EV list
    by_market = sorted(cards, key=lambda c: get_card_price(c), reverse=True)
    notables = [c for c in by_market if c["name"] not in top_ev_names and get_card_price(c) > 0][:2]
    if notables:
        rows.append('<div class="notable-label">Notable pulls:</div>')
        for card in notables:
            rows.append(f'<div class="notable-hit">{_card_hover_span(card, show_ev=False)}</div>')

    return "\n".join(rows)


def generate_report_html(digit_result, hybrid_result, composition,
                         spot_cost=0.0, total_break_cost=0.0, pack_prices=None,
                         price_defaults=None, dealing_result=None):
    """Generate a self-contained HTML report for break analysis results.

    Args:
        digit_result: output of analyze_digit_break()
        hybrid_result: output of analyze_hybrid_break()
        composition: list of (count, set_code, product_type) tuples
        spot_cost: what the user paid for their break spot
        total_break_cost: total cost of all packs in the break
        pack_prices: dict of set_code -> price per pack
        price_defaults: dict of set_code -> bool (True = default pricing)
        dealing_result: output of analyze_dealing_break() (optional)
    """
    pack_prices = pack_prices or {}
    price_defaults = price_defaults or {}

    # Gather set info for the summary
    sets_info = []
    for count, set_code, product_type in composition:
        info = get_set_info(set_code) or {}
        pp = pack_prices.get(set_code, 0)
        is_default = price_defaults.get(set_code, True)
        sets_info.append({
            "code": set_code,
            "name": info.get("name", set_code.upper()),
            "count": count,
            "type": product_type,
            "icon": info.get("icon_svg_uri", ""),
            "pack_price": pp,
            "price_is_default": is_default,
        })

    total_packs = sum(s["count"] for s in sets_info)
    has_cost_data = spot_cost > 0

    # Build the HTML
    html = _build_head()
    html += _build_header(sets_info, total_packs, digit_result,
                          spot_cost, total_break_cost)
    html += _build_tabs(include_dealing=dealing_result is not None)
    html += _build_digit_tab(digit_result, spot_cost)
    color_spot_cost = spot_cost * 2 if spot_cost > 0 else 0
    html += _build_hybrid_tab(hybrid_result, color_spot_cost)
    if dealing_result is not None:
        html += _build_dealing_tab(dealing_result, spot_cost)
    html += _build_footer()
    html += _build_scripts()
    html += "</body></html>"
    return html


def _build_head():
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Break Analysis Report</title>
<style>
{_get_css()}
</style>
</head>
<body>
"""


def _get_css():
    return """
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background: #0f0f1a;
    color: #e0e0e0;
    min-height: 100vh;
}

/* Header */
.report-header {
    background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
    padding: 32px 40px;
    border-bottom: 1px solid #2a2a4a;
}
.report-header h1 {
    font-size: 1.6em;
    font-weight: 700;
    color: #fff;
    margin-bottom: 4px;
}
.report-header .subtitle {
    color: #888;
    font-size: 0.85em;
    margin-bottom: 20px;
}
.break-summary {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    margin-bottom: 16px;
}
.set-chip {
    display: flex;
    align-items: center;
    gap: 8px;
    background: rgba(108,99,255,0.1);
    border: 1px solid rgba(108,99,255,0.3);
    border-radius: 8px;
    padding: 8px 14px;
}
.set-chip img {
    width: 20px;
    height: 20px;
    filter: brightness(0) invert(1);
}
.set-chip .set-name { font-weight: 600; color: #ccc; }
.set-chip .set-detail { font-size: 0.8em; color: #888; }
.header-stats {
    display: flex;
    gap: 32px;
    margin-top: 16px;
}
.header-stat {
    text-align: center;
}
.header-stat .val {
    font-size: 1.8em;
    font-weight: 700;
    color: #6c63ff;
}
.header-stat .lbl {
    font-size: 0.75em;
    color: #888;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}

/* Tabs */
.tab-bar {
    display: flex;
    background: #1a1a2e;
    border-bottom: 2px solid #2a2a4a;
    padding: 0 40px;
    position: sticky;
    top: 0;
    z-index: 10;
}
.tab {
    padding: 14px 28px;
    font-size: 0.95em;
    font-weight: 600;
    color: #888;
    cursor: pointer;
    border: none;
    background: none;
    border-bottom: 3px solid transparent;
    margin-bottom: -2px;
    transition: color 0.2s, border-color 0.2s;
}
.tab:hover { color: #ccc; }
.tab.active {
    color: #6c63ff;
    border-bottom-color: #6c63ff;
}
.tab-content {
    display: none;
    padding: 24px 40px 40px;
    max-width: 1100px;
}
.tab-content.active { display: block; }

/* Section headers */
.section-title {
    font-size: 1.15em;
    font-weight: 700;
    color: #fff;
    margin: 28px 0 16px;
    display: flex;
    align-items: center;
    gap: 10px;
}
.section-title:first-child { margin-top: 0; }
.section-subtitle {
    font-size: 0.85em;
    color: #888;
    margin: -10px 0 16px;
}
.pool-stats {
    display: flex;
    gap: 24px;
    margin-bottom: 20px;
    flex-wrap: wrap;
}
.pool-stat {
    background: #16213e;
    border-radius: 8px;
    padding: 12px 20px;
    text-align: center;
}
.pool-stat .val { font-size: 1.3em; font-weight: 700; color: #6c63ff; }
.pool-stat .lbl { font-size: 0.75em; color: #888; margin-top: 2px; }

/* Rankings table */
.rankings {
    width: 100%;
    border-collapse: collapse;
}
.rankings th {
    text-align: left;
    padding: 10px 12px;
    font-size: 0.75em;
    font-weight: 600;
    color: #666;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    border-bottom: 1px solid #2a2a4a;
}
.rankings td {
    padding: 12px;
    border-bottom: 1px solid rgba(255,255,255,0.04);
    vertical-align: top;
}
.rankings tr:hover { background: rgba(108,99,255,0.04); }

/* Rank column */
.rank-cell {
    font-weight: 700;
    font-size: 0.85em;
    color: #666;
    width: 40px;
    text-align: center;
}
.rank-1 .rank-cell { color: #ffd700; }
.rank-2 .rank-cell { color: #c0c0c0; }
.rank-3 .rank-cell { color: #cd7f32; }

/* Digit cell */
.digit-cell {
    width: 52px;
    text-align: center;
}
.digit-badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    border-radius: 50%;
    font-size: 1.2em;
    font-weight: 700;
    background: #16213e;
    border: 2px solid #2a2a4a;
    color: #ccc;
}
.rank-1 .digit-badge { border-color: #ffd700; color: #ffd700; }
.rank-2 .digit-badge { border-color: #c0c0c0; color: #c0c0c0; }
.rank-3 .digit-badge { border-color: #cd7f32; color: #cd7f32; }

/* Color cell */
.color-cell {
    width: 120px;
}
.color-badge {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 6px 12px;
    border-radius: 6px;
    font-weight: 600;
    font-size: 0.9em;
}
.color-icon {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    border-radius: 50%;
    font-size: 0.75em;
    font-weight: 700;
}

/* EV cell */
.ev-cell { width: 200px; }
.ev-amount {
    font-weight: 700;
    font-size: 1em;
    color: #e0e0e0;
    margin-bottom: 4px;
}
.ev-bar-wrap {
    height: 6px;
    background: #1a1a2e;
    border-radius: 3px;
    overflow: hidden;
    margin-bottom: 3px;
}
.ev-bar-fill {
    height: 100%;
    background: linear-gradient(90deg, #6c63ff, #48c6ef);
    border-radius: 3px;
    transition: width 0.6s ease;
}
.ev-share {
    font-size: 0.75em;
    color: #666;
}

/* Verdict */
.verdict {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 4px 10px;
    border-radius: 12px;
    font-size: 0.78em;
    font-weight: 600;
    white-space: nowrap;
}
.verdict-steady {
    background: rgba(46,204,113,0.15);
    color: #2ecc71;
}
.verdict-bust {
    background: rgba(231,76,60,0.15);
    color: #e74c3c;
}

/* Cost comparison */
.cost-cell { white-space: nowrap; text-align: center; }
.cost-diff {
    font-weight: 700;
    font-size: 1em;
}
.cost-diff.profit { color: #2ecc71; }
.cost-diff.loss { color: #e74c3c; }
.cost-ratio {
    font-size: 0.75em;
    color: #888;
    margin-top: 2px;
}
.cost-summary {
    display: flex; gap: 16px; flex-wrap: wrap;
    margin-bottom: 16px;
}
.cost-summary-card {
    background: #16213e;
    border-radius: 8px;
    padding: 12px 18px;
    text-align: center;
}
.cost-summary-card .val { font-size: 1.2em; font-weight: 700; }
.cost-summary-card .val.profit { color: #2ecc71; }
.cost-summary-card .val.loss { color: #e74c3c; }
.cost-summary-card .val.neutral { color: #6c63ff; }
.cost-summary-card .lbl { font-size: 0.72em; color: #888; margin-top: 2px; text-transform: uppercase; }

/* Top hits */
.top-hits { min-width: 250px; }
.top-hits > div {
    padding: 2px 0;
    font-size: 0.85em;
}
.top-hits .top-1 { font-weight: 600; }
.top-hits .top-2, .top-hits .top-3 { color: #aaa; }
.card-hover {
    cursor: pointer;
    transition: color 0.15s;
    position: relative;
}
.card-hover:hover { color: #6c63ff; }
.card-set {
    font-size: 0.75em;
    color: #999;
    margin-left: 4px;
    background: rgba(255,255,255,0.06);
    padding: 1px 5px;
    border-radius: 3px;
}
.card-price {
    font-weight: 600;
    color: #6c63ff;
    margin-left: 6px;
    font-size: 0.9em;
}
.card-colnum {
    font-size: 0.7em;
    color: #666;
    margin-left: 2px;
}
.card-ev {
    font-size: 0.75em;
    color: #888;
    margin-left: 4px;
    font-weight: 400;
}
.notable-label {
    font-size: 0.72em;
    color: #666;
    text-transform: uppercase;
    letter-spacing: 0.3px;
    margin-top: 4px;
    padding-top: 4px;
    border-top: 1px solid rgba(255,255,255,0.06);
}
.notable-hit {
    opacity: 0.65;
    font-size: 0.82em;
}
.no-hits { color: #444; }

/* Card preview hover */
#cardPreview {
    display: none;
    position: fixed;
    z-index: 1000;
    pointer-events: none;
    width: 250px;
    border-radius: 12px;
    overflow: hidden;
    box-shadow: 0 8px 32px rgba(0,0,0,0.6);
    border: 2px solid #2a2a4a;
}
#cardPreview img {
    display: block;
    width: 100%;
    height: auto;
}

/* Combined outlook table */
.outlook-table {
    width: 100%;
    border-collapse: collapse;
    margin-top: 12px;
}
.outlook-table th {
    padding: 10px 12px;
    font-size: 0.75em;
    font-weight: 600;
    color: #666;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    text-align: right;
    border-bottom: 1px solid #2a2a4a;
}
.outlook-table th:first-child { text-align: left; }
.outlook-table td {
    padding: 10px 12px;
    text-align: right;
    border-bottom: 1px solid rgba(255,255,255,0.04);
    font-size: 0.95em;
}
.outlook-table td:first-child { text-align: left; }
.outlook-best { color: #2ecc71; font-weight: 600; }
.outlook-worst { color: #e74c3c; }
.outlook-median { color: #f1c40f; }
.digit-pair-info {
    display: flex;
    gap: 16px;
    margin-bottom: 16px;
    flex-wrap: wrap;
}
.digit-pair-card {
    background: #16213e;
    border-radius: 8px;
    padding: 12px 18px;
    text-align: center;
}
.digit-pair-card .label {
    font-size: 0.75em;
    color: #888;
    text-transform: uppercase;
    margin-bottom: 4px;
}
.digit-pair-card .digits {
    font-size: 1.1em;
    font-weight: 700;
    color: #ccc;
}
.digit-pair-card .ev {
    font-size: 0.9em;
    color: #6c63ff;
    margin-top: 2px;
}
.digit-pair-card.best { border: 1px solid rgba(46,204,113,0.3); }
.digit-pair-card.worst { border: 1px solid rgba(231,76,60,0.3); }
.digit-pair-card.median { border: 1px solid rgba(241,196,15,0.3); }

/* Footer */
.report-footer {
    padding: 20px 40px;
    text-align: center;
    color: #444;
    font-size: 0.75em;
    border-top: 1px solid #1a1a2e;
}
.report-footer a { color: #6c63ff; text-decoration: none; }

/* Dealing Hits tab */
.dealing-floor-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
    margin-bottom: 12px;
}
.dealing-stat-card {
    background: #16213e;
    border: 1px solid #2a2a4a;
    border-radius: 8px;
    padding: 16px 20px;
}
.dealing-stat-title {
    font-size: 0.8em;
    color: #888;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    margin-bottom: 12px;
}
.dealing-stat-row {
    display: flex;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
}
.dealing-stat-row > div {
    font-size: 1.05em;
    font-weight: 700;
    color: #e0e0e0;
}
.dealing-stat-lbl {
    display: block;
    font-size: 0.7em;
    font-weight: 500;
    color: #888;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    margin-bottom: 2px;
}
.dealing-buyin-note {
    font-size: 0.8em;
    color: #888;
    margin-bottom: 12px;
}
.dealing-table .dealing-mean-cell {
    font-weight: 700;
    color: #e0e0e0;
    width: 90px;
}
.dealing-table .dealing-bar-cell {
    width: 60%;
    min-width: 280px;
}
.rank-bar {
    position: relative;
    height: 10px;
    background: rgba(255,255,255,0.04);
    border-radius: 5px;
    margin-bottom: 4px;
}
.rank-bar-range {
    position: absolute;
    top: 0;
    height: 100%;
    background: linear-gradient(90deg, rgba(108,99,255,0.4), rgba(108,99,255,0.7));
    border-radius: 5px;
}
.rank-bar-median {
    position: absolute;
    top: -2px;
    width: 4px;
    height: 14px;
    background: #fff;
    border-radius: 2px;
    transform: translateX(-2px);
    box-shadow: 0 0 4px rgba(255,255,255,0.6);
}
.dealing-bar-labels {
    display: flex;
    justify-content: space-between;
    font-size: 0.72em;
    color: #888;
}

/* Responsive */
@media (max-width: 800px) {
    .report-header, .tab-content { padding-left: 16px; padding-right: 16px; }
    .tab-bar { padding: 0 16px; }
    .rankings { font-size: 0.9em; }
    .header-stats { gap: 16px; }
    .dealing-floor-grid { grid-template-columns: 1fr; }
}
"""


def _build_header(sets_info, total_packs, digit_result, spot_cost=0, total_break_cost=0):
    # Compute per-set EV contribution from digit analysis cards
    set_ev_totals = {}
    for d in range(10):
        for card in digit_result["digits"][d]["cards"]:
            sc = card.get("set", "")
            set_ev_totals[sc] = set_ev_totals.get(sc, 0) + card.get("_weighted_ev", 0)

    chips = ""
    for s in sets_info:
        icon = f'<img src="{_esc(s["icon"])}" alt="">' if s["icon"] else ""
        price_label = ""
        if s.get("pack_price"):
            pricing_tag = "default" if s.get("price_is_default", True) else "custom"
            price_label = f' · {_fmt_price(s["pack_price"])}/pack <span style="opacity:0.6">({pricing_tag})</span>'
        set_ev = set_ev_totals.get(s["code"], 0)
        ev_note = f' · EV: {_fmt_price(set_ev)}' if set_ev > 0 else ""
        chips += (
            f'<div class="set-chip">'
            f'{icon}'
            f'<div>'
            f'<div class="set-name">{s["count"]}x {_esc(s["name"])}</div>'
            f'<div class="set-detail">{_esc(s["code"].upper())} · {_esc(s["type"])}{price_label}{ev_note}</div>'
            f'</div>'
            f'</div>'
        )

    # Build stats row
    stats = f"""
        <div class="header-stat">
            <div class="val">{total_packs}</div>
            <div class="lbl">Total Packs</div>
        </div>
        <div class="header-stat">
            <div class="val">{len(sets_info)}</div>
            <div class="lbl">Sets</div>
        </div>"""

    if total_break_cost > 0:
        stats += f"""
        <div class="header-stat">
            <div class="val">{_fmt_price(total_break_cost)}</div>
            <div class="lbl">Total Break Cost</div>
        </div>"""

    if spot_cost > 0:
        stats += f"""
        <div class="header-stat">
            <div class="val">{_fmt_price(spot_cost)}</div>
            <div class="lbl">Digit Spot Cost</div>
        </div>
        <div class="header-stat">
            <div class="val">{_fmt_price(spot_cost * 2)}</div>
            <div class="lbl">Color Spot Cost</div>
        </div>"""

    return f"""
<div class="report-header">
    <h1>Break Analysis Report</h1>
    <div class="subtitle">Generated from live Scryfall pricing data</div>
    <div class="break-summary">{chips}</div>
    <div class="header-stats">{stats}</div>
</div>
"""


def _build_tabs(include_dealing=False):
    dealing_tab = ('<button class="tab" data-tab="dealing-tab">Dealing Hits</button>'
                   if include_dealing else "")
    return f"""
<div class="tab-bar">
    <button class="tab active" data-tab="digit-tab">Digit Break</button>
    <button class="tab" data-tab="hybrid-tab">Hybrid Break</button>
    {dealing_tab}
</div>
"""


def _build_digit_tab(result, spot_cost=0):
    digits = result["digits"]
    total_ev = result["total_ev"]
    has_cost = spot_cost > 0

    ranked = sorted(range(10), key=lambda x: digits[x]["ev"], reverse=True)
    max_ev = digits[ranked[0]]["ev"] if ranked else 0

    rows = ""
    for rank, digit in enumerate(ranked, 1):
        ev = digits[digit]["ev"]
        share = (ev / total_ev * 100) if total_ev > 0 else 0
        hob = compute_hit_or_bust(digits[digit]["cards"])

        rank_cls = f"rank-{rank}" if rank <= 3 else ""
        cost_td = _cost_cell_html(ev, spot_cost) if has_cost else ""
        rows += f"""
        <tr class="{rank_cls}">
            <td class="rank-cell">{rank}</td>
            <td class="digit-cell"><span class="digit-badge">{digit}</span></td>
            <td>{_ev_bar_html(ev, max_ev, share)}</td>
            {cost_td}
            <td>{_verdict_badge(hob['verdict'])}</td>
            <td class="top-hits">{_top_hits_html(digits[digit]['top_hits'])}</td>
        </tr>"""

    cost_th = '<th>vs. Buy-in</th>' if has_cost else ""

    # Summary cards above table (always shows avg EV, adds cost cards when spot_cost > 0)
    digit_evs = [digits[d]["ev"] for d in range(10)]
    cost_summary = _cost_summary_html(digit_evs, spot_cost, "digit")

    return f"""
<div class="tab-content active" id="digit-tab">
    <div class="section-title">Digit Break Rankings</div>
    <div class="section-subtitle">Cards distributed by last digit of collector number (0–9)</div>
    {cost_summary}
    <table class="rankings">
        <thead><tr>
            <th>Rank</th><th>Digit</th><th>Expected Value</th>{cost_th}<th>Verdict</th><th>Top Hits</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>
</div>
"""


def _build_hybrid_tab(result, spot_cost=0):
    colors = result["colors"]
    overflow_digits = result["overflow_digits"]
    total_ev = result["total_ev"]
    overflow_total = result["overflow_total"]
    mono_total = total_ev - overflow_total
    has_cost = spot_cost > 0

    # Color rankings
    ranked_colors = sorted(MONO_COLORS, key=lambda c: colors[c]["ev"], reverse=True)
    max_color_ev = colors[ranked_colors[0]]["ev"] if ranked_colors else 0

    cost_th_color = '<th>vs. Buy-in</th>' if has_cost else ""
    color_rows = ""
    for rank, color in enumerate(ranked_colors, 1):
        ev = colors[color]["ev"]
        share = (ev / mono_total * 100) if mono_total > 0 else 0
        hob = compute_hit_or_bust(colors[color]["cards"])
        cs = COLOR_STYLES.get(color, COLOR_STYLES["Colorless"])
        rank_cls = f"rank-{rank}" if rank <= 3 else ""
        # Note: color EV is base only; combined outlook below shows full picture
        cost_td = _cost_cell_html(ev, spot_cost) if has_cost else ""

        color_rows += f"""
        <tr class="{rank_cls}">
            <td class="rank-cell">{rank}</td>
            <td class="color-cell">
                <span class="color-badge" style="background:rgba({_hex_to_rgb(cs['bg'])},0.2)">
                    <span class="color-icon" style="background:{cs['bg']};color:{cs['fg']}">{cs['icon']}</span>
                    {_esc(color)}
                </span>
            </td>
            <td>{_ev_bar_html(ev, max_color_ev, share)}</td>
            {cost_td}
            <td>{_verdict_badge(hob['verdict'])}</td>
            <td class="top-hits">{_top_hits_html(colors[color]['top_hits'])}</td>
        </tr>"""

    # Color cost summary (always shows avg EV, adds cost cards when spot_cost > 0)
    color_evs = [colors[c]["ev"] for c in MONO_COLORS]
    color_cost_summary = _cost_summary_html(color_evs, spot_cost, "color")

    # Overflow digit rankings
    ranked_overflow = sorted(range(10), key=lambda x: overflow_digits[x]["ev"], reverse=True)
    max_overflow_ev = overflow_digits[ranked_overflow[0]]["ev"] if ranked_overflow else 0

    overflow_rows = ""
    for rank, digit in enumerate(ranked_overflow, 1):
        ev = overflow_digits[digit]["ev"]
        share = (ev / overflow_total * 100) if overflow_total > 0 else 0
        hob = compute_hit_or_bust(overflow_digits[digit]["cards"])
        rank_cls = f"rank-{rank}" if rank <= 3 else ""

        overflow_rows += f"""
        <tr class="{rank_cls}">
            <td class="rank-cell">{rank}</td>
            <td class="digit-cell"><span class="digit-badge">{digit}</span></td>
            <td>{_ev_bar_html(ev, max_overflow_ev, share)}</td>
            <td>{_verdict_badge(hob['verdict'])}</td>
            <td class="top-hits">{_top_hits_html(overflow_digits[digit]['top_hits'])}</td>
        </tr>"""

    # Combined outlook
    outlook_html = _build_combined_outlook(colors, overflow_digits, spot_cost)

    cost_note = ""
    if has_cost:
        cost_note = '<div class="section-subtitle" style="color:#f1c40f">Note: Color base EV shown above does not include overflow digit pairs — see Combined Outlook below for full spot value</div>'

    return f"""
<div class="tab-content" id="hybrid-tab">
    <div class="section-title">Hybrid Break — Color Base</div>
    <div class="section-subtitle">Mono-colored cards distributed by color identity</div>
    {color_cost_summary}
    {cost_note}
    <table class="rankings">
        <thead><tr>
            <th>Rank</th><th>Color</th><th>Expected Value</th>{cost_th_color}<th>Verdict</th><th>Top Hits</th>
        </tr></thead>
        <tbody>{color_rows}</tbody>
    </table>

    <div class="section-title" style="margin-top:36px">Overflow Digits</div>
    <div class="section-subtitle">Multicolor + Colorless + Land cards distributed by last digit</div>
    <table class="rankings">
        <thead><tr>
            <th>Rank</th><th>Digit</th><th>Expected Value</th><th>Verdict</th><th>Top Hits</th>
        </tr></thead>
        <tbody>{overflow_rows}</tbody>
    </table>

    {outlook_html}
</div>
"""


def _build_combined_outlook(colors, overflow_digits, spot_cost=0):
    """Build the combined outlook section showing color + digit pair scenarios."""
    # Compute all possible 2-digit pairs
    pairs = []
    for i in range(10):
        for j in range(i + 1, 10):
            pair_ev = overflow_digits[i]["ev"] + overflow_digits[j]["ev"]
            pairs.append(((i, j), pair_ev))
    pairs.sort(key=lambda x: x[1], reverse=True)

    best = pairs[0]
    worst = pairs[-1]
    median = pairs[len(pairs) // 2]

    pair_cards = f"""
    <div class="digit-pair-info">
        <div class="digit-pair-card best">
            <div class="label">Best Pair</div>
            <div class="digits">{best[0][0]} &amp; {best[0][1]}</div>
            <div class="ev">{_fmt_price(best[1])}</div>
        </div>
        <div class="digit-pair-card median">
            <div class="label">Median Pair</div>
            <div class="digits">{median[0][0]} &amp; {median[0][1]}</div>
            <div class="ev">{_fmt_price(median[1])}</div>
        </div>
        <div class="digit-pair-card worst">
            <div class="label">Worst Pair</div>
            <div class="digits">{worst[0][0]} &amp; {worst[0][1]}</div>
            <div class="ev">{_fmt_price(worst[1])}</div>
        </div>
    </div>
    """

    # Outlook table: each color + best/median/worst
    has_cost = spot_cost > 0
    ranked_colors = sorted(MONO_COLORS, key=lambda c: colors[c]["ev"], reverse=True)
    table_rows = ""
    for color in ranked_colors:
        base = colors[color]["ev"]
        cs = COLOR_STYLES.get(color, COLOR_STYLES["Colorless"])
        median_total = base + median[1]

        # Cost column shows median scenario vs buy-in
        cost_td = ""
        if has_cost:
            diff = median_total - spot_cost
            cls = "profit" if diff >= 0 else "loss"
            sign = "+" if diff >= 0 else ""
            cost_td = f'<td class="cost-diff {cls}" style="font-size:0.85em">{sign}{_fmt_price(diff)}</td>'

        table_rows += f"""
        <tr>
            <td>
                <span class="color-badge" style="background:rgba({_hex_to_rgb(cs['bg'])},0.2)">
                    <span class="color-icon" style="background:{cs['bg']};color:{cs['fg']}">{cs['icon']}</span>
                    {_esc(color)}
                </span>
            </td>
            <td>{_fmt_price(base)}</td>
            <td class="outlook-best">{_fmt_price(base + best[1])}</td>
            <td class="outlook-median">{_fmt_price(median_total)}</td>
            <td class="outlook-worst">{_fmt_price(base + worst[1])}</td>
            {cost_td}
        </tr>"""

    cost_th = '<th>Median vs. Buy-in</th>' if has_cost else ""

    return f"""
    <div class="section-title" style="margin-top:36px">Combined Outlook</div>
    <div class="section-subtitle">Each color spot gets 2 random overflow digits — showing best, median, and worst case scenarios</div>
    {pair_cards}
    <table class="outlook-table">
        <thead><tr>
            <th>Color</th><th>Base EV</th><th>+ Best</th><th>+ Median</th><th>+ Worst</th>{cost_th}
        </tr></thead>
        <tbody>{table_rows}</tbody>
    </table>
"""


def _build_dealing_tab(result, spot_cost=0):
    """Build the Dealing Hits tab: floor stats, per-rank distribution, anchors."""
    summary = result["summary"]
    floor = result["floor"]
    ceiling = result["ceiling"]
    ranks = result["ranks"]
    anchors = result["anchors"]
    has_cost = spot_cost > 0
    n_trials = result["n_trials"]

    # Pool stat cards
    pool_cards = f"""
    <div class="pool-stats">
        <div class="pool-stat">
            <div class="val">{_fmt_price(summary['mean_total'])}</div>
            <div class="lbl">Total Expected Pool</div>
        </div>
        <div class="pool-stat">
            <div class="val">{_fmt_price(summary['mean_per_spot'])}</div>
            <div class="lbl">Mean per Spot</div>
        </div>
        <div class="pool-stat">
            <div class="val">{_fmt_price(summary['mean_flatness'])}</div>
            <div class="lbl">Avg Flatness (σ)</div>
        </div>"""
    if has_cost:
        clear_pct = (summary["prob_all_clear"] or 0) * 100
        runaway_pct = (summary["prob_runaway"] or 0) * 100
        clear_color = "#27ae60" if clear_pct >= 50 else "#e74c3c"
        pool_cards += f"""
        <div class="pool-stat">
            <div class="val" style="color:{clear_color}">{clear_pct:.1f}%</div>
            <div class="lbl">P(all spots ≥ buy-in)</div>
        </div>
        <div class="pool-stat">
            <div class="val">{runaway_pct:.1f}%</div>
            <div class="lbl">P(top spot ≥ 2× buy-in)</div>
        </div>"""
    pool_cards += "</div>"

    # Floor / ceiling summary
    floor_html = f"""
    <div class="dealing-floor-grid">
        <div class="dealing-stat-card">
            <div class="dealing-stat-title">Floor — worst spot per trial</div>
            <div class="dealing-stat-row">
                <div><span class="dealing-stat-lbl">P10</span>{_fmt_price(floor['p10'])}</div>
                <div><span class="dealing-stat-lbl">Median</span>{_fmt_price(floor['p50'])}</div>
                <div><span class="dealing-stat-lbl">P90</span>{_fmt_price(floor['p90'])}</div>
                <div><span class="dealing-stat-lbl">Mean</span>{_fmt_price(floor['mean'])}</div>
            </div>
        </div>
        <div class="dealing-stat-card">
            <div class="dealing-stat-title">Ceiling — best spot per trial</div>
            <div class="dealing-stat-row">
                <div><span class="dealing-stat-lbl">P10</span>{_fmt_price(ceiling['p10'])}</div>
                <div><span class="dealing-stat-lbl">Median</span>{_fmt_price(ceiling['p50'])}</div>
                <div><span class="dealing-stat-lbl">P90</span>{_fmt_price(ceiling['p90'])}</div>
                <div><span class="dealing-stat-lbl">Mean</span>{_fmt_price(ceiling['mean'])}</div>
            </div>
        </div>
    </div>
    """

    # Per-rank distribution table — bar from P10 → P90 with median marker
    max_p90 = max((r["p90"] for r in ranks), default=0)
    cost_th = '<th>P(≥ buy-in)</th>' if has_cost else ""
    rank_rows = ""
    for r in ranks:
        rank_cls = f"rank-{r['rank']}" if r["rank"] <= 3 else ""
        # Bar visualization: span from P10 to P90, median marker
        if max_p90 > 0:
            left_pct = (r["p10"] / max_p90 * 100)
            right_pct = (r["p90"] / max_p90 * 100)
            mid_pct = (r["p50"] / max_p90 * 100)
            width_pct = max(right_pct - left_pct, 0.5)
        else:
            left_pct = right_pct = mid_pct = 0
            width_pct = 0
        bar_html = (
            f'<div class="rank-bar">'
            f'<div class="rank-bar-range" style="left:{left_pct:.1f}%;width:{width_pct:.1f}%"></div>'
            f'<div class="rank-bar-median" style="left:{mid_pct:.1f}%"></div>'
            f'</div>'
        )

        cost_td = ""
        if has_cost and r["prob_clear"] is not None:
            pc = r["prob_clear"] * 100
            cls = "profit" if pc >= 50 else "loss"
            cost_td = f'<td class="cost-cell"><div class="cost-diff {cls}">{pc:.1f}%</div></td>'

        rank_rows += f"""
        <tr class="{rank_cls}">
            <td class="rank-cell">{r['rank']}</td>
            <td class="dealing-mean-cell">{_fmt_price(r['mean'])}</td>
            <td class="dealing-bar-cell">
                {bar_html}
                <div class="dealing-bar-labels">
                    <span>P10 {_fmt_price(r['p10'])}</span>
                    <span>Med {_fmt_price(r['p50'])}</span>
                    <span>P90 {_fmt_price(r['p90'])}</span>
                </div>
            </td>
            {cost_td}
        </tr>"""

    # Anchor cards
    anchor_rows = ""
    for i, hit in enumerate(anchors[:12], 1):
        ev = hit["_price"] * hit["_expected_pulls"]
        rank_cls = f"rank-{i}" if i <= 3 else ""
        anchor_rows += f"""
        <tr class="{rank_cls}">
            <td class="rank-cell">{i}</td>
            <td>{_card_hover_span(hit, show_ev=False)}</td>
            <td>{_fmt_price(hit['_price'])}</td>
            <td>{hit['_expected_pulls']:.3f}</td>
            <td>{_fmt_price(ev)}</td>
        </tr>"""

    buy_in_marker = ""
    if has_cost:
        # Vertical reference line at buy-in (for context on per-rank bars)
        if max_p90 > 0:
            marker_pct = min(100, spot_cost / max_p90 * 100)
            buy_in_marker = (
                f'<div class="dealing-buyin-note">'
                f'Vertical bars on the chart represent the P10→P90 range; '
                f'the dot is the median for that rank. Buy-in: {_fmt_price(spot_cost)}.'
                f'</div>'
            )

    return f"""
<div class="tab-content" id="dealing-tab">
    <div class="section-title">Dealing Hits — Simulated Outcome</div>
    <div class="section-subtitle">
        10-spot break with greedy load-balancing distribution.
        {n_trials:,} Monte Carlo trials. Each spot has identical expected value;
        the interesting question is how flat the floor lands.
    </div>
    {pool_cards}

    <div class="section-title" style="margin-top:28px">Floor & Ceiling</div>
    <div class="section-subtitle">Min and max spot value across each trial — wider spread means more swingy outcomes</div>
    {floor_html}

    <div class="section-title" style="margin-top:28px">Per-Rank Distribution</div>
    <div class="section-subtitle">Spots ranked best (1) to worst (10) within each trial. Range bars show P10 → P90, dot marks the median.</div>
    {buy_in_marker}
    <table class="rankings dealing-table">
        <thead><tr>
            <th>Rank</th><th>Mean</th><th>Distribution (P10 → P90, median dot)</th>{cost_th}
        </tr></thead>
        <tbody>{rank_rows}</tbody>
    </table>

    <div class="section-title" style="margin-top:36px">Top Anchor Cards</div>
    <div class="section-subtitle">Cards most likely to anchor a spot — ranked by expected EV contribution (price × expected pulls across the break)</div>
    <table class="rankings">
        <thead><tr>
            <th>#</th><th>Card</th><th>Price</th><th>E[pulls]</th><th>Expected EV</th>
        </tr></thead>
        <tbody>{anchor_rows}</tbody>
    </table>
</div>
"""


def _build_footer():
    return """
<div class="report-footer">
    Data sourced from <a href="https://scryfall.com" target="_blank">Scryfall</a> ·
    Prices reflect current market data · MTG Break Analyzer
</div>
<div id="cardPreview"><img id="previewImg" src="" alt=""></div>
"""


def _build_scripts():
    return """
<script>
// Tab switching
document.querySelectorAll('.tab').forEach(tab => {
    tab.addEventListener('click', () => {
        document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
        document.querySelectorAll('.tab-content').forEach(c => c.classList.remove('active'));
        tab.classList.add('active');
        document.getElementById(tab.dataset.tab).classList.add('active');
    });
});

// Card hover preview
const preview = document.getElementById('cardPreview');
const previewImg = document.getElementById('previewImg');
let previewTimeout;

document.querySelectorAll('.card-hover').forEach(el => {
    el.addEventListener('mouseenter', e => {
        const img = el.dataset.img;
        if (!img) return;
        clearTimeout(previewTimeout);
        previewImg.src = img;
        preview.style.display = 'block';
        positionPreview(e);
    });
    el.addEventListener('mousemove', e => positionPreview(e));
    el.addEventListener('mouseleave', () => {
        clearTimeout(previewTimeout);
        previewTimeout = setTimeout(() => {
            preview.style.display = 'none';
            previewImg.src = '';
        }, 100);
    });
});

function positionPreview(e) {
    const pad = 16;
    const pw = 250;
    const ph = 350;
    let x = e.clientX + pad;
    let y = e.clientY - ph / 2;
    if (x + pw > window.innerWidth) x = e.clientX - pw - pad;
    if (y < pad) y = pad;
    if (y + ph > window.innerHeight) y = window.innerHeight - ph - pad;
    preview.style.left = x + 'px';
    preview.style.top = y + 'px';
}
</script>
"""


def _hex_to_rgb(hex_color):
    """Convert '#rrggbb' to 'r,g,b'."""
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return f"{int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)}"
