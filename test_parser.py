from pathlib import Path

from bs4 import BeautifulSoup

from mdcomputers_scraper import MDComputersScraper, Product

FIXTURES = Path(__file__).parent / "fixtures"


def soup(name: str) -> BeautifulSoup:
    return BeautifulSoup((FIXTURES / name).read_text(encoding="utf-8"), "html.parser")


def test_parse_search_page() -> None:
    parsed = MDComputersScraper.parse_search_page(soup("search.html"), source_page=1)
    assert len(parsed) == 2

    first = parsed[0]
    assert first.name == "Western Digital Drive"
    assert first.price == "₹9,999"
    assert first.original_price == "₹12,000"
    assert first.discount == "-17%"
    assert first.image_url == "https://mdcomputers.in/image/wd.jpg"
    assert first.stock_status == "Likely in stock"

    second = parsed[1]
    assert second.url == "https://mdcomputers.in/product/seagate-drive"
    assert second.price == "₹8,499"
    assert second.stock_status == "Out of Stock"


def test_discover_total_pages() -> None:
    assert MDComputersScraper.discover_total_pages(soup("search.html")) == 2


def test_product_detail_helpers() -> None:
    page = soup("product.html")
    data = MDComputersScraper._extract_product_json_ld(page)
    metadata = MDComputersScraper._extract_labelled_metadata(page)
    specs = MDComputersScraper._extract_specifications(page)

    assert data["sku"] == "WD-123"
    assert metadata["brand"] == "WESTERN DIGITAL (WD)"
    assert metadata["product code"] == "WD-123"
    assert specs == {"Capacity": "2TB", "Interface": "USB 3.2"}


def test_deduplicate() -> None:
    products = [
        Product(name="A", url="https://example.com/a"),
        Product(name="A duplicate", url="https://example.com/a"),
    ]
    assert len(MDComputersScraper._deduplicate(products)) == 1
