import { Component } from "react";

/**
 * Top-level error boundary to prevent unhandled portal render exceptions
 * from blanking the entire application shell.
 */
export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: "" };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      message: error?.message || "An unexpected UI error occurred.",
    };
  }

  render() {
    if (this.state.hasError) {
      return (
        <main
          style={{
            minHeight: "100dvh",
            display: "grid",
            placeItems: "center",
            padding: "24px",
            background: "#f8fafc",
            color: "#0f172a",
            fontFamily: "Inter, system-ui, sans-serif",
          }}
        >
          <section
            style={{
              maxWidth: "480px",
              width: "100%",
              padding: "28px",
              borderRadius: "14px",
              background: "#ffffff",
              border: "1px solid #e2e8f0",
              boxShadow: "0 12px 30px rgba(15, 23, 42, 0.08)",
            }}
          >
            <div style={{ fontSize: "11px", fontWeight: 700, letterSpacing: "0.12em", color: "#dc2626" }}>
              PORTAL ERROR
            </div>
            <h1 style={{ margin: "10px 0 8px", fontSize: "22px" }}>Something went wrong</h1>
            <p style={{ margin: "0 0 18px", color: "#475569", lineHeight: 1.55 }}>{this.state.message}</p>
            <button
              type="button"
              onClick={() => window.location.reload()}
              style={{
                border: "none",
                borderRadius: "8px",
                padding: "10px 16px",
                background: "#173b5d",
                color: "#ffffff",
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              Reload application
            </button>
          </section>
        </main>
      );
    }

    return this.props.children;
  }
}
