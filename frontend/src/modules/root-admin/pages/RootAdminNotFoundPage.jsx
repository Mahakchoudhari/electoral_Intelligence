import { Link, useLocation } from "react-router-dom";

export default function RootAdminNotFoundPage() {
  const location = useLocation();
  return (
    <div className="ra-page">
      <div className="ra-card">
        <div className="ra-state-box">
          <span className="ra-badge ra-badge-danger">404 · ROOT ADMIN ROUTE NOT FOUND</span>
          <h3>Console section not found</h3>
          <p>
            The path <span className="ra-code">{location.pathname}</span> does not match any active Root Admin module.
          </p>
          <div style={{ display: "flex", gap: "8px", marginTop: "6px" }}>
            <Link to="/root-admin" className="ra-btn ra-btn-primary">
              Return to Dashboard
            </Link>
            <Link to="/root-admin/users" className="ra-btn">
              Open Users & Roles
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}
