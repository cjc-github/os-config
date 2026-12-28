"""依赖闭包、拓扑排序与反向依赖查询。"""

from __future__ import annotations

from collections import defaultdict


class GraphError(RuntimeError):
    pass


def build_graph(selected: list[str], deps_of) -> list[str]:
    """返回依赖优先的拓扑序；deps_of(id) -> list[str]。"""
    order: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str, stack: list[str]) -> None:
        if node in visited:
            return
        if node in visiting:
            raise GraphError("检测到循环依赖：" + " -> ".join(stack + [node]))
        visiting.add(node)
        stack.append(node)
        for dep in deps_of(node):
            visit(dep, stack)
        stack.pop()
        visiting.remove(node)
        visited.add(node)
        order.append(node)

    for item in selected:
        visit(item, [])
    return order


def dependents_in(order: list[str], deps_of) -> dict[str, list[str]]:
    result: dict[str, list[str]] = defaultdict(list)
    oset = set(order)
    for node in order:
        for dep in deps_of(node):
            if dep in oset:
                result[dep].append(node)
    return dict(result)
