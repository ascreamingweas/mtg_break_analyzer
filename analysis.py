"""Break analysis engine for digit, hybrid (color), and dealing-hits breaks.

EV is calculated by weighting each rare/mythic card by its pull probability:
  - Specific rare:  EV += price × N_packs × rare_mythic_slots × 2 / (2R + M)
  - Specific mythic: EV += price × N_packs × rare_mythic_slots × 1 / (2R + M)
where R = total rares in set, M = total mythics, and rare_mythic_slots is the
average number of rare/mythic slots per pack for the given product type.

Commons and uncommons are excluded for digit/hybrid — bulk of break value comes
from rares/mythics. Dealing-hits mode includes uncommons/commons above a price
threshold to model the "hits across all rarities" reality of that format.
"""

import math
import random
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

# Dealing-hits mode: full pack composition (expected cards per pack by rarity).
# Mythic is folded into the rare slot via the 2:1 weighted pull (see _pull_weight).
PACK_COMPOSITION = {
    "draft":     {"rare": 1.0, "uncommon": 3.0, "common": 10.0},
    "set":       {"rare": 1.5, "uncommon": 3.0, "common": 8.0},
    "play":      {"rare": 1.0, "uncommon": 3.0, "common": 7.0},
    "collector": {"rare": 5.5, "uncommon": 4.0, "common": 4.0},
}

# Cards priced below this are pooled into a deterministic "bulk" floor instead
# of being sampled individually — they don't move the needle on dealing outcomes.
HIT_THRESHOLD = 1.00

# Number of spots in a dealing-hits break (industry standard).
DEALING_SPOTS = 10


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


def _expected_pulls_per_pack(card, rares, mythics, uncommons, commons, product_type):
    """Expected number of times this specific card appears in one pack.

    For rare/mythic, weight is 2/(2R+M) for rares and 1/(2R+M) for mythics
    times the rare-slot count. For uncommon/common, uniform within rarity.
    """
    rarity = card.get("rarity", "")
    slots = PACK_COMPOSITION.get(product_type, PACK_COMPOSITION["draft"])

    if rarity == "rare":
        denom = 2 * rares + mythics
        return slots["rare"] * (2.0 / denom) if denom > 0 else 0.0
    if rarity == "mythic":
        denom = 2 * rares + mythics
        return slots["rare"] * (1.0 / denom) if denom > 0 else 0.0
    if rarity == "uncommon":
        return slots["uncommon"] / uncommons if uncommons > 0 else 0.0
    if rarity == "common":
        return slots["common"] / commons if commons > 0 else 0.0
    return 0.0


def _poisson(lam, rng):
    """Sample from Poisson(lam). Knuth's algorithm for small lam,
    normal approx for large lam."""
    if lam <= 0:
        return 0
    if lam < 30:
        L = math.exp(-lam)
        k = 0
        p = 1.0
        while True:
            k += 1
            p *= rng.random()
            if p <= L:
                return k - 1
    # Normal approximation for large λ
    val = rng.gauss(lam, math.sqrt(lam))
    return max(0, int(round(val)))


def _build_dealing_pool(break_composition, on_progress=None):
    """Fetch all sets in composition and split cards into hits + bulk.

    Returns:
        hits: list of {price, expected_pulls_total, name, set, ...} for cards ≥ threshold
        bulk_ev: deterministic EV from cards below threshold (summed across composition)
        sets_info: per-set summary (counts by rarity, totals)
    """
    hits = []
    bulk_ev = 0.0
    sets_info = []

    for count, set_code, product_type in break_composition:
        if on_progress:
            on_progress(f"Loading {count}x {set_code} ({product_type})...")
        cards = fetch_cards_for_set(set_code, on_progress)

        rares = sum(1 for c in cards if c.get("rarity") == "rare")
        mythics = sum(1 for c in cards if c.get("rarity") == "mythic")
        uncommons = sum(1 for c in cards if c.get("rarity") == "uncommon")
        commons = sum(1 for c in cards if c.get("rarity") == "common")

        sets_info.append({
            "code": set_code, "count": count, "type": product_type,
            "card_count": len(cards),
            "rares": rares, "mythics": mythics,
            "uncommons": uncommons, "commons": commons,
        })

        for card in cards:
            price = get_card_price(card)
            if price <= 0:
                continue
            expected_per_pack = _expected_pulls_per_pack(
                card, rares, mythics, uncommons, commons, product_type
            )
            if expected_per_pack <= 0:
                continue
            expected_total = expected_per_pack * count

            if price >= HIT_THRESHOLD:
                hit = dict(card)
                hit["_price"] = price
                hit["_expected_pulls"] = expected_total
                hit["_anchor_score"] = price * expected_total
                hits.append(hit)
            else:
                bulk_ev += price * expected_total

    return hits, bulk_ev, sets_info


def _lpt_distribute(prices, n_spots, rng):
    """Longest-Processing-Time greedy: assign each (descending) price to the
    spot with the lowest running total. Ties broken randomly.

    Returns a list of n_spots floats (the per-spot totals).
    """
    spots = [0.0] * n_spots
    for price in prices:  # caller pre-sorts descending
        min_total = min(spots)
        # Indices tied at the minimum
        candidates = [i for i, t in enumerate(spots) if t == min_total]
        pick = candidates[0] if len(candidates) == 1 else rng.choice(candidates)
        spots[pick] += price
    return spots


def simulate_dealing_hits(break_composition, n_trials=10_000,
                          n_spots=DEALING_SPOTS, seed=None, on_progress=None):
    """Monte Carlo sim of a dealing-hits break.

    Each trial:
      1. Draw card counts via Poisson(expected_pulls) for each hit card
      2. Sort drawn prices descending, LPT into n_spots
      3. Add bulk_ev / n_spots to every spot (deterministic floor)
      4. Record sorted-descending spot totals (rank 1 = luckiest)

    Returns the raw trials matrix plus pool metadata for aggregation.
    """
    rng = random.Random(seed)
    hits, bulk_ev, sets_info = _build_dealing_pool(break_composition, on_progress)
    bulk_per_spot = bulk_ev / n_spots if n_spots > 0 else 0.0

    if on_progress:
        on_progress(f"Simulating {n_trials} trials over {len(hits)} hit cards...")

    # Pre-extract for hot loop
    hit_prices = [h["_price"] for h in hits]
    hit_lambdas = [h["_expected_pulls"] for h in hits]

    trials = []  # each: list of n_spots floats, sorted descending
    for t in range(n_trials):
        drawn = []
        for price, lam in zip(hit_prices, hit_lambdas):
            n = _poisson(lam, rng)
            if n > 0:
                drawn.extend([price] * n)
        drawn.sort(reverse=True)
        spots = _lpt_distribute(drawn, n_spots, rng)
        for i in range(n_spots):
            spots[i] += bulk_per_spot
        spots.sort(reverse=True)
        trials.append(spots)

    return {
        "trials": trials,
        "hits": hits,
        "bulk_ev": bulk_ev,
        "sets": sets_info,
        "n_trials": n_trials,
        "n_spots": n_spots,
    }


def _percentile(sorted_values, pct):
    """Linear-interp percentile from a pre-sorted list. pct in [0,100]."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    k = (len(sorted_values) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return sorted_values[f]
    return sorted_values[f] + (sorted_values[c] - sorted_values[f]) * (k - f)


def aggregate_dealing_results(sim_result, spot_cost=0.0):
    """Roll up simulation trials into report-ready stats.

    Returns:
        floor: P10/P50/P90 of min(spot), prob_all_clear (P all spots ≥ buy-in)
        ranks: per-rank stats (mean, P10, P50, P90) for ranks 1..N
        summary: mean_per_spot, mean_flatness (std-dev across spots within trial),
                 prob_runaway (P(rank-1 ≥ 2 × buy-in)), total_ev_mean
        anchors: top hit cards by expected EV contribution (price × expected_pulls)
    """
    trials = sim_result["trials"]
    n_spots = sim_result["n_spots"]
    n = len(trials)
    if n == 0:
        return None

    # Floor and ceiling values
    mins = sorted(t[-1] for t in trials)
    maxs = sorted(t[0] for t in trials)
    totals = sorted(sum(t) for t in trials)

    prob_all_clear = (
        sum(1 for t in trials if t[-1] >= spot_cost) / n if spot_cost > 0 else None
    )
    prob_runaway = (
        sum(1 for t in trials if t[0] >= 2 * spot_cost) / n if spot_cost > 0 else None
    )

    # Per-rank stats (rank 0 = luckiest)
    ranks = []
    for r in range(n_spots):
        vals = sorted(t[r] for t in trials)
        prob_clear = (
            sum(1 for v in vals if v >= spot_cost) / n if spot_cost > 0 else None
        )
        ranks.append({
            "rank": r + 1,
            "mean": sum(vals) / n,
            "p10": _percentile(vals, 10),
            "p50": _percentile(vals, 50),
            "p90": _percentile(vals, 90),
            "prob_clear": prob_clear,
        })

    # In-trial flatness: std-dev of the 10 spots in each trial, averaged
    flatness_vals = []
    for t in trials:
        mean = sum(t) / n_spots
        var = sum((v - mean) ** 2 for v in t) / n_spots
        flatness_vals.append(math.sqrt(var))
    mean_flatness = sum(flatness_vals) / n

    summary = {
        "mean_per_spot": sum(t[r] for t in trials for r in range(n_spots)) / (n * n_spots),
        "mean_total": sum(totals) / n,
        "mean_flatness": mean_flatness,
        "prob_all_clear": prob_all_clear,
        "prob_runaway": prob_runaway,
        "spot_cost": spot_cost,
    }

    floor = {
        "p10": _percentile(mins, 10),
        "p50": _percentile(mins, 50),
        "p90": _percentile(mins, 90),
        "mean": sum(mins) / n,
        "prob_all_clear": prob_all_clear,
    }
    ceiling = {
        "p10": _percentile(maxs, 10),
        "p50": _percentile(maxs, 50),
        "p90": _percentile(maxs, 90),
        "mean": sum(maxs) / n,
    }

    # Anchor cards: top by expected EV contribution
    anchors = sorted(
        sim_result["hits"],
        key=lambda h: h["_anchor_score"],
        reverse=True,
    )[:15]

    return {
        "floor": floor,
        "ceiling": ceiling,
        "ranks": ranks,
        "summary": summary,
        "anchors": anchors,
        "sets": sim_result["sets"],
        "n_trials": n,
        "bulk_ev": sim_result["bulk_ev"],
    }


def analyze_dealing_break(break_composition, spot_cost=0.0, n_trials=10_000,
                          on_progress=None, seed=None):
    """End-to-end dealing-hits analysis: simulate then aggregate."""
    sim = simulate_dealing_hits(
        break_composition, n_trials=n_trials, seed=seed, on_progress=on_progress,
    )
    return aggregate_dealing_results(sim, spot_cost=spot_cost)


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
