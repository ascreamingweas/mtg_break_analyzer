"""
FastAPI web app for the MTG Break Analyzer.
Accepts break compositions and returns rich HTML analysis reports.
"""

import asyncio
import json
import uuid
from threading import Thread

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from scryfall import (
    fetch_sets,
    fetch_cards_for_set,
    get_sets_for_dropdown,
    get_set_info,
    get_set_sync_status,
    clear_set_cache,
)
from analysis import analyze_digit_break, analyze_hybrid_break, analyze_dealing_break
from report import generate_report_html

app = FastAPI(title="MTG Break Analyzer")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["POST", "GET"],
    allow_headers=["*"],
)

# In-memory job store
_jobs: dict[str, dict] = {}


class CompositionEntry(BaseModel):
    set_code: str
    count: int
    product_type: str
    pack_price: float = 0.0  # user-supplied price per pack
    price_is_default: bool = True


class AnalyzeRequest(BaseModel):
    composition: list[CompositionEntry]
    spot_cost: float = 0.0  # what the user paid for their spot


# ---------------------------------------------------------------------------
# API Endpoints
# ---------------------------------------------------------------------------

@app.on_event("startup")
def startup_sync_sets():
    """Pre-fetch Scryfall set data on startup."""
    fetch_sets()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/sets")
def api_sets():
    """Return sets suitable for break analysis, sorted by release date DESC."""
    return get_sets_for_dropdown()


@app.get("/api/sets/status")
def api_sets_status():
    return get_set_sync_status()


@app.post("/api/sets/refresh")
def api_sets_refresh():
    clear_set_cache()
    fetch_sets()
    return get_set_sync_status()


@app.post("/api/analyze")
async def api_analyze(req: AnalyzeRequest):
    """Start a break analysis job. Returns a job_id for SSE progress tracking."""
    if not req.composition:
        raise HTTPException(status_code=400, detail="Composition cannot be empty.")
    if len(req.composition) > 20:
        raise HTTPException(status_code=400, detail="Too many entries (max 20).")

    # Validate set codes
    sets = fetch_sets()
    composition = []
    pack_prices = {}  # set_code -> price per pack
    price_defaults = {}  # set_code -> bool (True = default pricing)
    for entry in req.composition:
        code = entry.set_code.lower().strip()
        if code not in sets:
            raise HTTPException(status_code=400, detail=f"Unknown set code: {entry.set_code}")
        if entry.count < 1 or entry.count > 99:
            raise HTTPException(status_code=400, detail=f"Invalid count for {entry.set_code}: {entry.count}")
        composition.append((entry.count, code, entry.product_type.lower()))
        if entry.pack_price > 0:
            pack_prices[code] = entry.pack_price
        price_defaults[code] = entry.price_is_default

    spot_cost = req.spot_cost
    total_break_cost = sum(
        entry.count * entry.pack_price
        for entry in req.composition
        if entry.pack_price > 0
    )

    job_id = uuid.uuid4().hex[:12]
    _jobs[job_id] = {
        "status": "processing",
        "composition": composition,
        "pack_prices": pack_prices,
        "price_defaults": price_defaults,
        "spot_cost": spot_cost,
        "total_break_cost": total_break_cost,
        "progress": [],
        "result_html": None,
        "error": None,
    }

    def _process():
        job = _jobs[job_id]
        try:
            # Phase 1: Pre-fetch all unique sets (the slow part)
            unique_sets = list(dict.fromkeys(sc for _, sc, _ in composition))
            for i, set_code in enumerate(unique_sets):
                info = get_set_info(set_code) or {}
                set_name = info.get("name", set_code.upper())

                def on_page(msg, _sc=set_code, _sn=set_name, _i=i):
                    job["progress"].append({
                        "phase": "fetch",
                        "set_index": _i,
                        "sets_total": len(unique_sets),
                        "set_code": _sc,
                        "set_name": _sn,
                        "message": msg,
                    })

                fetch_cards_for_set(set_code, on_progress=on_page)

            # Phase 2: Run analysis (fast — data is cached)
            job["progress"].append({"phase": "analyze", "message": "Running digit break analysis..."})
            digit_result = analyze_digit_break(composition)

            job["progress"].append({"phase": "analyze", "message": "Running hybrid break analysis..."})
            hybrid_result = analyze_hybrid_break(composition)

            job["progress"].append({"phase": "analyze", "message": "Running dealing-hits simulation..."})
            dealing_result = analyze_dealing_break(
                composition, spot_cost=job["spot_cost"], n_trials=10_000,
            )

            # Phase 3: Generate report
            job["progress"].append({"phase": "generate", "message": "Generating report..."})
            html = generate_report_html(
                digit_result, hybrid_result, composition,
                spot_cost=job["spot_cost"],
                total_break_cost=job["total_break_cost"],
                pack_prices=job["pack_prices"],
                price_defaults=job["price_defaults"],
                dealing_result=dealing_result,
            )

            job["result_html"] = html
            job["status"] = "complete"
        except Exception as e:
            job["error"] = str(e)
            job["status"] = "error"

    Thread(target=_process, daemon=True).start()

    return {"job_id": job_id, "sets": len(set(sc for _, sc, _ in composition))}


@app.get("/api/analyze/{job_id}/progress")
async def api_analyze_progress(job_id: str, request: Request):
    """Stream analysis progress via Server-Sent Events."""
    if job_id not in _jobs:
        raise HTTPException(status_code=404, detail="Job not found.")

    async def event_stream():
        job = _jobs[job_id]
        sent = 0
        while True:
            if await request.is_disconnected():
                break
            while sent < len(job["progress"]):
                evt = job["progress"][sent]
                yield f"event: progress\ndata: {json.dumps(evt)}\n\n"
                sent += 1
            if job["status"] == "complete":
                yield f"event: complete\ndata: {json.dumps({'html': job['result_html']})}\n\n"
                del _jobs[job_id]
                break
            elif job["status"] == "error":
                yield f"event: error_event\ndata: {json.dumps({'detail': job['error']})}\n\n"
                del _jobs[job_id]
                break
            await asyncio.sleep(0.2)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Standalone UI
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index():
    return _STANDALONE_HTML


_STANDALONE_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>MTG Break Analyzer</title>
<style>
* { box-sizing: border-box; }
body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    margin: 0; padding: 40px;
    background: #0f0f1a; color: #e0e0e0;
    display: flex; flex-direction: column; align-items: center;
}
h1 { font-size: 1.6em; margin-bottom: 4px; color: #fff; }
.subtitle { color: #888; font-size: 0.85em; margin-bottom: 28px; }

/* Composition builder */
.builder {
    max-width: 640px; width: 100%;
    background: #1a1a2e;
    border-radius: 12px;
    padding: 24px;
    border: 1px solid #2a2a4a;
}
.builder-title {
    font-weight: 700; font-size: 1em; color: #ccc;
    margin-bottom: 16px;
    display: flex; justify-content: space-between; align-items: center;
}

/* Recent sets */
.recent-bar {
    display: flex; flex-wrap: wrap; gap: 6px;
    margin-bottom: 16px;
}
.recent-bar:empty { display: none; }
.recent-chip {
    display: flex; align-items: center; gap: 5px;
    background: rgba(108,99,255,0.1);
    border: 1px solid rgba(108,99,255,0.2);
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 0.78em;
    color: #aaa;
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s;
}
.recent-chip:hover {
    background: rgba(108,99,255,0.2);
    border-color: rgba(108,99,255,0.4);
    color: #ccc;
}
.recent-chip img { width: 14px; height: 14px; filter: brightness(0) invert(0.7); }

/* Set entries */
.entries { display: flex; flex-direction: column; gap: 10px; }
.entry {
    display: flex; gap: 8px; align-items: flex-start;
    background: rgba(255,255,255,0.02);
    border-radius: 8px;
    padding: 10px;
    border: 1px solid #2a2a4a;
}

/* Searchable set dropdown */
.set-select-wrap {
    flex: 1;
    position: relative;
}
.set-search {
    width: 100%;
    padding: 8px 12px;
    background: #16213e;
    border: 1px solid #2a2a4a;
    border-radius: 6px;
    color: #e0e0e0;
    font-size: 0.9em;
    outline: none;
    transition: border-color 0.2s;
}
.set-search:focus { border-color: #6c63ff; }
.set-search::placeholder { color: #555; }
.set-dropdown {
    display: none;
    position: absolute;
    top: 100%;
    left: 0; right: 0;
    background: #16213e;
    border: 1px solid #2a2a4a;
    border-top: none;
    border-radius: 0 0 8px 8px;
    max-height: 240px;
    overflow-y: auto;
    z-index: 100;
    box-shadow: 0 8px 24px rgba(0,0,0,0.4);
}
.set-dropdown.open { display: block; }
.set-option {
    display: flex; align-items: center; gap: 8px;
    padding: 8px 12px;
    cursor: pointer;
    transition: background 0.1s;
    font-size: 0.85em;
}
.set-option:hover, .set-option.highlight { background: rgba(108,99,255,0.15); }
.set-option img { width: 18px; height: 18px; filter: brightness(0) invert(0.7); flex-shrink: 0; }
.set-option .name { color: #ccc; flex: 1; }
.set-option .code { color: #666; font-size: 0.85em; }
.set-option .year { color: #555; font-size: 0.8em; }

/* Count picker */
.count-picker {
    display: flex; align-items: center; gap: 0;
    background: #16213e;
    border: 1px solid #2a2a4a;
    border-radius: 6px;
    overflow: hidden;
}
.count-btn {
    width: 30px; height: 36px;
    background: none; border: none;
    color: #888; font-size: 1.1em;
    cursor: pointer;
    display: flex; align-items: center; justify-content: center;
    transition: background 0.15s, color 0.15s;
}
.count-btn:hover { background: rgba(108,99,255,0.2); color: #ccc; }
.count-val {
    width: 36px; text-align: center;
    font-weight: 700; font-size: 0.95em;
    color: #e0e0e0;
    background: none; border: none;
    border-left: 1px solid #2a2a4a;
    border-right: 1px solid #2a2a4a;
    padding: 0;
    -moz-appearance: textfield;
}
.count-val::-webkit-outer-spin-button,
.count-val::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }

/* Product type select */
.type-select {
    padding: 8px 10px;
    background: #16213e;
    border: 1px solid #2a2a4a;
    border-radius: 6px;
    color: #e0e0e0;
    font-size: 0.85em;
    cursor: pointer;
    outline: none;
}
.type-select:focus { border-color: #6c63ff; }

/* Pack price input */
.price-input {
    width: 72px;
    padding: 8px 8px 8px 18px;
    background: #16213e;
    border: 1px solid #2a2a4a;
    border-radius: 6px;
    color: #e0e0e0;
    font-size: 0.85em;
    outline: none;
    -moz-appearance: textfield;
    position: relative;
}
.price-input:focus { border-color: #6c63ff; }
.price-input::-webkit-outer-spin-button,
.price-input::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }
.price-wrap {
    position: relative;
    display: flex;
    align-items: center;
}
.price-wrap::before {
    content: '$';
    position: absolute;
    left: 8px;
    color: #666;
    font-size: 0.85em;
    z-index: 1;
    pointer-events: none;
}

/* Spot cost section */
.spot-cost-section {
    max-width: 640px; width: 100%;
    margin-top: 16px;
    display: flex; align-items: center; gap: 12px;
    justify-content: center;
}
.spot-cost-label {
    font-size: 0.9em; color: #aaa;
}
.spot-cost-wrap {
    position: relative; display: flex; align-items: center;
}
.spot-cost-wrap::before {
    content: '$';
    position: absolute;
    left: 12px;
    color: #888;
    font-size: 0.95em;
    z-index: 1;
    pointer-events: none;
}
.spot-cost-input {
    width: 100px;
    padding: 10px 12px 10px 24px;
    background: #1a1a2e;
    border: 1px solid #2a2a4a;
    border-radius: 8px;
    color: #e0e0e0;
    font-size: 1em;
    font-weight: 600;
    outline: none;
    -moz-appearance: textfield;
}
.spot-cost-input:focus { border-color: #6c63ff; }
.spot-cost-input::-webkit-outer-spin-button,
.spot-cost-input::-webkit-inner-spin-button { -webkit-appearance: none; margin: 0; }

/* Remove button */
.remove-btn {
    width: 30px; height: 36px;
    background: none; border: none;
    color: #555; font-size: 1.1em;
    cursor: pointer;
    border-radius: 6px;
    display: flex; align-items: center; justify-content: center;
    transition: background 0.15s, color 0.15s;
}
.remove-btn:hover { background: rgba(231,76,60,0.15); color: #e74c3c; }

/* Add button */
.add-btn {
    margin-top: 10px;
    padding: 8px 16px;
    background: rgba(108,99,255,0.1);
    border: 1px dashed rgba(108,99,255,0.3);
    border-radius: 8px;
    color: #6c63ff;
    font-size: 0.85em;
    cursor: pointer;
    text-align: center;
    transition: background 0.15s, border-color 0.15s;
    width: 100%;
}
.add-btn:hover {
    background: rgba(108,99,255,0.2);
    border-color: rgba(108,99,255,0.5);
}

/* Submit */
.submit-btn {
    display: block;
    margin: 20px auto 0;
    padding: 12px 40px;
    background: #6c63ff;
    color: #fff;
    border: none;
    border-radius: 8px;
    font-size: 1em;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.2s, transform 0.1s;
}
.submit-btn:hover { background: #5a52d5; }
.submit-btn:active { transform: scale(0.98); }
.submit-btn:disabled { background: #333; cursor: not-allowed; color: #666; }

/* Progress */
.processing { display: none; max-width: 640px; width: 100%; margin-top: 20px; }
.processing.active { display: block; }
.proc-bar-wrap {
    background: #16213e; border-radius: 6px; height: 28px;
    overflow: hidden; position: relative;
}
.proc-bar-fill {
    background: linear-gradient(90deg, #6c63ff, #48c6ef);
    height: 100%; width: 0%; transition: width 0.4s;
    border-radius: 6px;
}
.proc-bar-text {
    position: absolute; top: 0; left: 0; right: 0; bottom: 0;
    display: flex; align-items: center; justify-content: center;
    font-size: 0.82em; color: #fff; font-weight: 600;
}
.proc-detail {
    margin-top: 8px; font-size: 0.82em; color: #666;
    text-align: center;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}

/* Status */
.status { margin-top: 16px; color: #888; text-align: center; min-height: 1.5em; }
.status.error { color: #e74c3c; }
.status.success { color: #2ecc71; }

/* Set sync status */
.set-status {
    margin-top: 30px; padding: 14px 20px;
    background: #1a1a2e; border-radius: 8px;
    max-width: 640px; width: 100%;
    font-size: 0.85em; color: #888;
    border: 1px solid #2a2a4a;
}
.set-status-header {
    display: flex; justify-content: space-between; align-items: center;
}
.dot {
    display: inline-block; width: 8px; height: 8px;
    border-radius: 50%; margin-right: 8px;
}
.dot.ok { background: #2ecc71; }
.dot.err { background: #e74c3c; }
.refresh-btn {
    padding: 5px 12px;
    background: #2a2a4a;
    border: none; border-radius: 6px;
    color: #aaa; font-size: 0.85em;
    cursor: pointer;
    transition: background 0.15s;
}
.refresh-btn:hover { background: #3a3a5a; color: #ccc; }
.latest-sets { margin-top: 10px; padding-top: 10px; border-top: 1px solid #2a2a4a; }
.latest-sets .label { color: #666; margin-bottom: 6px; font-size: 0.9em; }
.latest-sets ul { list-style: none; margin: 0; padding: 0; }
.latest-sets li {
    padding: 3px 0; display: flex; justify-content: space-between;
}
.latest-sets .sn { color: #aaa; }
.latest-sets .sd { color: #555; font-size: 0.9em; }

/* Responsive */
@media (max-width: 640px) {
    body { padding: 16px; }
    .entry { flex-wrap: wrap; }
    .set-select-wrap { min-width: 100%; }
}
</style>
</head>
<body>

<h1>MTG Break Analyzer</h1>
<p class="subtitle">Evaluate digit &amp; hybrid break spots using live Scryfall pricing</p>

<div class="builder">
    <div class="builder-title">
        <span>Break Composition</span>
        <span style="font-size:0.75em;color:#555">Add sets to analyze</span>
    </div>
    <div class="recent-bar" id="recentBar"></div>
    <div class="entries" id="entries"></div>
    <div class="add-btn" id="addBtn">+ Add Set</div>
</div>

<div class="spot-cost-section">
    <span class="spot-cost-label">Digit spot cost:</span>
    <div class="spot-cost-wrap">
        <input type="number" class="spot-cost-input" id="spotCostInput" placeholder="0.00" min="0" step="0.01">
    </div>
    <span class="spot-cost-label" style="color:#555">(optional — enables EV comparison)</span>
    <div style="font-size:0.78em;color:#666;margin-top:6px;line-height:1.4">
        Enter the cost per digit spot (1/10 of the break). Color break spots are automatically calculated at 2× this price (1/5 of the break).
    </div>
</div>

<button class="submit-btn" id="submitBtn" disabled>Analyze Break</button>

<div class="processing" id="processing">
    <div class="proc-bar-wrap">
        <div class="proc-bar-fill" id="procFill"></div>
        <div class="proc-bar-text" id="procText">Starting...</div>
    </div>
    <div class="proc-detail" id="procDetail"></div>
</div>

<div class="status" id="status"></div>

<div class="set-status" id="setStatus">
    <div class="set-status-header">
        <span id="setInfo">Loading set data...</span>
        <button class="refresh-btn" id="refreshBtn">Refresh Sets</button>
    </div>
    <div class="latest-sets" id="latestSets" style="display:none">
        <div class="label">Latest sets:</div>
        <ul id="latestSetsList"></ul>
    </div>
</div>

<script>
const API_URL = '';  // relative for standalone

let allSets = [];       // [{code, name, released_at, icon_svg_uri, set_type, card_count}]
let entries = [];        // [{id, set_code, set_name, set_icon, count, product_type}]
let entryCounter = 0;

const entriesEl = document.getElementById('entries');
const submitBtn = document.getElementById('submitBtn');
const statusEl = document.getElementById('status');
const processing = document.getElementById('processing');
const procFill = document.getElementById('procFill');
const procText = document.getElementById('procText');
const procDetail = document.getElementById('procDetail');
const recentBar = document.getElementById('recentBar');

// ---------------------------------------------------------------------------
// Load sets from API
// ---------------------------------------------------------------------------
async function loadSets() {
    try {
        const res = await fetch(API_URL + '/api/sets');
        allSets = await res.json();
        // Enable UI once sets are loaded
        addEntry();
        updateSubmitState();
    } catch(e) {
        statusEl.textContent = 'Failed to load set data from API.';
        statusEl.className = 'status error';
    }
}

// ---------------------------------------------------------------------------
// Recent sets (localStorage)
// ---------------------------------------------------------------------------
const RECENT_KEY = 'mtg_break_recent_sets';
function getRecentSets() {
    try {
        return JSON.parse(localStorage.getItem(RECENT_KEY) || '[]');
    } catch { return []; }
}
function saveRecentSets(sets) {
    localStorage.setItem(RECENT_KEY, JSON.stringify(sets.slice(0, 5)));
}
function trackSetUsage(code) {
    const s = allSets.find(x => x.code === code);
    if (!s) return;
    let recent = getRecentSets();
    recent = recent.filter(r => r.code !== code);
    recent.unshift({ code: s.code, name: s.name, icon: s.icon_svg_uri });
    saveRecentSets(recent);
}
function renderRecentBar() {
    const recent = getRecentSets();
    recentBar.innerHTML = '';
    if (!recent.length) return;
    recent.forEach(r => {
        const chip = document.createElement('div');
        chip.className = 'recent-chip';
        const icon = r.icon ? `<img src="${r.icon}" alt="">` : '';
        chip.innerHTML = `${icon}<span>${r.name}</span>`;
        chip.addEventListener('click', () => addEntry(r.code));
        recentBar.appendChild(chip);
    });
}

// ---------------------------------------------------------------------------
// Default pack pricing
// ---------------------------------------------------------------------------
const BASE_PACK_PRICES = { collector: 50, play: 6, set: 10, draft: 5 };

function getDefaultPackPrice(setData, productType) {
    const base = BASE_PACK_PRICES[productType] || 5;
    if (!setData) return base;
    const name = (setData.name || '').toLowerCase();
    const stype = setData.set_type || '';

    // Masters sets are premium priced across all product types
    if (stype === 'masters' || name.includes('masters')) return 100;

    // Specific IP crossover sets — collector packs are extra premium
    if (productType === 'collector') {
        if (name.includes('fallout') || name.includes('final fantasy')) return 120;
    }

    return base;
}

function applyDefaultPrice(entry) {
    const s = allSets.find(x => x.code === entry.set_code);
    entry.pack_price = getDefaultPackPrice(s || null, entry.product_type);
}

// ---------------------------------------------------------------------------
// Entry management
// ---------------------------------------------------------------------------
function addEntry(presetCode) {
    const id = ++entryCounter;
    const entry = { id, set_code: presetCode || '', set_name: '', set_icon: '', count: 1, product_type: 'collector', pack_price: 0 };

    if (presetCode) {
        const s = allSets.find(x => x.code === presetCode);
        if (s) {
            entry.set_name = s.name;
            entry.set_icon = s.icon_svg_uri;
        }
        applyDefaultPrice(entry);
    }

    entries.push(entry);
    renderEntries();
    updateSubmitState();

    // Focus the search input if no preset
    if (!presetCode) {
        const input = document.querySelector(`[data-entry-id="${id}"] .set-search`);
        if (input) input.focus();
    }
}

function removeEntry(id) {
    entries = entries.filter(e => e.id !== id);
    renderEntries();
    updateSubmitState();
}

function updateSubmitState() {
    const valid = entries.length > 0 && entries.every(e => e.set_code);
    submitBtn.disabled = !valid;
}

function renderEntries() {
    entriesEl.innerHTML = '';
    entries.forEach(entry => {
        const div = document.createElement('div');
        div.className = 'entry';
        div.dataset.entryId = entry.id;

        // Set selector
        const setWrap = document.createElement('div');
        setWrap.className = 'set-select-wrap';
        const searchInput = document.createElement('input');
        searchInput.type = 'text';
        searchInput.className = 'set-search';
        searchInput.placeholder = 'Search for a set...';
        searchInput.value = entry.set_code ? `${entry.set_name} (${entry.set_code.toUpperCase()})` : '';
        const dropdown = document.createElement('div');
        dropdown.className = 'set-dropdown';
        setWrap.appendChild(searchInput);
        setWrap.appendChild(dropdown);

        setupSetSearch(searchInput, dropdown, entry);

        // Count picker
        const countPicker = document.createElement('div');
        countPicker.className = 'count-picker';
        const minusBtn = document.createElement('button');
        minusBtn.className = 'count-btn';
        minusBtn.textContent = '−';
        minusBtn.type = 'button';
        const countInput = document.createElement('input');
        countInput.type = 'number';
        countInput.className = 'count-val';
        countInput.value = entry.count;
        countInput.min = 1;
        countInput.max = 99;
        const plusBtn = document.createElement('button');
        plusBtn.className = 'count-btn';
        plusBtn.textContent = '+';
        plusBtn.type = 'button';
        countPicker.appendChild(minusBtn);
        countPicker.appendChild(countInput);
        countPicker.appendChild(plusBtn);

        minusBtn.addEventListener('click', () => {
            entry.count = Math.max(1, entry.count - 1);
            countInput.value = entry.count;
        });
        plusBtn.addEventListener('click', () => {
            entry.count = Math.min(99, entry.count + 1);
            countInput.value = entry.count;
        });
        countInput.addEventListener('change', () => {
            entry.count = Math.max(1, Math.min(99, parseInt(countInput.value) || 1));
            countInput.value = entry.count;
        });

        // Product type
        const typeSelect = document.createElement('select');
        typeSelect.className = 'type-select';
        ['collector', 'play', 'set', 'draft'].forEach(t => {
            const opt = document.createElement('option');
            opt.value = t;
            opt.textContent = t.charAt(0).toUpperCase() + t.slice(1);
            if (t === entry.product_type) opt.selected = true;
            typeSelect.appendChild(opt);
        });
        typeSelect.addEventListener('change', () => {
            entry.product_type = typeSelect.value;
            if (!entry._priceEdited) {
                applyDefaultPrice(entry);
                renderEntries();
            }
        });

        // Pack price input
        const priceWrap = document.createElement('div');
        priceWrap.className = 'price-wrap';
        const priceInput = document.createElement('input');
        priceInput.type = 'number';
        priceInput.className = 'price-input';
        priceInput.placeholder = '0.00';
        priceInput.min = '0';
        priceInput.step = '0.01';
        priceInput.value = entry.pack_price || '';
        priceInput.title = 'Price per pack';
        priceInput.addEventListener('change', () => {
            entry.pack_price = parseFloat(priceInput.value) || 0;
            entry._priceEdited = true;
        });
        priceWrap.appendChild(priceInput);

        // Remove button
        const removeBtn = document.createElement('button');
        removeBtn.className = 'remove-btn';
        removeBtn.type = 'button';
        removeBtn.innerHTML = '&times;';
        removeBtn.addEventListener('click', () => removeEntry(entry.id));

        div.appendChild(setWrap);
        div.appendChild(countPicker);
        div.appendChild(typeSelect);
        div.appendChild(priceWrap);
        div.appendChild(removeBtn);
        entriesEl.appendChild(div);
    });
}

// ---------------------------------------------------------------------------
// Searchable set dropdown
// ---------------------------------------------------------------------------
function setupSetSearch(input, dropdown, entry) {
    let highlightIdx = -1;
    let filtered = [];

    function renderDropdown(query) {
        const q = query.toLowerCase().trim();
        filtered = q
            ? allSets.filter(s =>
                s.name.toLowerCase().includes(q) ||
                s.code.toLowerCase().includes(q)
              ).slice(0, 40)
            : allSets.slice(0, 40);
        highlightIdx = -1;

        dropdown.innerHTML = '';
        if (!filtered.length) {
            dropdown.innerHTML = '<div style="padding:10px 12px;color:#555;font-size:0.85em">No sets found</div>';
            dropdown.classList.add('open');
            return;
        }
        filtered.forEach((s, i) => {
            const opt = document.createElement('div');
            opt.className = 'set-option';
            const icon = s.icon_svg_uri ? `<img src="${s.icon_svg_uri}" alt="">` : '';
            const year = s.released_at ? s.released_at.substring(0, 4) : '';
            opt.innerHTML = `${icon}<span class="name">${esc(s.name)}</span><span class="code">${s.code.toUpperCase()}</span><span class="year">${year}</span>`;
            opt.addEventListener('mousedown', e => {
                e.preventDefault();
                selectSet(s, input, dropdown, entry);
            });
            dropdown.appendChild(opt);
        });
        dropdown.classList.add('open');
    }

    input.addEventListener('focus', () => {
        // If already selected, show all sets; if typing, filter
        if (entry.set_code) input.select();
        renderDropdown(entry.set_code ? '' : input.value);
    });

    input.addEventListener('input', () => {
        entry.set_code = '';
        entry.set_name = '';
        entry.set_icon = '';
        updateSubmitState();
        renderDropdown(input.value);
    });

    input.addEventListener('keydown', e => {
        const opts = dropdown.querySelectorAll('.set-option');
        if (e.key === 'ArrowDown') {
            e.preventDefault();
            highlightIdx = Math.min(highlightIdx + 1, opts.length - 1);
            opts.forEach((o, i) => o.classList.toggle('highlight', i === highlightIdx));
            if (opts[highlightIdx]) opts[highlightIdx].scrollIntoView({ block: 'nearest' });
        } else if (e.key === 'ArrowUp') {
            e.preventDefault();
            highlightIdx = Math.max(highlightIdx - 1, 0);
            opts.forEach((o, i) => o.classList.toggle('highlight', i === highlightIdx));
            if (opts[highlightIdx]) opts[highlightIdx].scrollIntoView({ block: 'nearest' });
        } else if (e.key === 'Enter') {
            e.preventDefault();
            if (highlightIdx >= 0 && filtered[highlightIdx]) {
                selectSet(filtered[highlightIdx], input, dropdown, entry);
            }
        } else if (e.key === 'Escape') {
            dropdown.classList.remove('open');
            input.blur();
        }
    });

    input.addEventListener('blur', () => {
        setTimeout(() => dropdown.classList.remove('open'), 150);
    });
}

function selectSet(s, input, dropdown, entry) {
    entry.set_code = s.code;
    entry.set_name = s.name;
    entry.set_icon = s.icon_svg_uri;
    input.value = `${s.name} (${s.code.toUpperCase()})`;
    dropdown.classList.remove('open');
    applyDefaultPrice(entry);
    renderEntries();
    updateSubmitState();
}

function esc(str) {
    const d = document.createElement('div');
    d.textContent = str;
    return d.innerHTML;
}

// ---------------------------------------------------------------------------
// Add set button
// ---------------------------------------------------------------------------
document.getElementById('addBtn').addEventListener('click', () => addEntry());

// ---------------------------------------------------------------------------
// Submit & SSE progress
// ---------------------------------------------------------------------------
submitBtn.addEventListener('click', async () => {
    const composition = entries
        .filter(e => e.set_code)
        .map(e => ({ set_code: e.set_code, count: e.count, product_type: e.product_type, pack_price: e.pack_price || 0, price_is_default: !e._priceEdited }));

    if (!composition.length) return;

    const spotCost = parseFloat(document.getElementById('spotCostInput').value) || 0;

    // Track recent sets
    composition.forEach(c => trackSetUsage(c.set_code));
    renderRecentBar();

    submitBtn.disabled = true;
    statusEl.textContent = '';
    statusEl.className = 'status';
    processing.classList.add('active');
    procFill.style.width = '0%';
    procText.textContent = 'Starting analysis...';
    procDetail.textContent = '';

    let jobId;
    try {
        const res = await fetch(API_URL + '/api/analyze', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ composition, spot_cost: spotCost }),
        });
        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || 'Request failed');
        }
        const data = await res.json();
        jobId = data.job_id;
        procText.textContent = `Fetching card data for ${data.sets} set(s)...`;
    } catch(e) {
        processing.classList.remove('active');
        statusEl.textContent = e.message;
        statusEl.className = 'status error';
        submitBtn.disabled = false;
        return;
    }

    // SSE progress
    try {
        const evtSource = new EventSource(API_URL + `/api/analyze/${jobId}/progress`);

        evtSource.addEventListener('progress', e => {
            const d = JSON.parse(e.data);
            if (d.phase === 'fetch') {
                const pct = Math.round(((d.set_index) / d.sets_total) * 80);
                procFill.style.width = pct + '%';
                procText.textContent = `Fetching ${d.set_name}...`;
                procDetail.textContent = d.message;
            } else if (d.phase === 'analyze') {
                procFill.style.width = '85%';
                procText.textContent = d.message;
                procDetail.textContent = '';
            } else if (d.phase === 'generate') {
                procFill.style.width = '95%';
                procText.textContent = d.message;
            }
        });

        evtSource.addEventListener('complete', e => {
            evtSource.close();
            const d = JSON.parse(e.data);
            procFill.style.width = '100%';
            procText.textContent = 'Done!';
            procDetail.textContent = 'Opening report...';

            const blob = new Blob([d.html], { type: 'text/html' });
            window.open(URL.createObjectURL(blob), '_blank');

            setTimeout(() => {
                processing.classList.remove('active');
                statusEl.textContent = 'Report opened in a new tab.';
                statusEl.className = 'status success';
                submitBtn.disabled = false;
            }, 800);
        });

        evtSource.addEventListener('error_event', e => {
            evtSource.close();
            const d = JSON.parse(e.data);
            processing.classList.remove('active');
            statusEl.textContent = d.detail || 'Analysis failed';
            statusEl.className = 'status error';
            submitBtn.disabled = false;
        });

        evtSource.onerror = () => {
            evtSource.close();
            processing.classList.remove('active');
            statusEl.textContent = 'Connection lost during processing.';
            statusEl.className = 'status error';
            submitBtn.disabled = false;
        };
    } catch(e) {
        processing.classList.remove('active');
        statusEl.textContent = e.message;
        statusEl.className = 'status error';
        submitBtn.disabled = false;
    }
});

// ---------------------------------------------------------------------------
// Set status & refresh
// ---------------------------------------------------------------------------
async function loadSetStatus() {
    try {
        const res = await fetch(API_URL + '/api/sets/status');
        const data = await res.json();
        const dot = data.cache_populated ? 'ok' : 'err';
        document.getElementById('setInfo').innerHTML = data.cache_populated
            ? `<span class="dot ${dot}"></span>${data.sets_loaded} sets synced from Scryfall`
            : `<span class="dot ${dot}"></span>Set sync pending — click Refresh`;
        const container = document.getElementById('latestSets');
        const list = document.getElementById('latestSetsList');
        if (data.latest_sets && data.latest_sets.length) {
            list.innerHTML = data.latest_sets.map(s =>
                `<li><span class="sn">${esc(s.name)} <code style="color:#555">(${s.code})</code></span><span class="sd">${s.released_at}</span></li>`
            ).join('');
            container.style.display = 'block';
        }
    } catch {
        document.getElementById('setInfo').innerHTML = '<span class="dot err"></span>Could not reach API';
    }
}

document.getElementById('refreshBtn').addEventListener('click', async () => {
    const btn = document.getElementById('refreshBtn');
    btn.disabled = true;
    btn.textContent = 'Refreshing...';
    try {
        await fetch(API_URL + '/api/sets/refresh', { method: 'POST' });
        // Reload sets for dropdown
        const res = await fetch(API_URL + '/api/sets');
        allSets = await res.json();
        await loadSetStatus();
    } finally {
        btn.disabled = false;
        btn.textContent = 'Refresh Sets';
    }
});

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------
renderRecentBar();
loadSets();
loadSetStatus();
</script>
</body>
</html>
"""
