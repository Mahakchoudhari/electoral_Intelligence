import { lazy } from "react";
import { Route, Routes } from "react-router-dom";
import RootAdminLayout from "../layouts/RootAdminLayout.jsx";

const DashboardPage = lazy(() => import("../pages/dashboard/DashboardPage.jsx"));
const UsersPage = lazy(() => import("../pages/users/UsersPage.jsx"));
const UserDetailPage = lazy(() => import("../pages/users/UserDetailPage.jsx"));
const DistrictsPage = lazy(() => import("../pages/geography/DistrictsPage.jsx"));
const ConstituenciesPage = lazy(() => import("../pages/geography/ConstituenciesPage.jsx"));
const VillagesPage = lazy(() => import("../pages/geography/VillagesPage.jsx"));
const LocalityGeometryPage = lazy(() => import("../pages/geography/LocalityGeometryPage.jsx"));
const AdminEntityBoundaryEditorPage = lazy(
  () => import("../pages/geography/AdminEntityBoundaryEditorPage.jsx")
);
const BoundariesPage = lazy(() => import("../pages/gis/BoundariesPage.jsx"));
const BoundaryEditorPage = lazy(() => import("../pages/gis/BoundaryEditorPage.jsx"));
const GisIntegrityPage = lazy(() => import("../pages/gis-integrity/GisIntegrityPage.jsx"));
const PollingStationsPage = lazy(() => import("../pages/polling/PollingStationsPage.jsx"));
const ElectionBoothsPage = lazy(() => import("../pages/polling/ElectionBoothsPage.jsx"));
const PollingIdentityPage = lazy(() => import("../pages/polling-identity/PollingIdentityPage.jsx"));
const ElectionsPage = lazy(() => import("../pages/elections/ElectionsPage.jsx"));
const ElectionDetailPage = lazy(() => import("../pages/elections/ElectionDetailPage.jsx"));
const PartiesPage = lazy(() => import("../pages/parties/PartiesPage.jsx"));
const CandidatesPage = lazy(() => import("../pages/candidates/CandidatesPage.jsx"));
const ResultsPage = lazy(() => import("../pages/results/ResultsPage.jsx"));
const ImportsPage = lazy(() => import("../pages/imports/ImportsPage.jsx"));
const DataQualityPage = lazy(() => import("../pages/data-quality/DataQualityPage.jsx"));
const AuditLogsPage = lazy(() => import("../pages/audit-logs/AuditLogsPage.jsx"));
const SettingsPage = lazy(() => import("../pages/settings/SettingsPage.jsx"));
const RootAdminNotFoundPage = lazy(() => import("../pages/RootAdminNotFoundPage.jsx"));

export default function RootAdminRoutes() {
  return (
    <Routes>
      <Route element={<RootAdminLayout />}>
        <Route index element={<DashboardPage />} />
        <Route path="users" element={<UsersPage />} />
        <Route path="users/:id" element={<UserDetailPage />} />
        <Route path="geography/districts" element={<DistrictsPage />} />
        <Route
          path="geography/districts/:code/boundary"
          element={<AdminEntityBoundaryEditorPage entityType="district" />}
        />
        <Route path="geography/constituencies" element={<ConstituenciesPage />} />
        <Route
          path="geography/constituencies/:acNo/boundary"
          element={<AdminEntityBoundaryEditorPage entityType="ac" />}
        />
        <Route path="geography/villages" element={<VillagesPage />} />
        <Route path="geography/villages/:id/geometry" element={<LocalityGeometryPage />} />
        <Route path="geography/boundaries" element={<BoundariesPage />} />
        <Route path="geography/boundaries/:id/edit" element={<BoundaryEditorPage />} />
        <Route path="gis-integrity" element={<GisIntegrityPage />} />
        <Route path="polling/stations" element={<PollingStationsPage />} />
        <Route path="polling/booths" element={<ElectionBoothsPage />} />
        <Route path="polling/identity" element={<PollingIdentityPage />} />
        <Route path="elections" element={<ElectionsPage />} />
        <Route path="elections/:id" element={<ElectionDetailPage />} />
        <Route path="parties" element={<PartiesPage />} />
        <Route path="candidates" element={<CandidatesPage />} />
        <Route path="results" element={<ResultsPage />} />
        <Route path="imports" element={<ImportsPage />} />
        <Route path="data-quality" element={<DataQualityPage />} />
        <Route path="audit-logs" element={<AuditLogsPage />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<RootAdminNotFoundPage />} />
      </Route>
    </Routes>
  );
}
