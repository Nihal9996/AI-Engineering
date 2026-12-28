import re


def slugify(title):
    """Turn a product title into a URL slug."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower())


def parse_price(text):
    """Turn a price such as "$12.50" into cents."""
    return round(float(text.strip().lstrip("$")) * 100)
