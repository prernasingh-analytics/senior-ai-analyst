"""The structured answer the analyst returns. The chat UI renders it block by block."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Kpi(BaseModel):
    label: str = Field(description="Short label, e.g. 'Late rate, Mar 2018'")
    value: str = Field(description="Formatted value copied from a query result, e.g. '19.0%'")
    delta: str | None = Field(default=None, description="Change vs the baseline, e.g. '+13.3 pp vs Jan'")
    tone: Literal["good", "bad", "neutral"] = "neutral"


class Block(BaseModel):
    kind: Literal["text", "chart", "table"]
    text: str | None = Field(default=None, description="Markdown for kind=text (short paragraphs, bullet lists)")
    chart_id: str | None = Field(default=None, description="chart_id returned by make_chart, for kind=chart")
    query_id: str | None = Field(default=None, description="query_id whose rows to show, for kind=table")
    title: str | None = Field(default=None, description="Table title, for kind=table")


class RootCause(BaseModel):
    cause: str = Field(description="The cause in one line")
    evidence: str = Field(description="The numbers that prove it, with the query_id in brackets, e.g. '[q3]'")
    share_of_change: str | None = Field(default=None, description="How much of the change it explains, if measured")
    confidence: Literal["high", "medium", "low"]


class AnalystAnswer(BaseModel):
    headline: str = Field(description="The answer in one sentence, with the key number")
    kpis: list[Kpi] = Field(default_factory=list, description="2-4 headline numbers")
    blocks: list[Block] = Field(description="The investigation as an ordered story of text, charts and tables")
    root_causes: list[RootCause] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list, description="What the data cannot show, data-quality notes")
    follow_ups: list[str] = Field(default_factory=list, description="2-3 next questions a manager might ask")
    evidence_query_ids: list[str] = Field(default_factory=list, description="query_ids the answer relies on")
