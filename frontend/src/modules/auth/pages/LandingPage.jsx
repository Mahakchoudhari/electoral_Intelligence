import { Link } from "react-router-dom";
import { ROUTES } from "../../../app/router/routes.js";
import "../styles/LandingPage.css";

const PORTAL_OPTIONS = [
  {
    key: "caller",
    title: "Caller Workspace",
    description:
      "Access your assigned voter & Sampark Sutra roster, log outreach calls, and update village records.",
    cta: "Sign in as Caller",
    to: `${ROUTES.login}?next=${encodeURIComponent(ROUTES.callerWorkspace)}`,
    icon: "📞",
    variant: "landing-card--caller",
  },
  {
    key: "caller-admin",
    title: "Caller Admin",
    description:
      "Monitor caller activity, review call logs & feedback, and manage outreach operations.",
    cta: "Sign in as Caller Admin",
    to: `${ROUTES.login}?next=${encodeURIComponent(ROUTES.callerAdmin)}`,
    icon: "🛡️",
    variant: "landing-card--admin",
  },
  {
    key: "analytics",
    title: "Analytics Dashboard",
    description:
      "Explore constituency-level electoral intelligence, GIS maps, booth results, and voter insights.",
    cta: "Sign in to Analytics",
    to: `${ROUTES.login}?next=${encodeURIComponent(ROUTES.analytics)}`,
    icon: "📊",
    variant: "landing-card--analytics",
  },
];

export default function LandingPage() {
  return (
    <main className="landing-shell">
      <div className="landing-container">
        <header className="landing-header">
          <div className="landing-badge">
            <span className="landing-badge-dot" aria-hidden="true" />
            Electoral Intelligence Platform
          </div>
          <h1 className="landing-title">Choose how you want to sign in</h1>
          <p className="landing-subtitle">
            Select your workspace below to continue to the secure sign-in portal.
          </p>
        </header>

        <section className="landing-grid" aria-label="Portal sign-in options">
          {PORTAL_OPTIONS.map((option) => (
            <Link
              key={option.key}
              to={option.to}
              className={`landing-card ${option.variant}`}
            >
              <div>
                <div className="landing-card-icon" aria-hidden="true">
                  {option.icon}
                </div>
                <h2 className="landing-card-title">{option.title}</h2>
                <p className="landing-card-desc">{option.description}</p>
              </div>
              <span className="landing-card-cta">
                {option.cta} <span aria-hidden="true">→</span>
              </span>
            </Link>
          ))}
        </section>
      </div>

      <footer className="landing-footer">
        Electoral Intelligence · Authorized Personnel Only
      </footer>
    </main>
  );
}
