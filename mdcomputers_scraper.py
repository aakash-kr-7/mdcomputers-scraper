#!/usr/bin/env python3
"""Scrape MDComputers product search results and optionally enrich product details.

Use responsibly: respect robots.txt, the website's terms, and reasonable request rates.
This scraper does not attempt to bypass CAPTCHAs, authentication, or anti-bot controls.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import re
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup, Tag
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_URL = "https://mdcomputers.in/"
SEARCH_ROUTE = "product/search"
DEFAULT_USER_AGENT = "MDComputersProductResearch/1.0 (educational scraper; contact=replace-me)"
CURRENCY_RE = re.compile(r"₹\s*[\d,]+(?:\.\d{1,2})?")
PAGES_RE = re.compile(r"\((\d+)\s+Pages?\)", re.IGNORECASE)

LOG = logging.getLogger("mdcomputers_scraper")


class ScraperError(RuntimeError):
    """Raised when the scraper cannot safely or reliably continue."""


@dataclass(slots=True)
class Product:
    name: str
    url: str
    price: str | None = None
    original_price: str | None = None
    discount: str | None = None
    image_url: str | None = None
    stock_status: str | None = None
    brand: str | None = None
    product_code: str | None = None
    description: str | None = None
    specifications: dict[str, str] = field(default_factory=dict)
    source_page: int = 1


class MDComputersScraper:
    def __init__(
        self,
        *,
        timeout: float = 25.0,
        delay: float = 1.5,
        user_agent: str = DEFAULT_USER_AGENT,
        respect_robots: bool = True,
    ) -> None:
        if delay < 0:
            raise ValueError("delay must be non-negative")
        self.timeout = timeout
        self.delay = delay
        self.user_agent = user_agent
        self.respect_robots = respect_robots
        self.session = self._build_session()
        self._last_request_at = 0.0
        self._robots_checked = False
        self._robots_parser: RobotFileParser | None = None

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        retry = Retry(
            total=3,
            connect=3,
            read=3,
            backoff_factor=0.8,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET"}),
            respect_retry_after_header=True,
        )
        session.mount("https://", HTTPAdapter(max_retries=retry))
        session.headers.update(
            {
                "User-Agent": self.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-GB,en;q=0.9",
                "Connection": "keep-alive",
            }
        )
        return session

    def _load_robots(self) -> None:
        if self._robots_checked or not self.respect_robots:
            return
        self._robots_checked = True
        robots_url = urljoin(BASE_URL, "robots.txt")
        parser = RobotFileParser()
        parser.set_url(robots_url)

        try:
            response = self.session.get(robots_url, timeout=self.timeout)
            if response.status_code == 404:
                LOG.info("No robots.txt found; continuing with polite rate limiting.")
                self._robots_parser = None
                return
            response.raise_for_status()
            parser.parse(response.text.splitlines())
            self._robots_parser = parser
        except requests.RequestException as exc:
            LOG.warning("Could not read robots.txt (%s); continuing cautiously.", exc)
            self._robots_parser = None

    def _allowed_by_robots(self, url: str) -> bool:
        self._load_robots()
        if not self.respect_robots or self._robots_parser is None:
            return True
        return self._robots_parser.can_fetch(self.user_agent, url)

    def _wait(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        target = self.delay + random.uniform(0, min(0.35, self.delay / 4 if self.delay else 0))
        if elapsed < target:
            time.sleep(target - elapsed)

    def _get(self, url: str, *, params: dict[str, Any] | None = None) -> requests.Response:
        prepared = requests.Request("GET", url, params=params).prepare()
        request_url = prepared.url or url
        if not self._allowed_by_robots(request_url):
            raise ScraperError(f"robots.txt does not allow fetching: {request_url}")

        self._wait()
        LOG.debug("GET %s", request_url)
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
            self._last_request_at = time.monotonic()
            response.raise_for_status()
        except requests.RequestException as exc:
            raise ScraperError(f"Request failed for {request_url}: {exc}") from exc

        lowered = response.text[:10000].lower()
        challenge_markers = (
            "cf-chl-",
            "captcha",
            "just a moment...",
            "checking your browser",
            "access denied",
        )
        if any(marker in lowered for marker in challenge_markers):
            raise ScraperError(
                "The site returned an anti-bot/challenge page. "
                "Stop and use an authorised API or obtain permission; this script does not bypass it."
            )
        return response

    @staticmethod
    def _search_params(term: str, page: int) -> dict[str, str | int]:
        return {"route": SEARCH_ROUTE, "search": term, "page": page}

    def search(
        self,
        term: str,
        *,
        pages: int = 1,
        fetch_details: bool = False,
        max_results: int | None = None,
    ) -> list[Product]:
        term = term.strip()
        if not term:
            raise ValueError("Search term cannot be empty")
        if pages < 0:
            raise ValueError("pages must be 0 (all) or a positive integer")

        first = self._get(BASE_URL, params=self._search_params(term, 1))
        first_soup = BeautifulSoup(first.text, "html.parser")
        total_pages = self.discover_total_pages(first_soup)
        pages_to_fetch = total_pages if pages == 0 else min(pages, total_pages)

        products = self.parse_search_page(first_soup, source_page=1)
        LOG.info("Page 1: found %d products", len(products))

        for page in range(2, pages_to_fetch + 1):
            response = self._get(BASE_URL, params=self._search_params(term, page))
            page_products = self.parse_search_page(
                BeautifulSoup(response.text, "html.parser"), source_page=page
            )
            LOG.info("Page %d: found %d products", page, len(page_products))
            products.extend(page_products)
            if max_results and len(products) >= max_results:
                break

        products = self._deduplicate(products)
        if max_results:
            products = products[:max_results]

        if fetch_details:
            for index, product in enumerate(products, start=1):
                LOG.info("Enriching %d/%d: %s", index, len(products), product.name)
                try:
                    self.enrich_product(product)
                except ScraperError as exc:
                    LOG.warning("Could not enrich %s: %s", product.url, exc)

        return products

    @staticmethod
    def discover_total_pages(soup: BeautifulSoup) -> int:
        text = soup.get_text(" ", strip=True)
        match = PAGES_RE.search(text)
        return max(1, int(match.group(1))) if match else 1

    @classmethod
    def parse_search_page(cls, soup: BeautifulSoup, *, source_page: int = 1) -> list[Product]:
        selectors = (
            ".product-layout .product-thumb",
            ".product-grid .product-thumb",
            ".product-list .product-thumb",
        )
        cards: list[Tag] = []
        seen_nodes: set[int] = set()
        for selector in selectors:
            for card in soup.select(selector):
                node_id = id(card)
                if node_id not in seen_nodes:
                    seen_nodes.add(node_id)
                    cards.append(card)

        # Journal/OpenCart themes sometimes put product-thumb directly in the grid.
        if not cards:
            cards = [card for card in soup.select(".product-thumb") if isinstance(card, Tag)]

        products: list[Product] = []
        for card in cards:
            name_link = card.select_one(
                ".name a, .caption h4 a, h4 a, .product-name a, a.product-title"
            )
            if not isinstance(name_link, Tag):
                continue
            name = cls._clean(name_link.get_text(" ", strip=True))
            href = name_link.get("href")
            if not name or not isinstance(href, str):
                continue

            price_node = card.select_one(".price")
            price_text = cls._clean(price_node.get_text(" ", strip=True)) if price_node else ""
            sale_node = card.select_one(".price-new, .special-price, .price-special")
            old_node = card.select_one(".price-old, .old-price")

            sale_price = cls._first_money(sale_node.get_text(" ", strip=True)) if sale_node else None
            old_price = cls._first_money(old_node.get_text(" ", strip=True)) if old_node else None
            prices = CURRENCY_RE.findall(price_text)
            price = sale_price or (prices[-1] if prices else None)
            if old_price is None and sale_price and len(prices) > 1:
                old_price = next((p for p in prices if p != sale_price), None)

            image = card.select_one(
                ".image img[data-src], .image img[data-lazy-src], .image img[src], img[data-src], img[src]"
            )
            image_url = cls._image_url(image)

            label = card.select_one(
                ".product-label, .label-sale, .product-labels .label, .discount, .sale"
            )
            discount = cls._clean(label.get_text(" ", strip=True)) if label else None
            if discount and not re.search(r"\d", discount):
                discount = None

            stock_status = cls._stock_from_card(card)
            products.append(
                Product(
                    name=name,
                    url=urljoin(BASE_URL, href),
                    price=cls._clean(price) if price else None,
                    original_price=cls._clean(old_price) if old_price else None,
                    discount=discount,
                    image_url=urljoin(BASE_URL, image_url) if image_url else None,
                    stock_status=stock_status,
                    source_page=source_page,
                )
            )
        return products

    def enrich_product(self, product: Product) -> None:
        response = self._get(product.url)
        soup = BeautifulSoup(response.text, "html.parser")
        structured = self._extract_product_json_ld(soup)

        product.name = self._clean(str(structured.get("name") or product.name))
        product.brand = self._brand_name(structured.get("brand")) or product.brand
        product.product_code = self._string_or_none(
            structured.get("sku") or structured.get("mpn") or product.product_code
        )
        product.description = self._clean_html_text(
            structured.get("description") or product.description
        )

        image = structured.get("image")
        if isinstance(image, list):
            image = image[0] if image else None
        if isinstance(image, str):
            product.image_url = urljoin(product.url, image)

        offers = structured.get("offers")
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        if isinstance(offers, dict):
            offer_price = offers.get("price")
            currency = offers.get("priceCurrency")
            if offer_price is not None:
                prefix = "₹" if currency in (None, "INR") else f"{currency} "
                product.price = f"{prefix}{offer_price}"
            availability = offers.get("availability")
            if isinstance(availability, str):
                product.stock_status = availability.rsplit("/", 1)[-1]

        metadata = self._extract_labelled_metadata(soup)
        product.brand = metadata.get("brand") or product.brand
        product.product_code = (
            metadata.get("product code")
            or metadata.get("product_code")
            or product.product_code
        )
        product.stock_status = metadata.get("availability") or product.stock_status

        specs = self._extract_specifications(soup)
        if specs:
            product.specifications.update(specs)

        if not product.description:
            desc = soup.select_one(
                "#tab-description, .product-description, .description, [itemprop='description']"
            )
            if desc:
                product.description = self._clean(desc.get_text(" ", strip=True))

    @staticmethod
    def _extract_product_json_ld(soup: BeautifulSoup) -> dict[str, Any]:
        for script in soup.select("script[type='application/ld+json']"):
            raw = script.string or script.get_text()
            try:
                data = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                continue
            candidates: Iterable[Any]
            if isinstance(data, list):
                candidates = data
            elif isinstance(data, dict) and isinstance(data.get("@graph"), list):
                candidates = data["@graph"]
            else:
                candidates = (data,)
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                types = candidate.get("@type")
                if types == "Product" or (isinstance(types, list) and "Product" in types):
                    return candidate
        return {}

    @classmethod
    def _extract_labelled_metadata(cls, soup: BeautifulSoup) -> dict[str, str]:
        result: dict[str, str] = {}
        for node in soup.select(
            ".list-unstyled li, .product-info li, .product-details li, [class*='product-info'] li"
        ):
            text = cls._clean(node.get_text(" ", strip=True))
            if ":" not in text:
                continue
            key, value = text.split(":", 1)
            key = cls._normalise_key(key)
            value = cls._clean(value)
            if key and value:
                result[key] = value
        return result

    @classmethod
    def _extract_specifications(cls, soup: BeautifulSoup) -> dict[str, str]:
        specs: dict[str, str] = {}
        selectors = (
            "#tab-specification table tr",
            ".product-specification table tr",
            ".specification table tr",
            "table.table-bordered tr",
        )
        rows: list[Tag] = []
        seen: set[int] = set()
        for selector in selectors:
            for row in soup.select(selector):
                if id(row) not in seen:
                    seen.add(id(row))
                    rows.append(row)
        for row in rows:
            cells = row.find_all(["th", "td"], recursive=False)
            if len(cells) != 2:
                continue
            key = cls._clean(cells[0].get_text(" ", strip=True))
            value = cls._clean(cells[1].get_text(" ", strip=True))
            if not key or not value:
                continue
            # Avoid accidentally treating offer/EMI tables as specifications.
            if key.lower() in {"offer", "period", "eligible transactions", "discount details"}:
                continue
            specs[key] = value
        return specs

    @staticmethod
    def _stock_from_card(card: Tag) -> str | None:
        text = card.get_text(" ", strip=True).lower()
        if "out of stock" in text:
            return "Out of Stock"
        if "in stock" in text:
            return "In Stock"
        button = card.select_one("button[onclick*='cart'], .button-cart, .btn-cart")
        if button and "disabled" not in button.attrs:
            return "Likely in stock"
        return None

    @staticmethod
    def _image_url(image: Tag | None) -> str | None:
        if not isinstance(image, Tag):
            return None
        for attribute in ("data-src", "data-lazy-src", "src"):
            value = image.get(attribute)
            if isinstance(value, str) and value.strip() and not value.startswith("data:"):
                return value.strip()
        srcset = image.get("data-srcset") or image.get("srcset")
        if isinstance(srcset, str) and srcset.strip():
            return srcset.split(",")[0].strip().split(" ")[0]
        return None

    @staticmethod
    def _brand_name(value: Any) -> str | None:
        if isinstance(value, str):
            return value.strip() or None
        if isinstance(value, dict):
            name = value.get("name")
            return str(name).strip() if name else None
        return None

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @classmethod
    def _clean_html_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        return cls._clean(BeautifulSoup(str(value), "html.parser").get_text(" ", strip=True))

    @staticmethod
    def _normalise_key(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()

    @staticmethod
    def _first_money(value: str) -> str | None:
        match = CURRENCY_RE.search(value)
        return match.group(0) if match else None

    @staticmethod
    def _clean(value: str) -> str:
        return re.sub(r"\s+", " ", value).strip()

    @staticmethod
    def _deduplicate(products: list[Product]) -> list[Product]:
        unique: dict[str, Product] = {}
        for product in products:
            unique.setdefault(product.url, product)
        return list(unique.values())


def write_json(products: list[Product], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        json.dump([asdict(product) for product in products], handle, indent=2, ensure_ascii=False)


def write_csv(products: list[Product], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "name",
        "url",
        "price",
        "original_price",
        "discount",
        "image_url",
        "stock_status",
        "brand",
        "product_code",
        "description",
        "specifications",
        "source_page",
    ]
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for product in products:
            row = asdict(product)
            row["specifications"] = json.dumps(
                row["specifications"], ensure_ascii=False, separators=(",", ":")
            )
            writer.writerow(row)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scrape product data from an MDComputers search term."
    )
    parser.add_argument("search_term", help='Search text, e.g. "external hard drive"')
    parser.add_argument(
        "--pages",
        type=int,
        default=1,
        help="Number of result pages to scrape; use 0 for all detected pages (default: 1)",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help="Visit each product page to collect brand, code, availability and specifications",
    )
    parser.add_argument(
        "--max-results", type=int, default=None, help="Maximum number of products to return"
    )
    parser.add_argument(
        "--format", choices=("json", "csv"), default="json", help="Output format"
    )
    parser.add_argument("--output", type=Path, default=None, help="Output file path")
    parser.add_argument("--delay", type=float, default=1.5, help="Delay between requests")
    parser.add_argument(
        "--user-agent",
        default=DEFAULT_USER_AGENT,
        help="Identifying User-Agent; replace the contact value before regular use",
    )
    parser.add_argument("--timeout", type=float, default=25.0, help="HTTP timeout in seconds")
    parser.add_argument(
        "--no-respect-robots",
        action="store_false",
        dest="respect_robots",
        help="Disable robots.txt checking (not recommended; only use with permission)",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
    )
    output = args.output or Path(f"mdcomputers_products.{args.format}")

    try:
        scraper = MDComputersScraper(
            timeout=args.timeout,
            delay=args.delay,
            user_agent=args.user_agent,
            respect_robots=args.respect_robots,
        )
        products = scraper.search(
            args.search_term,
            pages=args.pages,
            fetch_details=args.details,
            max_results=args.max_results,
        )
    except (ScraperError, ValueError) as exc:
        LOG.error("%s", exc)
        return 1

    if args.format == "json":
        write_json(products, output)
    else:
        write_csv(products, output)

    print(f"Saved {len(products)} products to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
