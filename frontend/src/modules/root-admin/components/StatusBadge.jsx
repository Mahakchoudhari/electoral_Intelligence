export default function StatusBadge({ tone = "neutral", children }) {
  return <span className={`ra-badge ra-badge-${tone}`}>{children}</span>;
}
