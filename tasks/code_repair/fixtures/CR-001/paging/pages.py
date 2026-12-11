"""Page slicing helpers."""


def paginate(items, page, page_size):
    """Return page number 'page' (1-based) of items."""
    start = page * page_size
    end = start + page_size
    return items[start:end]


def total_pages(item_count, page_size):
    """Number of pages needed to hold item_count items."""
    return item_count // page_size
