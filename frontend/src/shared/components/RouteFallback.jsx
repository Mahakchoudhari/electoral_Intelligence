export default function RouteFallback({ label = "Loading portal..." }) {
  return (
    <div
      style={{
        minHeight: "100dvh",
        display: "grid",
        placeItems: "center",
        background: "#f4f7fb",
        color: "#18334b",
        fontFamily: "Inter, system-ui, sans-serif",
      }}
      role="status"
      aria-live="polite"
    >
      <div style={{ textAlign: "center" }}>
        <div
          style={{
            width: "44px",
            height: "44px",
            margin: "0 auto 14px",
            borderRadius: "12px",
            background: "#173b5d",
            color: "#ffffff",
            display: "grid",
            placeItems: "center",
            fontWeight: 800,
            fontSize: "15px",
            letterSpacing: "0.04em",
          }}
        >
          EI
        </div>
        <div style={{ fontSize: "14px", fontWeight: 600 }}>{label}</div>
      </div>
    </div>
  );
}
