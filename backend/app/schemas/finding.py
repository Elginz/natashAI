"""Shared Compliance Finding, Verification Tier, and Run Result schemas."""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.schemas.cbg import ElementRef


class VerificationTier(str, Enum):
    TIER1_DETERMINISTIC = "TIER1_DETERMINISTIC"
    TIER2_HUMAN_CONFIRMED_2D = "TIER2_HUMAN_CONFIRMED_2D"
    TIER2_VISUAL_FLAG = "TIER2_VISUAL_FLAG"
    TIER3_MISSING_DATA = "TIER3_MISSING_DATA"
    CHECKER_ERROR = "CHECKER_ERROR"
    UNVERIFIED_CITATION = "UNVERIFIED_CITATION"
    EXEMPT = "EXEMPT"


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"
    INFO = "INFO"
    PASS = "PASS"


class ProjectContext(BaseModel):
    purpose_group: str = "PG_IV"
    purpose_group_label: str = "Purpose Group IV (Office)"
    is_sprinklered: bool = False
    is_new_erection: bool = True
    gfa_sqm: float = 12000.0
    target_submission_date: str = "2026-12-16"
    active_skills: List[str] = Field(
        default_factory=lambda: [
            "scdf_fire_code_2023",
            "bca_accessibility_2025",
            "bca_approved_doc",
        ]
    )
    corenet_x_mandatory: bool = True


class AmendmentAlert(BaseModel):
    skill_id: str
    agency: str
    batch: str
    status: str  # IN_EFFECT, GRACE_PERIOD, UPCOMING
    mandatory_effective_from: str
    message: str


class TraceEvent(BaseModel):
    timestamp: str
    stage: str
    agent: str
    status: str  # running, done, warning, error
    message: str
    details: Dict[str, Any] = Field(default_factory=dict)


class ComplianceFinding(BaseModel):
    finding_id: str
    run_id: str
    agency: str
    skill_id: str
    skill_version: str
    code_edition: str
    clause_id: str
    table_ref: Optional[str] = None
    verbatim_quote: str = ""
    clause_checksum: Optional[str] = None
    severity: Severity
    verification_tier: VerificationTier
    measured_value: str
    required_threshold: str
    element_refs: List[ElementRef] = Field(default_factory=list)
    summary: str
    suggested_fixes: List[str] = Field(default_factory=list)
    exemption_reason: Optional[str] = None
    cross_agency_conflict_ids: List[str] = Field(default_factory=list)
    status: str = "OPEN"


class ComplianceRunResult(BaseModel):
    run_id: str
    project_id: str
    created_at: str
    status: str = "COMPLETED"
    project_context: ProjectContext
    skill_versions: Dict[str, str] = Field(default_factory=dict)
    amendment_alerts: List[AmendmentAlert] = Field(default_factory=list)
    findings: List[ComplianceFinding] = Field(default_factory=list)
    exemptions: List[ComplianceFinding] = Field(default_factory=list)
    trace: List[TraceEvent] = Field(default_factory=list)
    summary_counts: Dict[str, int] = Field(default_factory=dict)
    travel_paths: List[Dict[str, Any]] = Field(default_factory=list)
    agent_notes: Dict[str, str] = Field(default_factory=dict)
    active_model_id: Optional[str] = None
    active_model_label: Optional[str] = None
    active_provider: Optional[str] = None
    llm_mode: str = "deterministic_offline"
