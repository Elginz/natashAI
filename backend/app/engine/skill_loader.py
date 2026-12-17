"""Versioned Singapore Neuro-Symbolic Skill Pack loader and registry."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional

import yaml

from app.schemas.finding import AmendmentAlert


def _format_batch_label(raw: str) -> str:
    return " ".join(
        tok if any(c.isdigit() for c in tok) else tok.capitalize()
        for tok in raw.replace("_", " ").split()
    )


def _parse_iso_date(val: str) -> date:
    try:
        return date.fromisoformat(val[:10])
    except Exception:
        return date(2026, 12, 16)


@dataclass
class LoadedSkillPack:
    skill_id: str
    version: str
    agency: str
    code_name: str
    edition: str
    root_dir: str
    manifest: Dict[str, Any]
    skill_md: str
    ids_path: Optional[str]
    tables: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    clauses: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    checker_paths: List[str] = field(default_factory=list)

    def active_edition_label(self, target_submission_date: str) -> str:
        """Compute code edition string reflecting staggered amendment batches."""
        target_dt = _parse_iso_date(target_submission_date)
        batches = self.manifest.get("amendment_batches", [])
        latest_active = None
        for b in batches:
            mand_dt = _parse_iso_date(str(b.get("mandatory_effective_from", "2099-01-01")))
            if target_dt >= mand_dt:
                latest_active = b
        if latest_active:
            batch_name = _format_batch_label(str(latest_active.get("batch", "")))
            mand_str = str(latest_active.get("mandatory_effective_from", ""))
            return f"{self.code_name} {self.edition} ({batch_name}, Mandatory {mand_str})"
        return f"{self.code_name} {self.edition}"

    def evaluate_amendment_alerts(self, target_submission_date: str) -> List[AmendmentAlert]:
        """Return staggered amendment batch alerts relative to target submission date."""
        target_dt = _parse_iso_date(target_submission_date)
        alerts: List[AmendmentAlert] = []
        for b in self.manifest.get("amendment_batches", []):
            batch_name = _format_batch_label(str(b.get("batch", "amendment")))
            grace_dt = _parse_iso_date(str(b.get("grace_period_start", "2099-01-01")))
            mand_dt = _parse_iso_date(str(b.get("mandatory_effective_from", "2099-01-01")))
            notes = str(b.get("notes", ""))
            if target_dt >= mand_dt:
                status = "IN_EFFECT"
                msg = f"{self.agency} {self.code_name} {batch_name} is mandatory from {mand_dt.isoformat()}."
            elif target_dt >= grace_dt:
                status = "GRACE_PERIOD"
                days_left = (mand_dt - target_dt).days
                msg = (
                    f"{self.agency} {batch_name} is in its optional early-compliance grace period "
                    f"(mandatory {mand_dt.isoformat()}, {days_left} days from target date). {notes}"
                ).strip()
            else:
                status = "UPCOMING"
                msg = (
                    f"{self.agency} {batch_name} becomes mandatory on {mand_dt.isoformat()} "
                    f"(grace period starts {grace_dt.isoformat()}). {notes}"
                ).strip()
            alerts.append(
                AmendmentAlert(
                    skill_id=self.skill_id,
                    agency=self.agency,
                    batch=batch_name,
                    status=status,
                    mandatory_effective_from=mand_dt.isoformat(),
                    message=msg,
                )
            )
        return alerts


class SkillRegistry:
    """Loads pinned Singapore regulatory Skill Packs from skills/registry.yaml."""

    def __init__(self, skills_root: str) -> None:
        self.skills_root = os.path.abspath(skills_root)
        self.registry_path = os.path.join(self.skills_root, "registry.yaml")
        self._packs: Dict[str, LoadedSkillPack] = {}
        self.reload()

    def reload(self) -> None:
        if not os.path.exists(self.registry_path):
            raise FileNotFoundError(f"Skill registry not found at {self.registry_path}")
        with open(self.registry_path, "r", encoding="utf-8") as f:
            reg = yaml.safe_load(f) or {}

        loaded: Dict[str, LoadedSkillPack] = {}
        for skill_id, entry in (reg.get("active_skills") or {}).items():
            rel_path = entry["path"]
            pack_dir = os.path.join(self.skills_root, rel_path)
            manifest_path = os.path.join(pack_dir, "manifest.yaml")
            with open(manifest_path, "r", encoding="utf-8") as mf:
                manifest = yaml.safe_load(mf) or {}

            skill_md_path = os.path.join(pack_dir, "SKILL.md")
            skill_md = ""
            if os.path.exists(skill_md_path):
                with open(skill_md_path, "r", encoding="utf-8") as sf:
                    skill_md = sf.read()

            ids_rel = manifest.get("ids_file")
            ids_path = os.path.join(pack_dir, ids_rel) if ids_rel else None
            if ids_path and not os.path.exists(ids_path):
                ids_path = None

            tables: Dict[str, Dict[str, Any]] = {}
            tables_dir = os.path.join(pack_dir, manifest.get("tables_dir", "tables"))
            if os.path.isdir(tables_dir):
                for fname in sorted(os.listdir(tables_dir)):
                    if fname.endswith(".json"):
                        stem = os.path.splitext(fname)[0]
                        with open(os.path.join(tables_dir, fname), "r", encoding="utf-8") as tf:
                            tables[stem] = json.load(tf)

            clauses: Dict[str, Dict[str, Any]] = {}
            clauses_path = os.path.join(pack_dir, manifest.get("clauses_file", "clauses.jsonl"))
            if os.path.exists(clauses_path):
                with open(clauses_path, "r", encoding="utf-8") as cf:
                    for line in cf:
                        line = line.strip()
                        if not line:
                            continue
                        row = json.loads(line)
                        cid = row.get("clause_id")
                        if cid:
                            clauses[cid] = row

            checker_paths: List[str] = []
            checkers_dir = os.path.join(pack_dir, manifest.get("checkers_dir", "checkers"))
            if os.path.isdir(checkers_dir):
                for fname in sorted(os.listdir(checkers_dir)):
                    if fname.endswith(".py") and not fname.startswith("_"):
                        checker_paths.append(os.path.join(checkers_dir, fname))

            loaded[skill_id] = LoadedSkillPack(
                skill_id=skill_id,
                version=str(manifest.get("version", entry.get("version", "1.0.0"))),
                agency=str(manifest.get("agency", entry.get("agency", "SG"))),
                code_name=str(manifest.get("code_name", skill_id)),
                edition=str(manifest.get("edition", "")),
                root_dir=pack_dir,
                manifest=manifest,
                skill_md=skill_md,
                ids_path=ids_path,
                tables=tables,
                clauses=clauses,
                checker_paths=checker_paths,
            )
        self._packs = loaded

    def get_skills(self, skill_ids: Optional[List[str]] = None) -> List[LoadedSkillPack]:
        if not skill_ids:
            return list(self._packs.values())
        return [self._packs[sid] for sid in skill_ids if sid in self._packs]

    def get_skill(self, skill_id: str) -> Optional[LoadedSkillPack]:
        return self._packs.get(skill_id)

    def list_skill_summaries(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for p in self._packs.values():
            out.append(
                {
                    "skill_id": p.skill_id,
                    "version": p.version,
                    "agency": p.agency,
                    "code_name": p.code_name,
                    "edition": p.edition,
                    "clause_count": len(p.clauses),
                    "table_count": len(p.tables),
                    "checker_count": len(p.checker_paths),
                    "has_ids": p.ids_path is not None,
                    "amendment_batches": p.manifest.get("amendment_batches", []),
                }
            )
        return out
