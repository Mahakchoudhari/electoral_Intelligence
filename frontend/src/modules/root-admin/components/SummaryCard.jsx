export default function SummaryCard({ label, value, meta, badge, selected = false }) {
  return (
    <div className={`ra-stat-card${selected ? " is-selected" : ""}`} data-selected={selected || undefined}>
      <div className="ra-stat-label">
        <span>{label}</span>
        {badge}
      </div>
      <div className="ra-stat-value">{value}</div>
      {meta ? <div className="ra-stat-meta">{meta}</div> : null}
    </div>
  );
}
