"""Sort dotted version strings."""


def sort_versions(versions):
    return sorted(versions)


def latest(versions):
    if not versions:
        return None
    return max(versions)
