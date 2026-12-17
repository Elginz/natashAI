"""BCF 2.1 (.bcfzip) Exporter with IfcGuid Selections and Perspective Camera Viewpoints."""
from __future__ import annotations

import io
import uuid
import xml.etree.ElementTree as ET
import zipfile
from typing import List

from app.schemas.cbg import CanonicalBuildingGraph
from app.schemas.finding import ComplianceFinding, ComplianceRunResult


def _xml_bytes(root: ET.Element) -> bytes:
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


def _build_bcf_version_xml() -> bytes:
    root = ET.Element("Version", VersionId="2.1")
    detailed = ET.SubElement(root, "DetailedVersion")
    detailed.text = "2.1"
    return _xml_bytes(root)


def _build_markup_xml(finding: ComplianceFinding, topic_guid: str, viewpoint_guid: str, created_at: str) -> bytes:
    root = ET.Element("Markup")
    header = ET.SubElement(root, "Header")
    file_el = ET.SubElement(header, "File", isExternal="true")
    fn = ET.SubElement(file_el, "Filename")
    fn.text = finding.skill_id

    topic = ET.SubElement(
        root,
        "Topic",
        Guid=topic_guid,
        TopicType=f"{finding.agency} Compliance",
        TopicStatus=finding.status,
    )
    ET.SubElement(topic, "ReferenceLink").text = finding.clause_id
    ET.SubElement(topic, "Title").text = f"[{finding.severity.value}] {finding.clause_id}: {finding.summary[:90]}"
    ET.SubElement(topic, "Priority").text = finding.severity.value
    ET.SubElement(topic, "CreationDate").text = created_at
    ET.SubElement(topic, "CreationAuthor").text = "natashAI"
    ET.SubElement(topic, "Description").text = (
        f"Agency: {finding.agency}\n"
        f"Edition: {finding.code_edition}\n"
        f"Verification Tier: {finding.verification_tier.value}\n"
        f"Measured: {finding.measured_value}\n"
        f"Required: {finding.required_threshold}\n"
        f"Statutory Quote: {finding.verbatim_quote}\n"
        f"Suggested Fixes:\n" + "\n".join(f"- {fx}" for fx in finding.suggested_fixes)
    )

    comment = ET.SubElement(root, "Comment", Guid=str(uuid.uuid4()))
    ET.SubElement(comment, "Date").text = created_at
    ET.SubElement(comment, "Author").text = "natashAI Citation Guard"
    ET.SubElement(comment, "Comment").text = f"{finding.summary} ({finding.clause_id})"
    ET.SubElement(comment, "Viewpoint", Guid=viewpoint_guid)

    vp_ref = ET.SubElement(root, "Viewpoints", Guid=viewpoint_guid)
    ET.SubElement(vp_ref, "Viewpoint").text = "viewpoint.bcfv"

    return _xml_bytes(root)


def _build_viewpoint_xml(finding: ComplianceFinding, viewpoint_guid: str) -> bytes:
    root = ET.Element("VisualizationInfo", Guid=viewpoint_guid)
    components = ET.SubElement(root, "Components")
    selection = ET.SubElement(components, "Selection")

    guids: List[str] = []
    target_pt_m = [0.0, 0.0, 1.5]

    for ref in finding.element_refs:
        if ref.ifc_guid and ref.ifc_guid not in guids:
            guids.append(ref.ifc_guid)
            ET.SubElement(selection, "Component", IfcGuid=ref.ifc_guid)
        if ref.point_world_mm and len(ref.point_world_mm) >= 2:
            z_mm = ref.point_world_mm[2] if len(ref.point_world_mm) >= 3 else 1500.0
            target_pt_m = [
                round(ref.point_world_mm[0] / 1000.0, 3),
                round(ref.point_world_mm[1] / 1000.0, 3),
                round(z_mm / 1000.0, 3),
            ]
        elif ref.bbox_world_mm and len(ref.bbox_world_mm) == 6:
            bb = ref.bbox_world_mm
            target_pt_m = [
                round((bb[0] + bb[3]) / 2000.0, 3),
                round((bb[1] + bb[4]) / 2000.0, 3),
                round((bb[2] + bb[5]) / 2000.0, 3),
            ]

    vis = ET.SubElement(components, "Visibility", DefaultVisibility="true")
    ET.SubElement(vis, "Exceptions")

    # Perspective camera positioned 6 m offset looking at target point
    cam = ET.SubElement(root, "PerspectiveCamera")
    cam_vp = ET.SubElement(cam, "CameraViewPoint")
    ET.SubElement(cam_vp, "X").text = str(round(target_pt_m[0] + 4.5, 3))
    ET.SubElement(cam_vp, "Y").text = str(round(target_pt_m[1] - 4.5, 3))
    ET.SubElement(cam_vp, "Z").text = str(round(target_pt_m[2] + 3.5, 3))

    cam_dir = ET.SubElement(cam, "CameraDirection")
    ET.SubElement(cam_dir, "X").text = "-0.62"
    ET.SubElement(cam_dir, "Y").text = "0.62"
    ET.SubElement(cam_dir, "Z").text = "-0.48"

    cam_up = ET.SubElement(cam, "CameraUpVector")
    ET.SubElement(cam_up, "X").text = "0.0"
    ET.SubElement(cam_up, "Y").text = "0.0"
    ET.SubElement(cam_up, "Z").text = "1.0"

    ET.SubElement(cam, "FieldOfView").text = "60.0"
    return _xml_bytes(root)


def export_bcf_bytes(run_result: ComplianceRunResult, cbg: CanonicalBuildingGraph) -> bytes:
    """Export compliance findings as a standards-compliant BCF 2.1 .bcfzip archive."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bcf.version", _build_bcf_version_xml())
        for finding in run_result.findings:
            topic_guid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{run_result.run_id}:{finding.finding_id}"))
            vp_guid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{run_result.run_id}:{finding.finding_id}:vp"))
            zf.writestr(
                f"{topic_guid}/markup.bcf",
                _build_markup_xml(finding, topic_guid, vp_guid, run_result.created_at),
            )
            zf.writestr(
                f"{topic_guid}/viewpoint.bcfv",
                _build_viewpoint_xml(finding, vp_guid),
            )
    return buf.getvalue()
