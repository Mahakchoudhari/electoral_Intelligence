/**
 * Bulk import staging — mock-backed until Phase 8 live APIs.
 */

import {
  getMockState,
  mutateMockState,
  nextNumericId,
  recordAuditEntry,
  withSimulatedDelay,
} from "../../mocks/mockRepository.js";

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

export async function commitMockImport({ election_id, source_file, kind, previewRows, summary }) {
  return withSimulatedDelay(() => {
    const s = getMockState();
    const batchId = nextNumericId(s.importBatches, "batch_id");
    const now = new Date().toISOString();

    const batch = {
      batch_id: batchId,
      election_id: Number(election_id || s.elections[0]?.election_id || 1),
      source_file: source_file || "demo_upload.csv",
      started_at: now,
      completed_at: now,
      status: summary.failed > 0 ? "COMPLETED_WITH_WARNINGS" : "COMPLETED",
      total_rows: summary.total,
      imported_rows: summary.valid,
      failed_rows: summary.failed,
    };

    mutateMockState((draft) => {
      draft.importBatches.unshift(batch);
      if (Array.isArray(previewRows)) {
        const firstStagingId = nextNumericId(draft.stagingRows, "staging_id");
        previewRows.forEach((row, index) => {
          draft.stagingRows.unshift({
            staging_id: firstStagingId + index,
            batch_id: batchId,
            source_file: batch.source_file,
            ac_no: String(row.ac_no ?? ""),
            ac_name: String(row.ac_name ?? ""),
            booth_no: String(row.booth_no ?? ""),
            village_code: row.village_code ? String(row.village_code) : null,
            village: row.village ? String(row.village) : null,
            ward_name: row.ward_name ? String(row.ward_name) : null,
            area_type: String(row.area_type || "UNKNOWN"),
            station_name_raw: String(row.station_name || row.name || ""),
            station_name_norm: String(row.station_name || row.name || "").toUpperCase(),
            village_confidence: row.errors?.length ? "0.40" : "0.95",
            electors: row.electors == null ? null : String(row.electors),
            votes_polled: row.votes_polled == null ? null : String(row.votes_polled),
            valid_votes: row.valid_votes == null ? null : String(row.valid_votes),
            votes_itemised: null,
            votes_other_nota: null,
            matched_ps_id: null,
            match_status: row.errors?.length ? "ERROR" : "MATCHED",
            match_confidence: row.errors?.length ? 0.4 : 0.95,
            validation_error: row.errors?.length ? row.errors.join("; ") : null,
            source_line: row.source_line ?? index + 1,
          });
        });
      }
    });

    recordAuditEntry({
      action: "IMPORT_BATCH_COMMIT",
      entity_type: "import_batch",
      entity_id: batchId,
      entity_label: batch.source_file,
      previous_value: null,
      updated_value: { kind, ...summary, status: batch.status },
      status: summary.failed > 0 ? "WARNING" : "SUCCESS",
      notes: `Simulated ${kind.toUpperCase()} import confirmation (no backend upload performed).`,
    });

    return clone(batch);
  });
}
