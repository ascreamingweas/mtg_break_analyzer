# MTG Break Analyzer

A command-line tool that evaluates **digit** and **hybrid (color)** break spots for Magic: The Gathering box breaks using live pricing data from the [Scryfall API](https://scryfall.com/docs/api).

## What Are Breaks?

In MTG box breaks, sealed product is opened on stream and cards are distributed to participants based on a randomized assignment:

- **Digit Break**: Each participant is assigned a digit (0-9). Cards whose collector number ends in that digit go to that participant.
- **Hybrid (Color) Break**: Mono-colored cards are distributed by color (W/U/B/R/G), while multicolor, colorless, and land cards overflow into a digit-based pool.

This tool calculates the **expected value (EV)** of each spot so you can make informed decisions before buying in.

## Features

- Fetches live card prices from Scryfall (USD, foil, etched)
- Supports multiple sets and product types per break (draft, collector, set, play)
- Resolves set codes or full set names (e.g., `UMA` or `Ultimate Masters`)
- Digit EV rankings with top hits per digit
- Color EV rankings with overflow digit analysis for hybrid breaks
- Hit-or-bust detection (flags spots where value is concentrated in few cards)
- Combined outlook for hybrid breaks showing best/median/worst digit pair scenarios
- Colorized terminal output

## Setup

```bash
# Clone and set up
cd mtg_break_analyzer
make setup
```

Or manually:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Usage

```bash
# Digit break analysis
python analyzer.py --mode digit "6x UMA draft, 6x MM2 draft, 2x CMM collector, 2x 2X2 collector"

# Hybrid (color) break analysis
python analyzer.py --mode hybrid "6x UMA draft, 2x CMM collector"

# Both analyses (default)
python analyzer.py --mode both "6x UMA draft"

# Include detailed top hits per digit/color
python analyzer.py --mode both --detail "6x UMA draft"
```

Using Make:

```bash
make run BREAK="6x UMA draft, 2x CMM collector" MODE=digit
```

### Break Composition Format

```
<count>x <set_code_or_name> <product_type>
```

- **count**: Number of boxes
- **set**: Scryfall set code (`UMA`, `MM2`, `CMM`) or full name (`Ultimate Masters`)
- **product_type**: `draft`, `collector`, `set`, or `play`

Separate multiple entries with commas:
```
"6x UMA draft, 6x MM2 draft, 2x CMM collector"
```

## Project Structure

| File | Description |
|------|-------------|
| `analyzer.py` | CLI entry point, argument parsing, report formatting and display |
| `analysis.py` | Core analysis engine for digit and hybrid break EV calculations |
| `scryfall.py` | Scryfall API client with rate limiting and in-memory caching |

## How It Works

1. **Set Resolution**: User input is matched to Scryfall set codes (exact code, exact name, or substring match)
2. **Card Fetching**: All cards in each set are fetched from Scryfall with pagination, respecting the 100ms rate limit
3. **Price Extraction**: The highest available USD price (regular, foil, or etched) is used for each card
4. **Distribution Simulation**:
   - *Digit mode*: Cards are bucketed by the last digit of their collector number
   - *Hybrid mode*: Mono-colored cards go to color buckets; multicolor/colorless/lands go to an overflow digit pool
5. **EV Calculation**: Total value per bucket is summed and ranked
6. **Hit-or-Bust Analysis**: Spots where the top 3 cards account for 50%+ of the EV are flagged

## Requirements

- Python 3.7+
- Internet connection (Scryfall API access)
- `requests` (installed via `requirements.txt`)

## Notes

- Scryfall rate limiting is enforced at 100ms between requests per their [API guidelines](https://scryfall.com/docs/api)
- Card data and set metadata are cached in-memory for the duration of a run
- Prices reflect Scryfall's latest market data at time of execution
