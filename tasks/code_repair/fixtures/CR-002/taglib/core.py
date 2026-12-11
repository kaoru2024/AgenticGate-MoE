"""Tag collection helpers."""


def add_tag(tag, tags=[]):
    tags.append(tag)
    return tags


def collect(groups, out=[]):
    for group in groups:
        for tag in group:
            if tag not in out:
                out.append(tag)
    return out
