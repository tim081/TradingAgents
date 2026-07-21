from __future__ import annotations

from datetime import datetime
from typing import TypedDict

from langgraph.graph import END, StateGraph

from .advisor import Advisor, default_advisor
from .arbiter import DeterministicArbiter
from .contracts import ExecutionPolicy, GeminiAssessment, MarketSnapshot
from .snapshot import SnapshotBuilder


class ShadowState(TypedDict, total=False):
    symbol: str
    asof: datetime
    snapshot: MarketSnapshot
    gemini: GeminiAssessment
    policy: ExecutionPolicy


class CryptoShadowGraph:
    def __init__(self, builder: SnapshotBuilder, advisor: Advisor | None = None):
        self.builder = builder
        self.advisor = advisor or default_advisor()
        self.arbiter = DeterministicArbiter()
        workflow = StateGraph(ShadowState)
        workflow.add_node("snapshot", self._snapshot)
        workflow.add_node("gemini", self._gemini)
        workflow.add_node("arbiter", self._arbiter)
        workflow.set_entry_point("snapshot")
        workflow.add_edge("snapshot", "gemini")
        workflow.add_edge("gemini", "arbiter")
        workflow.add_edge("arbiter", END)
        self.graph = workflow.compile()

    def _snapshot(self, state: ShadowState) -> ShadowState:
        return {"snapshot": self.builder.build(state["symbol"], state["asof"])}

    def _gemini(self, state: ShadowState) -> ShadowState:
        return {"gemini": self.advisor.assess(state["snapshot"])}

    def _arbiter(self, state: ShadowState) -> ShadowState:
        return {"policy": self.arbiter.decide(state["snapshot"], state["gemini"])}

    def run(self, symbol: str, asof: datetime) -> tuple[MarketSnapshot, ExecutionPolicy]:
        result = self.graph.invoke({"symbol": symbol, "asof": asof})
        return result["snapshot"], result["policy"]
