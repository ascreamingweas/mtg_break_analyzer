"""Break analysis engine for digit and hybrid (color) breaks.

EV is calculated by weighting each rare/mythic card by its pull probability:
  - Specific rare:  EV += price × N_packs × rare_mythic_slots × 2 / (2R + M)
  - Specific mythic: EV += price × N_packs × rare_mythic_slots × 1 / (2R + M)
where R = total rares in set, M = total mythics, and rare_mythic_slots is the
average number of rare/mythic slots per pack for the given product type.

Commons and uncommons are excluded — bulk of break value comes from rares/mythics.
"""

from collections import defaultdict
from scryfall import (
    fetch_cards_for_set,
    get_card_price,
    get_card_color_group,
    get_last_digit,
)

# Colors that get distributed by digit in a hybrid break
HYBRID_DIGIT_GROUPS = {"Multicolor", "Colorless", "Land"}
MONO_COLORS = ["White", "Blue", "Black", "Red", "Green"]

# Average rare/mythic slots per pack by product type.
# These represent the expected number of rare-or-mythic cards per pack.
RARE_MYTHIC_SLOTS = {
    "collector": 5.5,   # typically 5-6 rare/mythic slots
    "set":       2.5,   # 1-4 rare/mythics (wildcard upgrades)
    "play":      1.5,   # 1 guaranteed + foil can be rare/mythic
    "draft":     1.5,   # 1 guaranteed + foil can be rare/mythic
}

# ANSI colors for terminal output
ANSI = {
    "White": "\033[97m",      # bright white
    "Blue": "\033[94m",       # bright blue
    "Black": "\033[90m",      # gray (black on black terminal is invisible)
    "Red": "\033[91m",        # bright red
    "Green": "\033[92m",      # bright green
    "Multicolor": "\033[93m", # yellow
    "Colorless": "\033[37m",  # light gray
    "Land": "\033[33m",       # dark yellow/brown
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
}

# Rarities that contribute to break EV
COUNTED_RARITIES = {"rare", "mythic"}


def _count_rarities(cards):
    """Count rares and mythics in a card list. Returns (R, M)."""
    rares = sum(1 for c in cards if c.get("rarity") == "rare")
    mythics = sum(1 for c in cards if c.get("rarity") == "mythic")
    return rares, mythics


def _pull_weight(card, rares, mythics):
    """Return the pull weight for a card in one rare/mythic slot.

    In the rare/mythic slot, each rare appears at weight 2 and each mythic
    at weight 1, so:
      P(specific rare)  = 2 / (2R + M)
      P(specific mythic) = 1 / (2R + M)
    Returns 0 for non-rare/mythic cards.
    """
    denom = 2 * rares + mythics
    if denom <= 0:
        return 0.0
    rarity = card.get("rarity", "")
    if rarity == "rare":
        return 2.0 / denom
    elif rarity == "mythic":
        return 1.0 / denom
    return 0.0


def _card_ev(card, rares, mythics, n_packs, product_type):
    """Calculate the expected value contribution of a single card.

    EV = price × n_packs × rare_mythic_slots × pull_weight_per_slot
    """
    price = get_card_price(card)
    if price <= 0:
        return 0.0
    rarity = card.get("rarity", "")
    if rarity not in COUNTED_RARITIES:
        return 0.0
    slots = RARE_MYTHIC_SLOTS.get(product_type, 1.5)
    weight = _pull_weight(card, rares, mythics)
    return price * n_packs * slots * weight


def analyze_digit_break(break_composition, on_progress=None):
    """Analyze a digit break with probability-weighted EV.

    Args:
        break_composition: list of (count, set_code, product_type) tuples
        on_progress: optional callback for status updates

    Returns dict with:
        - digits: {0-9: {ev, cards, top_hits}}
        - sets: list of set info included
        - total_ev: total expected value pool
    """
    digits = {d: {"ev": 0.0, "cards": [], "top_hits": []} for d in range(10)}
    all_sets = []

    for count, set_code, product_type in break_composition:
        if on_progress:
            on_progress(f"Loading {count}x {set_code} ({product_type})...")
        cards = fetch_cards_for_set(set_code, on_progress)
        rares, mythics = _count_rarities(cards)
        all_sets.append({
            "code": set_code, "count": count, "type": product_type,
            "card_count": len(cards), "rares": rares, "mythics": mythics,
        })

        for card in cards:
            ev = _card_ev(card, rares, mythics, count, product_type)
            if ev <= 0:
                continue
            digit = get_last_digit(card["collector_number"])
            if digit < 0:
                continue
            # Store the card with its weighted EV for sorting
            card_with_ev = dict(card)
            card_with_ev["_weighted_ev"] = ev
            digits[digit]["ev"] += ev
            digits[digit]["cards"].append(card_with_ev)

    # Sort top hits per digit by weighted EV
    for d in range(10):
        digits[d]["cards"].sort(key=lambda c: c["_weighted_ev"], reverse=True)
        digits[d]["top_hits"] = digits[d]["cards"][:10]

    total_ev = sum(digits[d]["ev"] for d in range(10))

    return {"digits": digits, "sets": all_sets, "total_ev": total_ev}


def analyze_hybrid_break(break_composition, on_progress=None):
    """Analyze a hybrid (color) break with probability-weighted EV.

    Returns dict with:
        - colors: {color: {ev, cards, top_hits}} for mono colors
        - overflow_digits: {0-9: {ev, cards, top_hits}} for multi/colorless/land
        - overflow_total: total EV in the digit-distributed pool
        - sets: list of set info
        - total_ev: total expected value pool
    """
    colors = {c: {"ev": 0.0, "cards": [], "top_hits": []} for c in MONO_COLORS}
    overflow_digits = {d: {"ev": 0.0, "cards": [], "top_hits": []} for d in range(10)}
    all_sets = []

    for count, set_code, product_type in break_composition:
        if on_progress:
            on_progress(f"Loading {count}x {set_code} ({product_type})...")
        cards = fetch_cards_for_set(set_code, on_progress)
        rares, mythics = _count_rarities(cards)
        all_sets.append({
            "code": set_code, "count": count, "type": product_type,
            "card_count": len(cards), "rares": rares, "mythics": mythics,
        })

        for card in cards:
            ev = _card_ev(card, rares, mythics, count, product_type)
            if ev <= 0:
                continue
            color_group = get_card_color_group(card)
            card_with_ev = dict(card)
            card_with_ev["_weighted_ev"] = ev

            if color_group in HYBRID_DIGIT_GROUPS:
                digit = get_last_digit(card["collector_number"])
                if digit < 0:
                    continue
                overflow_digits[digit]["ev"] += ev
                overflow_digits[digit]["cards"].append(card_with_ev)
            elif color_group in colors:
                colors[color_group]["ev"] += ev
                colors[color_group]["cards"].append(card_with_ev)

    # Sort top hits
    for c in MONO_COLORS:
        colors[c]["cards"].sort(key=lambda c: c["_weighted_ev"], reverse=True)
        colors[c]["top_hits"] = colors[c]["cards"][:10]

    for d in range(10):
        overflow_digits[d]["cards"].sort(key=lambda c: c["_weighted_ev"], reverse=True)
        overflow_digits[d]["top_hits"] = overflow_digits[d]["cards"][:10]

    color_ev = sum(colors[c]["ev"] for c in MONO_COLORS)
    overflow_total = sum(overflow_digits[d]["ev"] for d in range(10))
    total_ev = color_ev + overflow_total

    return {
        "colors": colors,
        "overflow_digits": overflow_digits,
        "overflow_total": overflow_total,
        "sets": all_sets,
        "total_ev": total_ev,
    }


def compute_hit_or_bust(cards, threshold_pct=0.5):
    """Compute hit-or-bust metric for a group of cards.

    Uses weighted EV (_weighted_ev) when available, falls back to raw price.
    A spot is "hit or bust" when >=50% of its value is concentrated
    in the top 3 cards.
    """
    if not cards:
        return {"concentration": 0, "top3": [], "verdict": "empty"}

    def _ev(c):
        return c.get("_weighted_ev", get_card_price(c))

    sorted_cards = sorted(cards, key=_ev, reverse=True)
    total = sum(_ev(c) for c in sorted_cards)
    if total <= 0:
        return {"concentration": 0, "top3": [], "verdict": "empty"}

    top3 = sorted_cards[:3]
    top3_ev = sum(_ev(c) for c in top3)
    concentration = top3_ev / total

    return {
        "concentration": concentration,
        "top3": [(c["name"], c["set"], _ev(c)) for c in top3],
        "verdict": "hit-or-bust" if concentration >= threshold_pct else "steady",
    }
