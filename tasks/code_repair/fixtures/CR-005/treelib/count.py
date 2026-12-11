"""Tree helpers using dict nodes: {"name": str, "children": list[node]}."""


def count_leaves(node):
    if node is None:
        return 1
    if not node["children"]:
        return 0
    return sum(count_leaves(child) for child in node["children"])


def depth(node):
    if node is None:
        return 0
    if not node["children"]:
        return 1
    return 1 + max(depth(child) for child in node["children"])
