def paginate(items, page, size=10):
    """Return one page of items. Pages start at 1."""
    start = page * size
    return items[start:start + size]
