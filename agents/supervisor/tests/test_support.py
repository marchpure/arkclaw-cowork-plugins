from __future__ import annotations

import importlib.util
import sys
import types
import typing
from pathlib import Path


def install_test_stubs() -> None:
    if getattr(install_test_stubs, "_done", False):
        return
    install_test_stubs._done = True

    if not hasattr(typing, "override"):
        typing.override = lambda func: func  # type: ignore[attr-defined]

    supervisor_root = Path(__file__).resolve().parents[1]
    root_str = str(supervisor_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    if importlib.util.find_spec("langgraph") is None:
        langgraph = types.ModuleType("langgraph")
        langgraph.__path__ = []  # type: ignore[attr-defined]
        graph_module = types.ModuleType("langgraph.graph")
        state_module = types.ModuleType("langgraph.graph.state")

        class CompiledStateGraph:
            def __init__(self, nodes):
                self._nodes = list(nodes)

            async def ainvoke(self, state):
                current = dict(state)
                current.setdefault("results", {})
                current.setdefault("node_status", {})
                for node in self._nodes:
                    updates = await node(current)
                    current["results"].update(updates.get("results", {}))
                    current["node_status"].update(updates.get("node_status", {}))
                    if "summary" in updates:
                        current["summary"] = updates["summary"]
                return current

            def get_graph(self):
                return types.SimpleNamespace(print_ascii=lambda: None)

        class StateGraph:
            def __init__(self, state_type):
                self.state_type = state_type
                self._nodes = []

            def add_node(self, _name, node, **_kwargs):
                self._nodes.append(node)
                return None

            def add_edge(self, *_args, **_kwargs):
                return None

            def compile(self):
                return CompiledStateGraph(self._nodes)

        graph_module.START = "START"
        graph_module.END = "END"
        graph_module.StateGraph = StateGraph
        state_module.CompiledStateGraph = CompiledStateGraph

        sys.modules["langgraph"] = langgraph
        sys.modules["langgraph.graph"] = graph_module
        sys.modules["langgraph.graph.state"] = state_module
