"""Deterministic, scalable anomaly clustering for GIS Integrity P2–P7.

Groups related anomalies across six strategies:
- overlap_connected_component (Union-Find over polygon overlap pairs, O(N alpha(N)))
- geometry_relationship (shared transfer targets, adjacent gaps, PS-boundary links)
- shared_provenance (shared source/year_stat/source_file/LGD provenance)
- shared_entities (shared primary entity, canonical target, village_id, ps_id)
- common_root_cause (shared defect cause / orphan kind / spatial problem)
- repeated_pattern (shared category + classification + severity pattern)

Preserves every individual issue fingerprint inside each cluster and scales cleanly
for dense overlap ACs (e.g., AC18 ~3,000 issues) with zero per-issue LLM calls.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from typing import Any
from uuid import UUID

from sqlalchemy import insert, text

from electoral_db.models import GIS_ANOMALY_CLUSTERS_TABLE as CLU
from .common import one, rows
from .contracts import ISSUE_CLASSIFICATIONS, AnomalyCluster, ClusterStrategy, IssueClassification, IssueSeverity

_SEVERITY_RANK: dict[str, int] = {"error": 3, "warning": 2, "info": 1}
_VALID_CLASSIFICATIONS = frozenset(ISSUE_CLASSIFICATIONS)


class _UnionFind:
    """Path-compressed, union-by-rank disjoint-set structure for O(N alpha(N)) components."""

    def __init__(self) -> None:
        self.parent: dict[Any, Any] = {}
        self.rank: dict[Any, int] = {}

    def find(self, x: Any) -> Any:
        p = self.parent.get(x, x)
        if p != x:
            p = self.find(p)
            self.parent[x] = p
        elif x not in self.parent:
            self.parent[x] = x
            self.rank[x] = 0
        return p

    def union(self, a: Any, b: Any) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank.get(ra, 0) < self.rank.get(rb, 0):
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank.get(ra, 0) == self.rank.get(rb, 0):
            self.rank[ra] = self.rank.get(ra, 0) + 1


def _issue_fingerprint(issue: dict[str, Any]) -> str:
    fp = issue.get("fingerprint") or (issue.get("details") or {}).get("fingerprint")
    if fp:
        return str(fp)
    raw = f"{issue.get('category')}|{issue.get('entity_type')}|{issue.get('entity_id')}|{issue.get('issue_id')}"
    return hashlib.sha256(raw.encode()).hexdigest()[:40]


def _extract_entity_ids(issue: dict[str, Any]) -> list[int]:
    ids: list[int] = []
    eid = issue.get("entity_id")
    if isinstance(eid, int):
        ids.append(eid)
    elif isinstance(eid, str) and eid.lstrip("-").isdigit():
        ids.append(int(eid))
    details = issue.get("details") or {}
    if isinstance(details, dict):
        for k in ("a_objectid", "b_objectid", "canonical_id", "canonical_target_id", "village_id", "village_boundary_id", "boundary_objectid", "ps_id", "target_ac_no"):
            val = details.get(k)
            if isinstance(val, int):
                ids.append(val)
            elif isinstance(val, str) and val.lstrip("-").isdigit():
                ids.append(int(val))
        for obj_id in (details.get("boundary_objectids") or [])[:50]:
            if isinstance(obj_id, int):
                ids.append(obj_id)
    return ids


def _infer_root_causes(issues: list[dict[str, Any]], strategy: ClusterStrategy) -> list[str]:
    causes: Counter[str] = Counter()
    for iss in issues:
        cat = str(iss.get("category") or "")
        cls = str(iss.get("classification") or "")
        details = iss.get("details") or {}
        if not isinstance(details, dict):
            details = {}
        if cat == "village_geometry_overlap":
            rel = str(details.get("relation") or "overlap")
            scope = str(details.get("overlap_scope") or "")
            causes[f"overlap:{rel}:{scope}".strip(":")] += 1
        elif cat in ("cross_ac_duplicate", "same_ac_duplicate"):
            causes["duplicate_canonical_polygon"] += 1
        elif cat == "blank_name_boundary":
            causes["blank_boundary_name"] += 1
        elif cat == "ac_territory_transfer_candidate":
            causes[f"territory_transfer_to_ac_{details.get('target_ac_no', 'unknown')}"] += 1
        elif cat == "orphan_gis_relationship":
            causes[f"orphan:{details.get('orphan_kind', 'link')}"] += 1
        elif cat == "polling_station_spatial":
            for prob in (details.get("problems") or [])[:4]:
                causes[f"ps:{prob}"] += 1
        elif cls:
            causes[cls] += 1
        elif cat:
            causes[cat] += 1
    if not causes:
        causes[strategy] = len(issues)
    return [k for k, _ in causes.most_common(20)]


def _dominant_severity(issues: list[dict[str, Any]]) -> IssueSeverity:
    best = "info"
    best_rank = 0
    for iss in issues:
        sev = str(iss.get("severity") or "warning")
        rank = _SEVERITY_RANK.get(sev, 0)
        if rank > best_rank:
            best_rank = rank
            best = sev
    return best if best in ("error", "warning", "info") else "warning"  # type: ignore[return-value]


def _dominant_classification(issues: list[dict[str, Any]]) -> IssueClassification:
    counts: Counter[str] = Counter()
    for iss in issues:
        cls = str(iss.get("classification") or "requires_manual_verification")
        if cls in _VALID_CLASSIFICATIONS:
            weight = _SEVERITY_RANK.get(str(iss.get("severity") or "warning"), 1)
            counts[cls] += weight
    if not counts:
        return "requires_manual_verification"
    return counts.most_common(1)[0][0]  # type: ignore[return-value]


def _build_cluster_record(
    *,
    audit_id: UUID,
    ac_no: int,
    strategy: ClusterStrategy,
    group_issues: list[dict[str, Any]],
    chunk_idx: int = 0,
    total_chunks: int = 1,
    extra_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    sorted_issues = sorted(group_issues, key=lambda x: (_issue_fingerprint(x), str(x["issue_id"])))
    issue_uuids = [UUID(str(i["issue_id"])) for i in sorted_issues]
    issue_fps = [_issue_fingerprint(i) for i in sorted_issues]
    unique_fps = list(dict.fromkeys(issue_fps))
    fp_map = {str(i["issue_id"]): _issue_fingerprint(i) for i in sorted_issues}

    entity_set: set[int] = set()
    for i in sorted_issues:
        entity_set.update(_extract_entity_ids(i))
    entity_ids = sorted(entity_set)[:5000]

    severity = _dominant_severity(sorted_issues)
    classification = _dominant_classification(sorted_issues)
    root_causes = _infer_root_causes(sorted_issues, strategy)

    ev_fp_raw = json.dumps(
        {
            "ac_no": ac_no,
            "strategy": strategy,
            "fingerprints": unique_fps,
            "entities": entity_ids[:500],
            "classification": classification,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    evidence_fingerprint = hashlib.sha256(ev_fp_raw.encode("utf-8")).hexdigest()

    strat_tag = {
        "overlap_connected_component": "ovl",
        "geometry_relationship": "geom",
        "shared_provenance": "prov",
        "shared_entities": "ent",
        "common_root_cause": "root",
        "repeated_pattern": "pat",
    }[strategy]
    cluster_hash = hashlib.sha256(
        f"{audit_id}|{ac_no}|{strategy}|{chunk_idx}|{'|'.join(unique_fps[:2000])}|{len(unique_fps)}".encode("utf-8")
    ).hexdigest()[:16]
    cluster_id = f"clu_{ac_no}_{strat_tag}_{cluster_hash}"

    cat_counts = dict(Counter(str(i.get("category") or "other") for i in sorted_issues))
    cls_counts = dict(Counter(str(i.get("classification") or "requires_manual_verification") for i in sorted_issues))
    sev_counts = dict(Counter(str(i.get("severity") or "warning") for i in sorted_issues))

    sample_labels = [str(i.get("label") or "")[:120] for i in sorted_issues[:5] if i.get("label")]
    chunk_suffix = f" (part {chunk_idx + 1}/{total_chunks})" if total_chunks > 1 else ""
    summary = (
        f"{strategy.replace('_', ' ').title()}{chunk_suffix}: "
        f"{len(sorted_issues)} issue(s) across {len(entity_ids)} entity ref(s) in AC {ac_no} "
        f"[{classification}]"
    )[:2000]

    model = AnomalyCluster(
        cluster_id=cluster_id,
        audit_id=audit_id,
        ac_no=ac_no,
        strategy=strategy,
        issue_ids=issue_uuids,
        issue_fingerprints=unique_fps[:5000],
        entity_ids=entity_ids,
        probable_root_causes=root_causes,
        severity=severity,
        classification=classification,
        evidence_fingerprint=evidence_fingerprint,
        summary=summary,
    )

    details: dict[str, Any] = {
        "issue_count": len(sorted_issues),
        "unique_fingerprint_count": len(unique_fps),
        "categories": cat_counts,
        "classifications": cls_counts,
        "severity_counts": sev_counts,
        "entity_types": sorted({str(i.get("entity_type") or "") for i in sorted_issues if i.get("entity_type")}),
        "sample_labels": sample_labels,
        "issue_fingerprint_map": fp_map,
        "is_singleton": len(sorted_issues) == 1,
        "chunk_index": chunk_idx,
        "total_chunks": total_chunks,
        **(extra_meta or {}),
    }

    return {
        **model.model_dump(),
        "issue_ids": [str(u) for u in model.issue_ids],
        "details": details,
    }


def _provenance_key(issue: dict[str, Any]) -> str | None:
    cat = str(issue.get("category") or "")
    cls = str(issue.get("classification") or "")
    details = issue.get("details") or {}
    if not isinstance(details, dict):
        return None
    if cls in (
        "boundary_source_version_mismatch",
        "source_provenance_mismatch",
        "boundary_version_inconsistency",
        "election_year_boundary_mismatch",
    ) or cat in (
        "boundary_source_version_mismatch",
        "source_metadata_unverified",
        "source_polygon_missing",
        "source_polygon_geometry_mismatch",
        "source_ac_conflict",
        "source_provenance_mismatch",
        "boundary_version_inconsistency",
        "election_year_boundary_mismatch",
    ):
        prov = details.get("source_provenance") or details.get("a_source_provenance") or {}
        if isinstance(prov, dict):
            src = prov.get("source") or details.get("source") or details.get("district_year_stat") or ""
            yr = prov.get("year_stat") or details.get("year_stat") or details.get("election_year") or ""
            if src or yr:
                return f"prov:{cat}:{src}:{yr}"
        if details.get("source_file"):
            return f"prov_file:{details['source_file']}"
        if details.get("vil_lgd") is not None:
            return f"prov_lgd:{cat}:{details['vil_lgd']}"
        return f"prov_cat:{cat}"
    return None


def _geometry_rel_key(issue: dict[str, Any]) -> str | None:
    cat = str(issue.get("category") or "")
    details = issue.get("details") or {}
    if not isinstance(details, dict):
        return None
    if cat in ("ac_territory_transfer_candidate", "incorrect_ac_assignment") and details.get("target_ac_no") is not None:
        return f"xfer_target_ac:{details['target_ac_no']}"
    if cat == "polling_station_spatial" and details.get("village_boundary_id") is not None:
        return f"ps_vb:{details['village_boundary_id']}"
    if cat == "boundary_gaps":
        return f"gap_ac:{details.get('ac_no', issue.get('entity_id'))}"
    if cat in ("invalid_geometry", "sliver_polygon") and details.get("district_code") is not None:
        return f"geom:{cat}:dist:{details['district_code']}"
    return None


def _root_cause_key(issue: dict[str, Any]) -> str | None:
    cat = str(issue.get("category") or "")
    cls = str(issue.get("classification") or "")
    details = issue.get("details") or {}
    if not isinstance(details, dict):
        details = {}
    if cat == "orphan_gis_relationship":
        return f"orphan:{details.get('orphan_kind', 'unknown')}"
    if cat == "polling_station_spatial":
        probs = ",".join(sorted(str(p) for p in (details.get("problems") or [])))
        return f"ps_probs:{probs}"
    if cat == "district_ac_mismatch":
        return f"dist_mismatch:{cls}:{details.get('target_district_code') or details.get('ac_district_code')}"
    if cat == "sliver_polygon":
        reasons = ",".join(sorted(str(r) for r in (details.get("sliver_reasons") or [])))
        return f"sliver:{reasons}"
    if cat in ("rural_urban_classification_conflict", "admin_entity_classification_conflict", "historical_association_conflict"):
        return f"hist:{cls}:{details.get('conflict_kind', cat)}"
    return None


def cluster_issues(
    audit_id: UUID,
    ac_no: int,
    issues: list[dict[str, Any]],
    *,
    max_cluster_size: int = 500,
    include_singletons: bool = True,
) -> list[dict[str, Any]]:
    """Deterministically partition audit issues into typed AnomalyCluster dicts.

    Scalable to ~3,000+ dense overlap issues without LLM calls.
    Every individual issue fingerprint is preserved inside its cluster.
    """
    if not issues:
        return []

    max_sz = max(1, min(5000, int(max_cluster_size)))
    assigned: set[str] = set()
    raw_groups: list[tuple[ClusterStrategy, list[dict[str, Any]], dict[str, Any]]] = []

    # Pass 1: Overlap connected components (Union-Find on boundary pairs / AC pairs)
    overlap_issues = [
        i for i in issues if str(i.get("category") or "") in ("village_geometry_overlap", "overlapping_ac_polygons")
    ]
    if overlap_issues:
        uf = _UnionFind()
        issue_nodes: list[tuple[dict[str, Any], tuple[str, Any]]] = []
        for iss in overlap_issues:
            details = iss.get("details") or {}
            cat = str(iss.get("category") or "")
            if cat == "village_geometry_overlap" and isinstance(details, dict) and details.get("a_objectid") is not None and details.get("b_objectid") is not None:
                na = ("vb", int(details["a_objectid"]))
                nb = ("vb", int(details["b_objectid"]))
                uf.union(na, nb)
                issue_nodes.append((iss, na))
            elif cat == "overlapping_ac_polygons" and isinstance(details, dict) and details.get("other_ac_no") is not None:
                na = ("ac", int(details.get("ac_no") or ac_no))
                nb = ("ac", int(details["other_ac_no"]))
                uf.union(na, nb)
                issue_nodes.append((iss, na))
            else:
                na = ("ent", f"{iss.get('entity_type')}:{iss.get('entity_id')}")
                uf.find(na)
                issue_nodes.append((iss, na))

        comp_map: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        for iss, node in issue_nodes:
            comp_map[uf.find(node)].append(iss)
            assigned.add(str(iss["issue_id"]))

        for comp_root in sorted(comp_map, key=lambda x: str(x)):
            grp = comp_map[comp_root]
            ious = [
                float((i.get("details") or {}).get("iou") or 0.0)
                for i in grp
                if isinstance(i.get("details"), dict) and (i.get("details") or {}).get("iou") is not None
            ]
            meta = {
                "component_root": str(comp_root),
                "max_iou": round(max(ious), 6) if ious else None,
                "exact_duplicates": sum(1 for i in grp if (i.get("details") or {}).get("relation") == "exact_duplicate"),
            }
            raw_groups.append(("overlap_connected_component", grp, meta))

    def _collect_by_key(strategy: ClusterStrategy, key_fn, *, min_group_size: int = 2) -> None:
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for iss in issues:
            iid = str(iss["issue_id"])
            if iid in assigned:
                continue
            key = key_fn(iss)
            if key:
                buckets[key].append(iss)
        for key in sorted(buckets):
            grp = buckets[key]
            if len(grp) >= min_group_size:
                for iss in grp:
                    assigned.add(str(iss["issue_id"]))
                raw_groups.append((strategy, grp, {"group_key": key}))

    # Pass 2: Geometry relationships (transfer target ACs, PS-boundary links, gap/sliver groups)
    _collect_by_key("geometry_relationship", _geometry_rel_key, min_group_size=2)

    # Pass 3: Shared provenance / historical vintage
    _collect_by_key("shared_provenance", _provenance_key, min_group_size=2)

    # Pass 4: Shared entities (same primary entity, canonical_id, canonical_target_id, or village_id)
    def _shared_entity_key(iss: dict[str, Any]) -> str:
        details = iss.get("details") or {}
        if isinstance(details, dict):
            canon = details.get("canonical_id") or details.get("canonical_target_id")
            if canon is not None:
                return f"canonical:{canon}"
        return f"entity:{iss.get('entity_type')}:{iss.get('entity_id')}"

    _collect_by_key("shared_entities", _shared_entity_key, min_group_size=2)

    # Pass 5: Common root cause
    _collect_by_key("common_root_cause", _root_cause_key, min_group_size=2)

    # Pass 6: Repeated patterns (category + classification + severity)
    _collect_by_key(
        "repeated_pattern",
        lambda i: f"pat:{i.get('category')}:{i.get('classification')}:{i.get('severity')}",
        min_group_size=2,
    )

    # Pass 7: Singletons (optional, enabled by default so every issue has a cluster_id)
    if include_singletons:
        for iss in issues:
            iid = str(iss["issue_id"])
            if iid in assigned:
                continue
            assigned.add(iid)
            strat: ClusterStrategy = (
                "shared_provenance"
                if _provenance_key(iss)
                else ("geometry_relationship" if _geometry_rel_key(iss) else "common_root_cause")
            )
            raw_groups.append((strat, [iss], {"group_key": f"singleton:{iid}"}))

    # Materialize bounded clusters
    clusters: list[dict[str, Any]] = []
    for strategy, grp, meta in raw_groups:
        if len(grp) <= max_sz:
            clusters.append(
                _build_cluster_record(
                    audit_id=audit_id,
                    ac_no=ac_no,
                    strategy=strategy,
                    group_issues=grp,
                    extra_meta=meta,
                )
            )
        else:
            sorted_grp = sorted(grp, key=lambda x: (_issue_fingerprint(x), str(x["issue_id"])))
            total_chunks = (len(sorted_grp) + max_sz - 1) // max_sz
            for idx in range(total_chunks):
                chunk = sorted_grp[idx * max_sz : (idx + 1) * max_sz]
                clusters.append(
                    _build_cluster_record(
                        audit_id=audit_id,
                        ac_no=ac_no,
                        strategy=strategy,
                        group_issues=chunk,
                        chunk_idx=idx,
                        total_chunks=total_chunks,
                        extra_meta=meta,
                    )
                )

    clusters.sort(key=lambda c: (-_SEVERITY_RANK.get(c["severity"], 0), -len(c["issue_ids"]), c["cluster_id"]))
    return clusters


async def persist_clusters(
    session,
    *,
    audit_id: UUID,
    ac_no: int,
    clusters: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Idempotently persist clusters to gis_anomaly_clusters and stamp issue.cluster_id."""
    await session.execute(
        text("UPDATE public.gis_integrity_issues SET cluster_id = NULL WHERE audit_id = :aid"),
        {"aid": audit_id},
    )
    await session.execute(
        text("DELETE FROM public.gis_anomaly_clusters WHERE audit_id = :aid"),
        {"aid": audit_id},
    )
    if not clusters:
        return []

    rows_to_insert = [
        {
            "cluster_id": c["cluster_id"],
            "audit_id": audit_id,
            "ac_no": ac_no,
            "strategy": c["strategy"],
            "issue_ids": c["issue_ids"],
            "issue_fingerprints": c["issue_fingerprints"],
            "entity_ids": c["entity_ids"],
            "probable_root_causes": c["probable_root_causes"],
            "severity": c["severity"],
            "classification": c["classification"],
            "evidence_fingerprint": c["evidence_fingerprint"],
            "summary": c["summary"],
            "details": c.get("details") or {},
        }
        for c in clusters
    ]
    for offset in range(0, len(rows_to_insert), 100):
        await session.execute(insert(CLU), rows_to_insert[offset : offset + 100])

    # Batch-update gis_integrity_issues.cluster_id in chunks of 1000 via unnest
    pair_iids: list[str] = []
    pair_cids: list[str] = []
    for c in clusters:
        cid = c["cluster_id"]
        for iid in c["issue_ids"]:
            pair_iids.append(str(iid))
            pair_cids.append(cid)

    for offset in range(0, len(pair_iids), 1000):
        await session.execute(
            text(
                """
                UPDATE public.gis_integrity_issues AS i
                SET cluster_id = m.cid
                FROM unnest(CAST(:iids AS uuid[]), CAST(:cids AS text[])) AS m(iid, cid)
                WHERE i.audit_id = :aid AND i.issue_id = m.iid
                """
            ),
            {
                "aid": audit_id,
                "iids": pair_iids[offset : offset + 1000],
                "cids": pair_cids[offset : offset + 1000],
            },
        )
    return clusters


async def build_and_persist_clusters(
    session,
    *,
    audit_id: UUID,
    ac_no: int,
    issues: list[dict[str, Any]] | None = None,
    max_cluster_size: int = 500,
    include_singletons: bool = True,
) -> list[dict[str, Any]]:
    """Load issues if omitted, cluster deterministically, and persist to DB."""
    if issues is None:
        loaded = await rows(
            session,
            """
            SELECT issue_id, audit_id, category, severity, entity_type, entity_id,
                   label, eligible, status, classification, details, fingerprint
            FROM public.gis_integrity_issues
            WHERE audit_id = :aid
            ORDER BY issue_id
            """,
            aid=audit_id,
        )
        issues = [dict(r) for r in loaded]
    clusters = cluster_issues(
        audit_id,
        ac_no,
        issues,
        max_cluster_size=max_cluster_size,
        include_singletons=include_singletons,
    )
    return await persist_clusters(session, audit_id=audit_id, ac_no=ac_no, clusters=clusters)


async def load_cluster_with_issues(
    session,
    *,
    audit_id: UUID,
    ac_no: int,
    cluster_id: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Load a persisted cluster and its associated issues for investigation."""
    clu = await one(
        session,
        """
        SELECT * FROM public.gis_anomaly_clusters
        WHERE cluster_id = :cid AND audit_id = :aid AND ac_no = :ac
        """,
        cid=cluster_id,
        aid=audit_id,
        ac=ac_no,
    )
    if not clu:
        return None, []
    raw_ids = [UUID(str(i)) for i in (clu["issue_ids"] or [])]
    if not raw_ids:
        return dict(clu), []
    issue_rows = await rows(
        session,
        """
        SELECT * FROM public.gis_integrity_issues
        WHERE audit_id = :aid AND issue_id = ANY(:ids)
        ORDER BY issue_id
        """,
        aid=audit_id,
        ids=raw_ids,
    )
    return dict(clu), [dict(r) for r in issue_rows]
