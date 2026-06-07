#!/usr/bin/env python3
"""MTG Break Analyzer — Evaluate digit and hybrid break spots using Scryfall data.

Usage:
    python analyzer.py --mode digit "6x UMA draft, 6x MM2 draft, 2x CMM collector, 2x 2X2 collector"
    python analyzer.py --mode hybrid "6x UMA draft, 2x CMM collector"
    python analyzer.py --mode both "6x UMA draft, 6x MM2 draft"
"""

import argparse
import re
import sys

from scryfall import resolve_set_code, get_card_price
from analysis import (
    analyze_digit_break,
    analyze_hybrid_break,
    analyze_dealing_break,
    compute_hit_or_bust,
    ANSI,
    MONO_COLORS,
    DEALING_SPOTS,
)


def parse_break_composition(text):
    """Parse a break composition string into a list of (count, set_code, product_type).

    Accepted formats:
        "6x UMA draft, 2x CMM collector"
        "6x Ultimate Masters draft, 2x Commander Masters collector"
    """
    entries = []
    parts = [p.strip() for p in text.split(",")]

    for part in parts:
        match = re.match(r"(\d+)\s*x\s+(.+?)\s+(draft|collector|set|play)\s*$", part, re.IGNORECASE)
        if not match:
            print(f"  Warning: Could not parse '{part}', expected format like '6x UMA draft'")
            continue

        count = int(match.group(1))
        set_input = match.group(2).strip()
        product_type = match.group(3).lower()

        set_code = resolve_set_code(set_input)
        if not set_code:
            print(f"  Warning: Could not find set '{set_input}' on Scryfall")
            continue

        entries.append((count, set_code, product_type))

    return entries


def format_price(price):
    """Format a price as USD string."""
    return f"${price:,.2f}"


def card_ev(card):
    """Get weighted EV for a card, falling back to raw price."""
    return card.get("_weighted_ev", get_card_price(card))


def print_header(title):
    b = ANSI["bold"]
    r = ANSI["reset"]
    print(f"\n{b}{'=' * 60}{r}")
    print(f"{b}  {title}{r}")
    print(f"{b}{'=' * 60}{r}")


def print_break_summary(sets_info):
    print(f"\n  Break composition:")
    for s in sets_info:
        print(f"    {s['count']}x {s['code'].upper()} ({s['type']}) — {s['card_count']} unique cards")


def print_digit_table(digits, title="Digit EV Rankings"):
    """Print a ranked table of digit EVs."""
    b = ANSI["bold"]
    d = ANSI["dim"]
    r = ANSI["reset"]

    ranked = sorted(range(10), key=lambda x: digits[x]["ev"], reverse=True)
    total = sum(digits[x]["ev"] for x in range(10))

    print(f"\n  {b}{title}{r}")
    print(f"  {'Rank':<6} {'Digit':<7} {'EV':>10} {'Share':>8}  {'Verdict':<14} Top 3 Hits")
    print(f"  {'─' * 100}")

    for rank, digit in enumerate(ranked, 1):
        ev = digits[digit]["ev"]
        share = (ev / total * 100) if total > 0 else 0
        hob = compute_hit_or_bust(digits[digit]["cards"])
        verdict = hob["verdict"]

        top_hits = digits[digit]["top_hits"][:3]
        first_hit = ""
        if top_hits:
            c = top_hits[0]
            first_hit = f"{c['name']} ({format_price(card_ev(c))})"

        verdict_color = ANSI["Red"] if verdict == "hit-or-bust" else ANSI["Green"]
        print(f"  {rank:<6} {digit:<7} {format_price(ev):>10} {share:>7.1f}%  "
              f"{verdict_color}{verdict:<14}{r} {d}{first_hit}{r}")

        # Print 2nd and 3rd hits indented below
        for c in top_hits[1:]:
            hit_str = f"{c['name']} ({format_price(card_ev(c))})"
            print(f"  {'':6} {'':7} {'':>10} {'':>8}  {'':14} {d}{hit_str}{r}")


def print_digit_detail(digits):
    """Print top hits per digit."""
    b = ANSI["bold"]
    d = ANSI["dim"]
    r = ANSI["reset"]

    ranked = sorted(range(10), key=lambda x: digits[x]["ev"], reverse=True)

    print(f"\n  {b}Top Hits by Digit{r}")
    for digit in ranked:
        ev = digits[digit]["ev"]
        print(f"\n  {b}Digit {digit}{r} — {format_price(ev)} total")
        for i, card in enumerate(digits[digit]["top_hits"][:5], 1):
            price = get_card_price(card)
            print(f"    {i}. {card['name']:<40} {card['set'].upper():<6} {format_price(price):>8}")


def print_color_table(colors):
    """Print ranked table of color EVs for hybrid break."""
    b = ANSI["bold"]
    d = ANSI["dim"]
    r = ANSI["reset"]

    ranked = sorted(MONO_COLORS, key=lambda c: colors[c]["ev"], reverse=True)
    total = sum(colors[c]["ev"] for c in MONO_COLORS)

    print(f"\n  {b}Color Base EV (Mono-Colored Cards){r}")
    print(f"  {'Rank':<6} {'Color':<12} {'EV':>10} {'Share':>8}  {'Verdict':<14} Top 3 Hits")
    print(f"  {'─' * 105}")

    for rank, color in enumerate(ranked, 1):
        ev = colors[color]["ev"]
        share = (ev / total * 100) if total > 0 else 0
        hob = compute_hit_or_bust(colors[color]["cards"])
        verdict = hob["verdict"]

        top_hits = colors[color]["top_hits"][:3]
        first_hit = ""
        if top_hits:
            c = top_hits[0]
            first_hit = f"{c['name']} ({format_price(card_ev(c))})"

        cc = ANSI.get(color, "")
        verdict_color = ANSI["Red"] if verdict == "hit-or-bust" else ANSI["Green"]
        print(f"  {rank:<6} {cc}{color:<12}{r} {format_price(ev):>10} {share:>7.1f}%  "
              f"{verdict_color}{verdict:<14}{r} {d}{first_hit}{r}")

        for c in top_hits[1:]:
            hit_str = f"{c['name']} ({format_price(card_ev(c))})"
            print(f"  {'':6} {'':12} {'':>10} {'':>8}  {'':14} {d}{hit_str}{r}")


def print_color_detail(colors):
    """Print top hits per color."""
    b = ANSI["bold"]
    d = ANSI["dim"]
    r = ANSI["reset"]

    ranked = sorted(MONO_COLORS, key=lambda c: colors[c]["ev"], reverse=True)

    print(f"\n  {b}Top Hits by Color{r}")
    for color in ranked:
        cc = ANSI.get(color, "")
        ev = colors[color]["ev"]
        print(f"\n  {cc}{b}{color}{r} — {format_price(ev)} total")
        for i, card in enumerate(colors[color]["top_hits"][:5], 1):
            price = get_card_price(card)
            print(f"    {i}. {card['name']:<40} {card['set'].upper():<6} {format_price(price):>8}")


def print_hybrid_combined(colors, overflow_digits):
    """Print combined EV scenarios for hybrid break.

    Shows each color's base EV + best/worst 2-digit pair from overflow.
    """
    b = ANSI["bold"]
    d = ANSI["dim"]
    r = ANSI["reset"]

    # Rank digit pairs (each color gets 2 digits)
    digit_evs = [(d_num, overflow_digits[d_num]["ev"]) for d_num in range(10)]
    digit_evs.sort(key=lambda x: x[1], reverse=True)

    # All possible 2-digit pair EVs
    pairs = []
    for i in range(10):
        for j in range(i + 1, 10):
            pair_ev = overflow_digits[i]["ev"] + overflow_digits[j]["ev"]
            pairs.append(((i, j), pair_ev))
    pairs.sort(key=lambda x: x[1], reverse=True)

    best_pair = pairs[0]
    worst_pair = pairs[-1]
    median_pair = pairs[len(pairs) // 2]

    print(f"\n  {b}Hybrid Break Combined Outlook{r}")
    print(f"  (Each color spot gets 2 random overflow digits)\n")

    print(f"  {'Overflow digit pairs:'}")
    print(f"    Best:   digits {best_pair[0]} = {format_price(best_pair[1])}")
    print(f"    Median: digits {median_pair[0]} = {format_price(median_pair[1])}")
    print(f"    Worst:  digits {worst_pair[0]} = {format_price(worst_pair[1])}")

    print(f"\n  {'Color':<12} {'Base EV':>10} {'+ Best':>12} {'+ Median':>12} {'+ Worst':>12}")
    print(f"  {'─' * 60}")

    for color in sorted(MONO_COLORS, key=lambda c: colors[c]["ev"], reverse=True):
        base = colors[color]["ev"]
        cc = ANSI.get(color, "")
        print(f"  {cc}{color:<12}{r} {format_price(base):>10} "
              f"{format_price(base + best_pair[1]):>12} "
              f"{format_price(base + median_pair[1]):>12} "
              f"{format_price(base + worst_pair[1]):>12}")


def run_dealing_report(composition, spot_cost=0.0, n_trials=10_000, detail=False):
    result = analyze_dealing_break(
        composition, spot_cost=spot_cost, n_trials=n_trials,
        on_progress=lambda m: print(m),
    )
    print_header("DEALING HITS BREAK ANALYSIS")
    print_break_summary(result["sets"])

    b = ANSI["bold"]
    d = ANSI["dim"]
    r = ANSI["reset"]
    g = ANSI["Green"]
    red = ANSI["Red"]

    summary = result["summary"]
    floor = result["floor"]
    ceiling = result["ceiling"]

    print(f"\n  {b}Simulation:{r} {result['n_trials']:,} trials, "
          f"{DEALING_SPOTS} spots, threshold ${1.00:.2f}")
    if spot_cost > 0:
        print(f"  {b}Buy-in per spot:{r} {format_price(spot_cost)}")
    print(f"  {b}Total expected pool:{r} {format_price(summary['mean_total'])} "
          f"(bulk floor: {format_price(result['bulk_ev'])})")
    print(f"  {b}Mean per spot:{r} {format_price(summary['mean_per_spot'])}")
    print(f"  {b}Avg in-trial flatness (σ):{r} {format_price(summary['mean_flatness'])}  "
          f"{d}(lower = more even spots){r}")

    if spot_cost > 0:
        clear = summary["prob_all_clear"] or 0
        runaway = summary["prob_runaway"] or 0
        clear_color = g if clear >= 0.5 else red
        print(f"  {b}P(all 10 spots ≥ buy-in):{r} {clear_color}{clear*100:.1f}%{r}")
        print(f"  {b}P(top spot ≥ 2× buy-in):{r}  {runaway*100:.1f}%")

    # Floor / ceiling
    print(f"\n  {b}Floor (worst spot per trial){r}")
    print(f"  {'P10':>8} {'Median':>10} {'P90':>10} {'Mean':>10}")
    print(f"  {format_price(floor['p10']):>8} {format_price(floor['p50']):>10} "
          f"{format_price(floor['p90']):>10} {format_price(floor['mean']):>10}")

    print(f"\n  {b}Ceiling (best spot per trial){r}")
    print(f"  {'P10':>8} {'Median':>10} {'P90':>10} {'Mean':>10}")
    print(f"  {format_price(ceiling['p10']):>8} {format_price(ceiling['p50']):>10} "
          f"{format_price(ceiling['p90']):>10} {format_price(ceiling['mean']):>10}")

    # Per-rank distribution
    print(f"\n  {b}Per-Rank Distribution{r} {d}(rank 1 = luckiest){r}")
    header = f"  {'Rank':<5} {'Mean':>10} {'P10':>10} {'Median':>10} {'P90':>10}"
    if spot_cost > 0:
        header += f" {'P(≥buy-in)':>12}"
    print(header)
    print(f"  {'─' * (62 + (13 if spot_cost > 0 else 0))}")
    for rk in result["ranks"]:
        line = (f"  {rk['rank']:<5} "
                f"{format_price(rk['mean']):>10} "
                f"{format_price(rk['p10']):>10} "
                f"{format_price(rk['p50']):>10} "
                f"{format_price(rk['p90']):>10}")
        if spot_cost > 0 and rk["prob_clear"] is not None:
            pc = rk["prob_clear"] * 100
            color = g if pc >= 50 else red
            line += f" {color}{pc:>11.1f}%{r}"
        print(line)

    # Anchor cards
    print(f"\n  {b}Top Anchor Cards{r} {d}(by expected EV contribution){r}")
    print(f"  {'#':<3} {'Card':<40} {'Set':<6} {'Price':>8} {'E[pulls]':>10} {'EV':>10}")
    print(f"  {'─' * 90}")
    for i, hit in enumerate(result["anchors"][:10], 1):
        name = hit["name"][:38]
        ev = hit["_price"] * hit["_expected_pulls"]
        print(f"  {i:<3} {name:<40} {hit.get('set','').upper():<6} "
              f"{format_price(hit['_price']):>8} "
              f"{hit['_expected_pulls']:>10.3f} "
              f"{format_price(ev):>10}")


def run_digit_report(composition, detail=False):
    result = analyze_digit_break(composition, on_progress=lambda m: print(m))
    print_header("DIGIT BREAK ANALYSIS")
    print_break_summary(result["sets"])
    print(f"\n  Total value pool: {format_price(result['total_ev'])}")
    print_digit_table(result["digits"])
    if detail:
        print_digit_detail(result["digits"])


def run_hybrid_report(composition, detail=False):
    result = analyze_hybrid_break(composition, on_progress=lambda m: print(m))
    print_header("HYBRID (COLOR) BREAK ANALYSIS")
    print_break_summary(result["sets"])
    print(f"\n  Total value pool: {format_price(result['total_ev'])}")
    print(f"  Mono-color pool:  {format_price(result['total_ev'] - result['overflow_total'])}")
    print(f"  Overflow pool:    {format_price(result['overflow_total'])} (multi/colorless/land → by digit)")
    print_color_table(result["colors"])
    print_digit_table(result["overflow_digits"], title="Overflow Digit EV (Multicolor + Colorless + Land)")
    if detail:
        print_color_detail(result["colors"])
        print_digit_detail(result["overflow_digits"])
    print_hybrid_combined(result["colors"], result["overflow_digits"])


def main():
    parser = argparse.ArgumentParser(
        description="Analyze MTG break compositions using Scryfall pricing data.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s --mode digit "6x UMA draft, 6x MM2 draft, 2x CMM collector, 2x 2X2 collector"
  %(prog)s --mode hybrid "6x UMA draft, 2x CMM collector"
  %(prog)s --mode both --detail "6x UMA draft"
        """,
    )
    parser.add_argument(
        "break_composition",
        help='Break composition, e.g. "6x UMA draft, 2x CMM collector"',
    )
    parser.add_argument(
        "--mode",
        choices=["digit", "hybrid", "dealing", "both", "all"],
        default="both",
        help="Analysis mode (default: both = digit + hybrid; 'all' adds dealing)",
    )
    parser.add_argument(
        "--detail",
        action="store_true",
        help="Show detailed top hits per digit/color",
    )
    parser.add_argument(
        "--spot-cost",
        type=float,
        default=0.0,
        help="Buy-in price per spot (for dealing-hits profit analysis)",
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=10_000,
        help="Monte Carlo trials for dealing-hits sim (default: 10000)",
    )
    args = parser.parse_args()

    print("Resolving sets...")
    composition = parse_break_composition(args.break_composition)
    if not composition:
        print("Error: No valid sets found in break composition.")
        sys.exit(1)

    print(f"Fetching card data from Scryfall...")

    if args.mode in ("digit", "both", "all"):
        run_digit_report(composition, detail=args.detail)

    if args.mode in ("hybrid", "both", "all"):
        run_hybrid_report(composition, detail=args.detail)

    if args.mode in ("dealing", "all"):
        run_dealing_report(
            composition, spot_cost=args.spot_cost,
            n_trials=args.trials, detail=args.detail,
        )

    print()


if __name__ == "__main__":
    main()
