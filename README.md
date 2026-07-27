# MDComputers Product Search Scraper

A polite Python scraper for MDComputers search results. It extracts product name, URL, current price, original price, discount, image URL and listing stock hint. With `--details`, it also visits product pages for brand, product code, availability, description and specification tables.

## Features

- Search-term based scraping
- Pagination (`--pages 0` detects all pages)
- Optional product-page enrichment
- CSV or JSON output
- Retries, timeout handling, rate limiting and deduplication
- robots.txt check enabled by default
- Stops on CAPTCHA/anti-bot challenge pages rather than bypassing them

## Setup

```bash
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Usage

Fast search-results scrape:

```bash
python mdcomputers_scraper.py "external hard drive" \
  --pages 1 \
  --format csv \
  --output external_hard_drives.csv
```

Scrape all detected result pages and enrich the first 20 products:

```bash
python mdcomputers_scraper.py "external hard drive" \
  --pages 0 \
  --details \
  --max-results 20 \
  --format json \
  --output external_hard_drives.json
```

## Output shape

```json
{
  "name": "Example Product",
  "url": "https://mdcomputers.in/product/example",
  "price": "₹9,999",
  "original_price": "₹12,000",
  "discount": "-17%",
  "image_url": "https://mdcomputers.in/image/example.jpg",
  "stock_status": "In Stock",
  "brand": "Example Brand",
  "product_code": "ABC123",
  "description": "...",
  "specifications": {"Capacity": "2TB"},
  "source_page": 1
}
```

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Responsible use

Review MDComputers' current robots.txt and terms before running the scraper. Keep request rates low and use the data only where you have permission. The site's published terms state that its content is owned by MDComputers and restrict commercial exploitation/reproduction. This repository contains extraction code, not copied catalogue data.

HTML changes can break selectors; the parser deliberately uses several OpenCart/Journal-compatible fallback selectors.

## Publish to GitHub

After creating an empty GitHub repository named `mdcomputers-scraper`:

```bash
git remote add origin https://github.com/YOUR_USERNAME/mdcomputers-scraper.git
git branch -M main
git push -u origin main
```

Or with GitHub CLI:

```bash
gh repo create mdcomputers-scraper --public --source=. --remote=origin --push
```

Before regular use, pass an identifying user agent with a real contact address:

```bash
python mdcomputers_scraper.py "external hard drive" \
  --user-agent "MyResearchBot/1.0 (contact: you@example.com)"
```
