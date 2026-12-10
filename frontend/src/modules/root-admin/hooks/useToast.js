import { createContext, useContext } from "react";

export const ToastContext = createContext(null);

export function useRootAdminToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error("useRootAdminToast must be used within RootAdminToastProvider");
  }
  return ctx;
}
