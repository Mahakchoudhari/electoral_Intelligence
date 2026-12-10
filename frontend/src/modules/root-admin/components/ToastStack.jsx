import { useRootAdminToast } from "../hooks/useToast.js";
import { IconX } from "./RootAdminIcons.jsx";

export default function ToastStack() {
  const { toasts, dismissToast } = useRootAdminToast();
  if (!toasts.length) return null;

  return (
    <div className="ra-toast-stack" role="status" aria-live="polite">
      {toasts.map((toast) => (
        <div key={toast.id} className={`ra-toast is-${toast.type || "success"}`}>
          <div>
            {toast.title && <strong style={{ display: "block", marginBottom: "2px" }}>{toast.title}</strong>}
            <span>{toast.message}</span>
          </div>
          <button
            type="button"
            onClick={() => dismissToast(toast.id)}
            aria-label="Dismiss notification"
            style={{
              background: "transparent",
              border: "none",
              color: "#94a3b8",
              cursor: "pointer",
              padding: "2px",
            }}
          >
            <IconX size={14} />
          </button>
        </div>
      ))}
    </div>
  );
}
