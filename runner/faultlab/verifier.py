from __future__ import annotations

import hashlib
import json
from typing import Any

import pdx_artifact_engine
import prodocux_kernel
from prodocux_kernel.verification import verify_evidence_bundle
from prodocux_kernel.verification.evidence_models import (
    EvidenceBundleRequestV1,
    EvidenceCheck,
    EvidenceDocument,
    EvidenceItem,
    EvidenceRuleSet,
    ExtractionIdentity,
    PdfPageLocator,
    SourceReferenceV1,
)


def _make_ref(doc_sha: str, snippet: str) -> SourceReferenceV1:
    return SourceReferenceV1(
        schema_version="prodocux_source_reference_v1",
        source_sha256=doc_sha,
        media_type="application/json",
        locator=PdfPageLocator(kind="pdf_page", page=1),
        snippet=snippet,
        extraction=ExtractionIdentity(
            method="host_supplied",
            extractor_id="pdx-faultlab-runner",
            extractor_version="0.1.0",
        ),
        truncated=False,
    )


def verify_faultlab_run(
    *,
    run_id: str,
    scenario_id: str,
    release_tag: str,
    commit_sha: str,
    steps: list[dict[str, Any]],
    parameters_sha256: str = "",
) -> dict[str, Any]:
    """Verify a FaultLab run via prodocux_kernel.verification, bound to release_tag, commit_sha & parameters_sha256."""
    if not release_tag.strip() or not commit_sha.strip():
        raise ValueError("release_tag and commit_sha must be non-empty for fail-closed binding.")

    documents: list[EvidenceDocument] = []
    evidence_items: list[EvidenceItem] = []
    checks: list[EvidenceCheck] = []

    meta_payload = {
        "run_id": run_id,
        "scenario_id": scenario_id,
        "release_tag": release_tag,
        "commit_sha": commit_sha,
        "parameters_sha256": parameters_sha256,
        "pdx_artifact_engine_version": getattr(pdx_artifact_engine, "__version__", "unknown"),
        "prodocux_version": getattr(prodocux_kernel, "__version__", "unknown"),
    }
    meta_doc_id = f"doc-meta-{run_id}"
    meta_sha = hashlib.sha256(json.dumps(meta_payload, sort_keys=True).encode("utf-8")).hexdigest()
    documents.append(EvidenceDocument(document_id=meta_doc_id, source_sha256=meta_sha, media_type="application/json"))
    meta_ref = _make_ref(meta_sha, f"release={release_tag} commit={commit_sha} params={parameters_sha256[:12]}")

    ev_rel = EvidenceItem(
        evidence_id="ev-meta-release-tag",
        document_id=meta_doc_id,
        field_name="release_tag",
        value_type="string",
        value=release_tag,
        confidence=1.0,
        source_reference=meta_ref,
    )
    ev_sha = EvidenceItem(
        evidence_id="ev-meta-commit-sha",
        document_id=meta_doc_id,
        field_name="commit_sha",
        value_type="string",
        value=commit_sha,
        confidence=1.0,
        source_reference=meta_ref,
    )
    evidence_items.extend([ev_rel, ev_sha])
    checks.append(
        EvidenceCheck(
            check_id="chk-meta-binding",
            kind="presence",
            evidence_ids=[ev_rel.evidence_id, ev_sha.evidence_id],
            minimum_confidence=1.0,
        )
    )

    for idx, step in enumerate(steps, start=1):
        step_id = str(step["step_id"])
        doc_id = f"doc-{idx}-{step_id}"
        raw_bytes = json.dumps(step, sort_keys=True).encode("utf-8")
        doc_sha = hashlib.sha256(raw_bytes).hexdigest()
        documents.append(EvidenceDocument(document_id=doc_id, source_sha256=doc_sha, media_type="application/json"))

        src_ref = _make_ref(doc_sha, f"{step_id}: {step.get('actual_decision', '')}")
        ev_actual = EvidenceItem(
            evidence_id=f"ev-{idx}-actual",
            document_id=doc_id,
            field_name="actual_decision",
            value_type="string",
            value=str(step.get("actual_decision", "")),
            confidence=1.0,
            source_reference=src_ref,
        )
        evidence_items.append(ev_actual)
        checks.append(
            EvidenceCheck(
                check_id=f"chk-{idx}-decision-match",
                kind="equality",
                evidence_ids=[ev_actual.evidence_id],
                expected=str(step.get("expected_decision", "")),
            )
        )

    rule_set_id = f"pdx-faultlab-{scenario_id}"
    rule_set_bytes = json.dumps(
        {"rule_set": rule_set_id, "scenario_id": scenario_id, "release_tag": release_tag, "commit_sha": commit_sha},
        sort_keys=True,
    ).encode("utf-8")
    req = EvidenceBundleRequestV1(
        schema_version="prodocux_evidence_bundle_request_v1",
        request_id=f"req-{run_id}",
        rule_set=EvidenceRuleSet(
            id=rule_set_id,
            version="1.0.0",
            sha256=hashlib.sha256(rule_set_bytes).hexdigest(),
        ),
        documents=documents,
        evidence=evidence_items,
        checks=checks,
    )
    raw_res = verify_evidence_bundle(req)
    res = raw_res if isinstance(raw_res, dict) else raw_res.model_dump(mode="json")
    return {
        "schema_version": res.get("schema_version", "prodocux_evidence_bundle_result_v1"),
        "request_id": res.get("request_id", req.request_id),
        "status": res.get("status", "fail"),
        "rule_set_id": rule_set_id,
        "canonical_request_sha256": res.get("canonical_request_sha256", ""),
        "pdx_artifact_engine_version": getattr(pdx_artifact_engine, "__version__", "unknown"),
        "prodocux_version": getattr(prodocux_kernel, "__version__", "unknown"),
    }
