"""Schemas for interactive agentic remediation proposals, patch operations, and PDF markups."""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class RevisionMarkup(BaseModel):
    """Non-destructive visual markup box applied onto a 2D PDF/PNG sheet."""

    markup_id: str
    finding_id: str
    label: str
    bbox_norm: List[float] = Field(default_factory=lambda: [0.05, 0.05, 0.25, 0.15])
    note: str


class PatchOperation(BaseModel):
    """Single deterministic BIM/CAD/PDF remediation mutation proposed by natashAI."""

    op_id: str
    finding_id: str
    clause_id: str
    agency: str
    target_guid: Optional[str] = None
    target_name: str
    action_type: str
    field_label: str
    before_value: str
    after_value: str
    params: Dict[str, Any] = Field(default_factory=dict)
    auto_applicable: bool = True
    rationale: str


class RemediationProposal(BaseModel):
    """Grouped set of proposed model edits ready for human diff review and one-click apply."""

    proposal_id: str
    run_id: str
    project_id: str
    title: str
    summary: str
    file_format: str
    operations: List[PatchOperation] = Field(default_factory=list)
    estimated_findings_resolved: int = 0
    status: Literal["PROPOSED", "APPLIED", "REVERTED"] = "PROPOSED"
