/**
 * Browser-only download helper for exporting synthetic CSV / JSON files.
 */
export function downloadBlobFile(content, filename, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export function exportRowsAsCsv(rows, columns, filename) {
  const escapeCell = (val) => {
    const str = val === null || val === undefined ? "" : String(val);
    if (/[",\r\n]/.test(str)) {
      return `"${str.replace(/"/g, '""')}"`;
    }
    return str;
  };
  const header = columns.map((c) => escapeCell(c.label)).join(",");
  const lines = rows.map((row) =>
    columns.map((c) => escapeCell(typeof c.getValue === "function" ? c.getValue(row) : row[c.key])).join(",")
  );
  downloadBlobFile([header, ...lines].join("\n"), filename, "text/csv;charset=utf-8");
}

export function exportJsonFile(data, filename) {
  downloadBlobFile(JSON.stringify(data, null, 2), filename, "application/json");
}
