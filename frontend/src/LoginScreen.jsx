import React, { useState } from "react";
import "./Login.css";
import { IconShieldCheck, IconAlertTriangle, IconLock } from "./Icons";

export default function LoginScreen({ onLoginSuccess }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const handleLogin = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);

    try {
      const customApi = (import.meta.env.VITE_API_URL || import.meta.env.VITE_CALLER_API_URL || "").replace(/\/+$/, "");
      const customGql = (import.meta.env.VITE_GRAPHQL_API || "").replace(/\/graphql\/?$/, "").replace(/\/+$/, "");
      const base = customApi || customGql;

      const isLocal = typeof window !== "undefined" && (window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1");

      const endpoints = [];
      if (base) {
        endpoints.push(`${base}/api/auth/login`);
        endpoints.push(`${base}/api/caller/login`);
      } else if (isLocal) {
        endpoints.push("http://127.0.0.1:8000/api/auth/login");
        endpoints.push("http://127.0.0.1:8001/api/caller/login");
      }
      endpoints.push("/api/auth/login");
      endpoints.push("/api/caller/login");

      let result = null;
      let lastErr = null;

      for (const url of endpoints) {
        try {
          const res = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username: username.trim(), password }),
          });
          if (res.ok) {
            result = await res.json();
            break;
          } else {
            const data = await res.json().catch(() => ({}));
            lastErr = data.detail || `Sign in failed (${res.status})`;
            if (res.status === 401 || res.status === 403) break;
          }
        } catch (fetchErr) {
          lastErr = fetchErr.message;
        }
      }

      if (!result) {
        if (lastErr && lastErr.toLowerCase().includes("failed to fetch")) {
          throw new Error(
            "Failed to fetch backend API. In production, configure VITE_API_URL in your deployment settings to point to your backend API URL, and verify backend CORS allows this domain."
          );
        }
        throw new Error(lastErr || "Incorrect username or password");
      }

      // Enforce: only let the admins view it!
      if (result.role !== "admin") {
        throw new Error("Access denied. Only administrators are authorized to access this dashboard.");
      }

      sessionStorage.setItem("gis-admin-token", result.access_token || "admin-session");
      sessionStorage.setItem("gis-admin-user", result.username || username);
      sessionStorage.setItem("gis-admin-role", result.role);

      onLoginSuccess({
        token: result.access_token,
        username: result.username || username,
        role: result.role,
      });
    } catch (err) {
      setError(err.message || "Failed to sign in. Please verify your credentials.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="caller-login-page">
      <section className="caller-login-card">
        <div className="caller-login-content">
          <div className="caller-brand-row">
            <div className="caller-brand-mark" aria-label="Electoral Intelligence logo">
              <svg viewBox="0 0 64 64" fill="none" aria-hidden="true">
                <path d="M12 27h40v27H12z" fill="#F5DE9C" stroke="#F5DE9C" strokeWidth="2" strokeLinejoin="round"/>
                <path d="M9 26 32 11l23 15H9Z" stroke="#F5DE9C" strokeWidth="3" strokeLinejoin="round"/>
                <path d="M20 29v18m12-18v18m12-18v18M8 55h48" stroke="#16452F" strokeWidth="4" strokeLinecap="round"/>
                <path d="m26 9 6-4 6 4" stroke="#F5DE9C" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"/>
              </svg>
            </div>
            <div className="caller-brand-title"><strong>Electoral Intelligence</strong><span>GIS &amp; Election Analytics</span></div>
          </div>
          <div className="caller-kicker"><span className="admin-badge-dot" /> SECURE ADMIN PORTAL</div>
          <h1>Welcome back<span className="caller-title-dot">.</span></h1>
          <p className="caller-login-copy">Sign in to manage electoral insights, assembly demarcations and booth-level intelligence.</p>
          <form onSubmit={handleLogin} className="caller-login-form">
            <label htmlFor="admin-username">Username</label>
            <div className="caller-input-wrap">
              <svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="8" r="3.5" stroke="currentColor" strokeWidth="1.8"/><path d="M5.5 20c.2-4 2.4-6 6.5-6s6.3 2 6.5 6" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/></svg>
              <input id="admin-username" type="text" autoComplete="username" minLength={2} maxLength={100} placeholder="Enter admin username" value={username} onChange={(e) => setUsername(e.target.value)} required />
            </div>
            <label htmlFor="admin-password">Password</label>
            <div className="caller-input-wrap">
              <IconLock size={19} />
              <input id="admin-password" type="password" autoComplete="current-password" minLength={1} placeholder="Enter your password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            </div>
            {error && <div className="caller-error" role="alert"><IconAlertTriangle size={15} /><span>{error}</span></div>}
            <button type="submit" className="caller-primary" disabled={busy}><span>{busy ? "Signing in…" : "Sign in to Dashboard"}</span><span aria-hidden="true">→</span></button>
          </form>
          <div className="caller-admin-restricted-note"><IconShieldCheck size={18} /><span>Authorized administrators only. Your access is protected by secure authentication.</span></div>
          <div className="caller-login-footer">© Electoral Intelligence · Secure access</div>
        </div>
      </section>
      <aside className="caller-login-aside">
        <div className="caller-aside-inner">
          <span className="caller-aside-kicker"><span className="caller-live-dot" /> GEOSPATIAL &amp; FIELD INTELLIGENCE</span>
          <div className="caller-election-art" aria-hidden="true">
            <svg viewBox="0 0 680 380" fill="none" xmlns="http://www.w3.org/2000/svg">
              <defs><linearGradient id="ballotPaper" x1="0" y1="0" x2="1" y2="1"><stop stopColor="#FFF7DD"/><stop offset="1" stopColor="#E9D49D"/></linearGradient><linearGradient id="boxFace" x1="0" y1="0" x2="1" y2="1"><stop stopColor="#EBCB78"/><stop offset="1" stopColor="#BC8D3D"/></linearGradient></defs>
              <circle cx="335" cy="175" r="162" stroke="#E9C978" strokeOpacity=".16"/><circle cx="335" cy="175" r="127" stroke="#E9C978" strokeOpacity=".18" strokeDasharray="5 10"/>
              <path d="M35 280c118-62 190-55 293 0 115 61 210 30 318-24" stroke="#D8B665" strokeOpacity=".2" strokeWidth="2"/>
              <path d="M50 305c118-62 190-55 293 0 115 61 210 30 318-24" stroke="#D8B665" strokeOpacity=".12" strokeWidth="2"/>
              <g transform="translate(203 46) rotate(-9 129 115)"><rect x="92" y="2" width="135" height="168" rx="12" fill="url(#ballotPaper)" stroke="#FFF4D1" strokeWidth="3"/><rect x="111" y="25" width="94" height="12" rx="5" fill="#2C6948" fillOpacity=".65"/><path d="M115 62h55M115 86h55M115 110h55" stroke="#3E6D51" strokeOpacity=".6" strokeWidth="7" strokeLinecap="round"/><rect x="180" y="52" width="26" height="26" rx="5" stroke="#2C6948" strokeWidth="3"/><path d="m186 64 6 6 11-14" stroke="#23814C" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round"/></g>
              <g transform="translate(191 182)"><path d="M20 24h270l-18 128H38L20 24Z" fill="url(#boxFace)" stroke="#FFE8A9" strokeWidth="4" strokeLinejoin="round"/><path d="M7 24h297L277 0H35L7 24Z" fill="#F9E5A9" stroke="#FFE9AF" strokeWidth="3" strokeLinejoin="round"/><path d="M120 11h76" stroke="#315D40" strokeWidth="7" strokeLinecap="round"/><rect x="120" y="60" width="70" height="57" rx="12" fill="#1C5639" fillOpacity=".88"/><path d="m138 88 15 14 23-29" stroke="#FBE9B8" strokeWidth="8" strokeLinecap="round" strokeLinejoin="round"/></g>
              <g stroke="#F4D487" strokeWidth="3" strokeLinecap="round"><path d="M129 75v17M120 83h18M530 80v17M521 88h18M547 235v17M538 243h18"/></g>
              <circle cx="118" cy="204" r="4" fill="#F4D487"/><circle cx="555" cy="143" r="5" fill="#F4D487"/>
            </svg>
          </div>
          <h2>Smarter elections.<br/><em>Stronger insights.</em></h2>
          <p>One secure workspace for constituency analytics, booth intelligence and GIS-powered decision making.</p>
          <div className="caller-feature-row"><span><IconShieldCheck size={17} /> Secure Access</span><span><span className="caller-feature-icon">◎</span> GIS Intelligence</span><span><span className="caller-feature-icon">▥</span> Booth Analytics</span></div>
        </div>
        <div className="aside-orbit orbit-one" /><div className="aside-orbit orbit-two" />
      </aside>
    </main>
  );
}
