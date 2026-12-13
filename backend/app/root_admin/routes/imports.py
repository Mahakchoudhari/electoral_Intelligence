"""Root Admin import/staging HTTP routes — staging + commit lifecycle."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_database_session, require_root_admin
from ..schemas.imports import ImportBatchCommitIn, ImportBatchCreateIn
from ..services import imports as imports_service
from ..services.imports import (
    GEOJSON_DISABLED_REASON,
    REFRESH_DISABLED_REASON,
)

router = APIRouter()


@router.get("/import-batches")
async def list_import_batches(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    return await imports_service.list_import_batches(
        session,
        q=q,
        election_id=election_id,
        status=status,
        page=page,
        page_size=page_size,
    )


@router.get("/import-batches/filter-options")
async def list_import_filter_options(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    return await imports_service.list_import_filter_options(session)


@router.get("/import-batches/export")
async def export_import_batches(
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    election_id: int | None = Query(default=None, ge=1),
    status: str | None = Query(default=None, max_length=40),
    max_rows: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    return await imports_service.export_import_batches(
        session,
        q=q,
        election_id=election_id,
        status=status,
        max_rows=max_rows,
    )


@router.post("/import-batches")
async def create_import_batch(
    body: ImportBatchCreateIn,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await imports_service.create_import_batch(
            session,
            acting_root_admin=actor,
            election_id=body.election_id,
            source_file=body.source_file,
            rows=[row.model_dump() for row in body.rows],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/import-batches/{batch_id}")
async def get_import_batch(
    batch_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    detail = await imports_service.get_import_batch(session, batch_id)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"Import batch batch_id={batch_id} was not found.",
        )
    return detail


@router.get("/import-batches/{batch_id}/staging")
async def list_staging_rows(
    batch_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    q: str | None = Query(default=None, max_length=100),
    ac_no: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
) -> dict[str, Any]:
    try:
        return await imports_service.list_staging_rows(
            session,
            batch_id,
            q=q,
            ac_no=ac_no,
            page=page,
            page_size=page_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/import-batches/{batch_id}/staging/export")
async def export_staging_rows(
    batch_id: int,
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    max_rows: int = Query(default=5000, ge=1, le=5000),
) -> dict[str, Any]:
    try:
        return await imports_service.export_staging_rows(
            session, batch_id, max_rows=max_rows
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/import-batches/{batch_id}/validate")
async def validate_import_batch(
    batch_id: int,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await imports_service.validate_import_batch(
            session,
            batch_id,
            acting_root_admin=actor,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/import-batches/{batch_id}/abort")
async def abort_import_batch(
    batch_id: int,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
    delete_staging: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        return await imports_service.abort_import_batch(
            session,
            batch_id,
            acting_root_admin=actor,
            delete_staging=delete_staging,
        )
    except ValueError as exc:
        detail = str(exc)
        status = 404 if "was not found" in detail else 400
        raise HTTPException(status_code=status, detail=detail) from exc


@router.post("/import-batches/{batch_id}/commit")
async def commit_import_batch(
    batch_id: int,
    body: ImportBatchCommitIn,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    try:
        return await imports_service.commit_import_batch(
            session,
            batch_id,
            acting_root_admin=actor,
            reason=body.reason,
            confirm=body.confirm,
            notes=body.notes,
        )
    except ValueError as exc:
        detail = str(exc)
        status = 404 if "was not found" in detail else 400
        raise HTTPException(status_code=status, detail=detail) from exc


@router.post("/import-batches/{batch_id}/apply")
async def apply_import_batch(
    batch_id: int,
    body: ImportBatchCommitIn,
    actor: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Alias for commit — same transactional promotion path."""
    return await commit_import_batch(
        batch_id=batch_id,
        body=body,
        actor=actor,
        session=session,
    )


@router.post("/import-batches/geojson", status_code=501)
async def geojson_import_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=GEOJSON_DISABLED_REASON)


@router.post("/import-batches/refresh", status_code=501)
@router.post("/database/refresh", status_code=501)
async def production_refresh_disabled(
    _: dict[str, Any] = Depends(require_root_admin),
) -> dict[str, Any]:
    raise HTTPException(status_code=501, detail=REFRESH_DISABLED_REASON)


@router.post("/import-batches/sampark-sutra")
async def import_sampark_sutra(
    file: UploadFile = File(...),
    dry_run: bool = Query(default=False),
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Validate (dry_run=true) or seed (dry_run=false) Sampark Sutra contacts from CSV/XLSX."""
    import csv
    import io
    import re
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from electoral_db.models import Ac, SamparkSutra, Villages

    filename = (file.filename or "").lower()
    content = await file.read()
    if filename.endswith(".xlsx"):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        ws = wb.active
        raw_rows = list(ws.iter_rows(values_only=True))
    elif filename.endswith(".csv"):
        text = content.decode("utf-8-sig", errors="replace")
        raw_rows = list(csv.reader(io.StringIO(text)))
    else:
        raise HTTPException(status_code=400, detail="Only .csv or .xlsx files are supported.")

    if not raw_rows:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    def find_header_indices(row_cells: list[str]):
        h_lower = [c.lower() for c in row_cells]
        def _idx(*names: str) -> int | None:
            for n in names:
                for i, h in enumerate(h_lower):
                    if n in h:
                        return i
            return None
        return (
            _idx("ss name", "sampark sutra", "contact person", "name", "नाम"),
            _idx("mobile", "phone", "contact", "मोबाइल", "फोन", "फ़ोन"),
            _idx("gram sabha", "gram", "village", "ग्राम", "गांव", "गाँव"),
            _idx("vidhansabha", "vidhan sabha", "assembly constituency", "constituency", "ac", "विधानसभा"),
            _idx,
        )

    header_row_idx = None
    i_name = i_phone = i_vil = i_ac = None
    idx_fn = None
    for r_i, candidate in enumerate(raw_rows[:10]):
        cells = [str(c).strip() if c is not None else "" for c in candidate]
        c_name, c_phone, c_vil, c_ac, c_idx = find_header_indices(cells)
        if None not in (c_name, c_phone, c_vil, c_ac):
            header_row_idx = r_i
            i_name, i_phone, i_vil, i_ac = c_name, c_phone, c_vil, c_ac
            idx_fn = c_idx
            break

    if header_row_idx is None:
        raise HTTPException(
            status_code=400,
            detail="Missing mandatory columns: name, phone/mobile, village/gram sabha, ac/vidhansabha.",
        )

    i_father = idx_fn("father")
    i_age = idx_fn("age")
    i_caste = idx_fn("caste")
    i_epic = idx_fn("epic")
    i_sm = idx_fn("social")

    ac_rows = (await session.execute(sa.select(sa.func.lower(sa.func.trim(Ac.name)), Ac.ac_no))).all()
    ac_map = {r[0]: r[1] for r in ac_rows if r[0]}
    vil_rows = (
        await session.execute(sa.select(Villages.ac_no, sa.func.lower(sa.func.trim(Villages.name)), Villages.village_id))
    ).all()
    vil_map = {(r[0], r[1]): r[2] for r in vil_rows if r[1]}

    records: list[dict[str, Any]] = []
    dropped_rows: list[dict[str, Any]] = []
    for row_num, r in enumerate(raw_rows[header_row_idx + 1:], start=header_row_idx + 2):
        if not r:
            continue
        raw_phone = str(r[i_phone] or "").strip() if i_phone < len(r) else ""
        raw_phone_ascii = raw_phone.translate(str.maketrans("०१२३४५६७८९", "0123456789"))
        digits = re.sub(r"[^0-9]", "", raw_phone_ascii)
        if len(digits) > 10:
            digits = digits[-10:]
        name = str(r[i_name]).strip() if i_name < len(r) and r[i_name] else None
        ac_raw = str(r[i_ac]).strip() if i_ac < len(r) and r[i_ac] else ""
        vil_raw = str(r[i_vil]).strip() if i_vil < len(r) and r[i_vil] else ""

        missing: list[str] = []
        if not name:
            missing.append("name")
        if len(digits) != 10:
            missing.append("phone (10-digit)")
        if not vil_raw:
            missing.append("village")
        if not ac_raw:
            missing.append("ac")

        if missing:
            dropped_rows.append(
                {
                    "row": row_num,
                    "name": name or "",
                    "phone": raw_phone,
                    "village": vil_raw,
                    "ac": ac_raw,
                    "drop_reason": f"Missing/invalid: {', '.join(missing)}",
                }
            )
            continue

        ac_no = ac_map.get(ac_raw.lower())
        village_id = vil_map.get((ac_no, vil_raw.lower())) if ac_no else None
        age = None
        if i_age is not None and i_age < len(r) and r[i_age] is not None:
            try:
                a = int(float(r[i_age]))
                if 18 <= a <= 120:
                    age = a
            except Exception:
                pass
        records.append(
            {
                "ac_no": ac_no,
                "phone": digits,
                "name": name,
                "village_id": village_id,
                "fathers_name": str(r[i_father]).strip() if i_father is not None and i_father < len(r) and r[i_father] else None,
                "age": age,
                "EPIC_ID": str(r[i_epic]).strip() if i_epic is not None and i_epic < len(r) and r[i_epic] else None,
                "social_media": str(r[i_sm]).strip() if i_sm is not None and i_sm < len(r) and r[i_sm] else None,
                "caste": str(r[i_caste]).strip() if i_caste is not None and i_caste < len(r) and r[i_caste] else None,
                "_village_raw": vil_raw,
                "_ac_raw": ac_raw,
            }
        )

    inserted = 0
    if records and not dry_run:
        db_records = [{k: v for k, v in rec.items() if not k.startswith("_")} for rec in records]
        stmt = pg_insert(SamparkSutra).values(db_records).on_conflict_do_nothing(index_elements=["phone"])
        res = await session.execute(stmt)
        inserted = res.rowcount or 0
        await session.commit()

    return {
        "dry_run": dry_run,
        "processed": len(records),
        "inserted": inserted,
        "skipped_invalid": len(dropped_rows),
        "duplicates_ignored": (len(records) - inserted) if not dry_run else 0,
        "dropped_rows": dropped_rows,
        "valid_rows": [
            {
                "name": rec["name"],
                "phone": rec["phone"],
                "village": rec["_village_raw"],
                "ac": rec["_ac_raw"],
                "fathers_name": rec["fathers_name"] or "",
                "age": rec["age"] if rec["age"] is not None else "",
                "caste": rec["caste"] or "",
                "EPIC_ID": rec["EPIC_ID"] or "",
                "social_media": rec["social_media"] or "",
            }
            for rec in records
        ] if dry_run else [],
    }


@router.post("/import-batches/sampark-sutra/commit-rows")
async def commit_sampark_sutra_rows(
    payload: dict[str, Any],
    _: dict[str, Any] = Depends(require_root_admin),
    session: AsyncSession = Depends(get_database_session),
) -> dict[str, Any]:
    """Commit reviewed/edited Sampark Sutra rows with phone deduplication."""
    import re
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from electoral_db.models import Ac, SamparkSutra, Villages

    rows = payload.get("rows") or []
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="No rows provided to commit.")

    ac_rows = (await session.execute(sa.select(sa.func.lower(sa.func.trim(Ac.name)), Ac.ac_no))).all()
    ac_map = {r[0]: r[1] for r in ac_rows if r[0]}
    vil_rows = (
        await session.execute(sa.select(Villages.ac_no, sa.func.lower(sa.func.trim(Villages.name)), Villages.village_id))
    ).all()
    vil_map = {(r[0], r[1]): r[2] for r in vil_rows if r[1]}

    records: list[dict[str, Any]] = []
    skipped = 0
    for r in rows:
        digits = re.sub(r"\D", "", str(r.get("phone") or "").strip())
        if len(digits) > 10:
            digits = digits[-10:]
        name = str(r.get("name") or "").strip()
        if len(digits) != 10 or not name:
            skipped += 1
            continue
        ac_no = ac_map.get(str(r.get("ac") or "").strip().lower())
        village_id = vil_map.get((ac_no, str(r.get("village") or "").strip().lower())) if ac_no else None
        age = None
        if r.get("age") not in (None, ""):
            try:
                a = int(float(r["age"]))
                if 18 <= a <= 120:
                    age = a
            except Exception:
                pass
        records.append(
            {
                "ac_no": ac_no,
                "phone": digits,
                "name": name,
                "village_id": village_id,
                "fathers_name": str(r.get("fathers_name") or "").strip() or None,
                "age": age,
                "EPIC_ID": str(r.get("EPIC_ID") or "").strip() or None,
                "social_media": str(r.get("social_media") or "").strip() or None,
                "caste": str(r.get("caste") or "").strip() or None,
            }
        )

    inserted = 0
    if records:
        stmt = pg_insert(SamparkSutra).values(records).on_conflict_do_nothing(index_elements=["phone"])
        res = await session.execute(stmt)
        inserted = res.rowcount or 0
        await session.commit()

    return {
        "processed": len(records),
        "inserted": inserted,
        "skipped_invalid": skipped,
        "duplicates_ignored": len(records) - inserted,
    }
