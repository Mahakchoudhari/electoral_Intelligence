import { Link } from "react-router-dom";

export default function Breadcrumbs({ items = [] }) {
  return (
    <nav className="ra-breadcrumbs" aria-label="Breadcrumb">
      {items.map((item, idx) => {
        const isLast = idx === items.length - 1;
        return (
          <span className="ra-breadcrumb-item" key={`${item.label}-${idx}`}>
            {idx > 0 && <span aria-hidden="true">/</span>}
            {item.to && !isLast ? (
              <Link to={item.to} className="ra-breadcrumb-link">
                {item.label}
              </Link>
            ) : (
              <span className={isLast ? "ra-breadcrumb-current" : ""} aria-current={isLast ? "page" : undefined}>{item.label}</span>
            )}
          </span>
        );
      })}
    </nav>
  );
}
