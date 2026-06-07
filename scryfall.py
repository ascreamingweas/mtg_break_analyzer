"""Scryfall API client with caching and rate limiting."""

import json
import time
import urllib.request
import urllib.parse
import urllib.error
import sys

BASE_URL = "https://api.scryfall.com"
USER_AGENT = "MTG-Break-Analyzer/1.0"
REQUEST_DELAY = 0.1  # 100ms between requests per Scryfall guidelines

_last_request_time = 0.0
_set_cache = {}       # set_code -> set metadata
_card_cache = {}      # set_code -> list of card dicts

# Set types relevant for break analysis
BREAK_SET_TYPES = {
    "core", "expansion", "masters", "draft_innovation",
    "funny", "box", "commander",
}


def _rate_limit():
    """Enforce minimum delay between Scryfall API requests."""
    global _last_request_time
    elapsed = time.time() - _last_request_time
    if elapsed < REQUEST_DELAY:
        time.sleep(REQUEST_DELAY - elapsed)
    _last_request_time = time.time()


def _fetch(url):
    """Make a rate-limited GET request to Scryfall."""
    _rate_limit()
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def fetch_sets():
    """Fetch and cache all Scryfall sets. Returns dict of code -> set info."""
    global _set_cache
    if _set_cache:
        return _set_cache
    data = _fetch(f"{BASE_URL}/sets")
    if data:
        for s in data.get("data", []):
            _set_cache[s["code"]] = s
    return _set_cache


def resolve_set_code(user_input):
    """Resolve user input (code or name) to a Scryfall set code.

    Tries exact code match first, then searches set names.
    """
    sets = fetch_sets()
    lower = user_input.strip().lower()

    # Exact code match
    if lower in sets:
        return lower

    # Search by name (case-insensitive substring)
    for code, s in sets.items():
        if lower == s["name"].lower():
            return code

    # Partial name match
    for code, s in sets.items():
        if lower in s["name"].lower():
            return code

    return None


def fetch_cards_for_set(set_code, on_progress=None):
    """Fetch all cards in a set with pricing data. Returns list of card dicts.

    Each card dict contains: name, collector_number, colors, type_line,
    color_identity, rarity, prices (usd, usd_foil), set code.
    """
    if set_code in _card_cache:
        return _card_cache[set_code]

    cards = []
    # Use search to get all cards in the set, ordered by collector number
    query = urllib.parse.quote(f"set:{set_code}")
    url = f"{BASE_URL}/cards/search?q={query}&order=set&unique=prints"
    page = 1

    while url:
        if on_progress:
            on_progress(f"  Fetching {set_code} page {page}...")
        data = _fetch(url)
        if not data:
            break

        for card in data.get("data", []):
            # Skip cards not in the random booster pool (box toppers, promos).
            if not card.get("booster", False):
                continue
            # Skip serialized cards even when booster:true — pull rate is
            # 1-in-thousands rather than the standard rare/mythic slot rate,
            # so the basic 1/(2R+M) model overstates them by orders of magnitude.
            if "serialized" in (card.get("promo_types") or []):
                continue

            # Use front face for DFCs
            face = card
            if "card_faces" in card and card.get("layout") in (
                "transform", "modal_dfc", "reversible_card",
            ):
                face = card["card_faces"][0]

            colors = face.get("colors", card.get("colors", []))
            type_line = face.get("type_line", card.get("type_line", ""))

            # Extract image URI (front face for DFCs)
            image_uri = ""
            if "image_uris" in card:
                image_uri = card["image_uris"].get("normal", "")
            elif "card_faces" in card and card["card_faces"]:
                face_imgs = card["card_faces"][0].get("image_uris", {})
                image_uri = face_imgs.get("normal", "")

            cards.append({
                "name": card["name"],
                "collector_number": card.get("collector_number", ""),
                "colors": colors or [],
                "type_line": type_line,
                "color_identity": card.get("color_identity", []),
                "rarity": card.get("rarity", "common"),
                "prices": card.get("prices", {}),
                "set": card.get("set", set_code),
                "set_name": card.get("set_name", ""),
                "image_uri": image_uri,
            })

        if data.get("has_more"):
            url = data.get("next_page")
            page += 1
        else:
            url = None

    _card_cache[set_code] = cards
    if on_progress:
        on_progress(f"  Fetched {len(cards)} cards from {set_code}")
    return cards


def get_card_price(card):
    """Extract the highest available USD price from card data.

    Checks usd, usd_foil, and usd_etched and returns the max.
    For total value pool analysis, each printing is a distinct collectible
    so we use its highest listed price.
    """
    prices = card.get("prices", {})
    values = []
    for key in ("usd", "usd_foil", "usd_etched"):
        val = prices.get(key)
        if val:
            try:
                values.append(float(val))
            except (ValueError, TypeError):
                pass
    return max(values) if values else 0.0


def get_card_color_group(card):
    """Classify a card into a color group for hybrid breaks.

    Returns one of: 'White', 'Blue', 'Black', 'Red', 'Green',
    'Multicolor', 'Colorless', 'Land'
    """
    type_line = card.get("type_line", "")
    colors = card.get("colors", [])

    # Basic and non-basic lands (check type first)
    if "Land" in type_line and not colors:
        return "Land"

    if len(colors) == 0:
        return "Colorless"
    if len(colors) > 1:
        return "Multicolor"

    color_map = {"W": "White", "U": "Blue", "B": "Black", "R": "Red", "G": "Green"}
    return color_map.get(colors[0], "Colorless")


def get_last_digit(collector_number):
    """Extract the last numeric digit from a collector number.

    Handles numbers like '123', '45a', '★12', etc.
    Returns int 0-9, or -1 if no digit found.
    """
    for ch in reversed(collector_number):
        if ch.isdigit():
            return int(ch)
    return -1


def get_sets_for_dropdown():
    """Return sets suitable for break analysis, sorted by release date DESC.

    Each entry: {code, name, released_at, icon_svg_uri, set_type, card_count}
    """
    sets = fetch_sets()
    filtered = []
    for code, s in sets.items():
        if (s.get("set_type") in BREAK_SET_TYPES
                and s.get("card_count", 0) > 0
                and not s.get("digital", False)):
            filtered.append({
                "code": code,
                "name": s["name"],
                "released_at": s.get("released_at", ""),
                "icon_svg_uri": s.get("icon_svg_uri", ""),
                "set_type": s.get("set_type", ""),
                "card_count": s.get("card_count", 0),
            })
    filtered.sort(key=lambda x: x["released_at"], reverse=True)
    return filtered


def get_set_info(set_code):
    """Return metadata for a single set, or None."""
    sets = fetch_sets()
    return sets.get(set_code)


def clear_set_cache():
    """Clear the set metadata cache (does not clear card cache)."""
    global _set_cache
    _set_cache = {}


def get_set_sync_status():
    """Return diagnostic info about the set cache."""
    sets = fetch_sets()
    sorted_sets = sorted(sets.values(), key=lambda s: s.get("released_at", ""), reverse=True)
    latest = [
        {"name": s["name"], "code": s["code"], "released_at": s.get("released_at", "")}
        for s in sorted_sets[:8]
        if s.get("set_type") in BREAK_SET_TYPES
    ][:5]
    return {
        "sets_loaded": len(sets),
        "cache_populated": len(sets) > 0,
        "latest_sets": latest,
    }
