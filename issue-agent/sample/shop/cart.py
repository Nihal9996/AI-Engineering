def total(items):
    """Sum a cart. Each item is {"price": cents, "qty": count}."""
    return sum(item["price"] for item in items)
