"""Reachability in a directed graph."""


def has_path(graph, start, goal):
    if start == goal:
        return True
    for neighbour in graph.get(start, ()):
        if has_path(graph, neighbour, goal):
            return True
    return False
