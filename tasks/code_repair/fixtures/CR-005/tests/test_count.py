from treelib.count import count_leaves, depth


def leaf(name="leaf"):
    return {"name": name, "children": []}


def branch(*children):
    return {"name": "branch", "children": list(children)}


def test_empty_tree_has_no_leaves():
    assert count_leaves(None) == 0


def test_single_leaf():
    assert count_leaves(leaf()) == 1


def test_nested_leaves():
    tree = branch(leaf("a"), branch(leaf("b"), leaf("c")))
    assert count_leaves(tree) == 3


def test_depth():
    assert depth(None) == 0
    assert depth(branch(leaf())) == 2
