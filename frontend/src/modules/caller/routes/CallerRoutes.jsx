import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { ROUTES } from "../../../app/router/routes.js";
import CallerPortal from "../pages/CallerPortal.jsx";

export default function CallerRoutes() {
  const location = useLocation();
  return (
    <Routes>
      <Route index element={<CallerPortal />} />
      <Route path="workspace" element={<CallerPortal />} />
      <Route path="admin/*" element={<CallerPortal />} />
      <Route path="*" element={<Navigate to={`${ROUTES.caller}${location.search}`} replace />} />
    </Routes>
  );
}
