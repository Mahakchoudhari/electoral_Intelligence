import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { ROUTES } from "../../../app/router/routes.js";
import {
  clearAnalyticsAdminSession,
  readAnalyticsAdminSession,
} from "../../../shared/auth/sessionKeys.js";
import RouteFallback from "../../../shared/components/RouteFallback.jsx";
import AnalyticsLoginScreen from "../components/AnalyticsLoginScreen.jsx";
import Chatbot from "../components/Chatbot.jsx";
import LandingDashboard from "./LandingDashboard.jsx";

const GisExplorerPage = lazy(() => import("./GisExplorerPage.jsx"));

function buildGisQuery({ districtCode, acNo, village, year }) {
  const params = new URLSearchParams();
  if (districtCode) params.set("district", String(districtCode));
  if (acNo) params.set("ac", String(acNo));
  if (village) params.set("village", String(village));
  if (year) params.set("year", String(year));
  const query = params.toString();
  return query ? `?${query}` : "";
}

export default function AnalyticsPortal() {
  const location = useLocation();
  const navigate = useNavigate();

  const [authAdmin, setAuthAdmin] = useState(() => readAnalyticsAdminSession());
  const [landingContext, setLandingContext] = useState(() => {
    const params = new URLSearchParams(location.search);
    return {
      districtCode: params.get("district") || "",
      districtName: "",
      acNo: params.get("ac") || "",
      village: params.get("village") || "",
      electionYear: params.get("year") || "2022",
    };
  });
  const [gisContext, setGisContext] = useState({
    districtCode: "",
    districtName: "",
    acNo: "",
    village: "",
    electionYear: "2022",
    loading: false,
    hasInsightPanel: false,
  });
  const [chatbotNavRequest, setChatbotNavRequest] = useState(null);
  const chatbotNonceRef = useRef(0);

  const isGisRoute = location.pathname.toLowerCase().startsWith(ROUTES.analyticsGis);

  useEffect(() => {
    document.title = isGisRoute
      ? "Electoral Intelligence | GIS Explorer"
      : "Electoral Intelligence | Analytics";
  }, [isGisRoute]);

  const handleAdminLogout = useCallback(() => {
    clearAnalyticsAdminSession();
    setAuthAdmin(null);
  }, []);

  const handleOpenGIS = useCallback(
    (acNo, villageId, year, districtCode) => {
      const searchStr = buildGisQuery({
        districtCode,
        acNo,
        village: villageId,
        year,
      });
      setLandingContext((prev) => ({
        ...prev,
        districtCode: districtCode ? String(districtCode) : "",
        acNo: acNo ? String(acNo) : "",
        village: villageId ? String(villageId) : "",
        electionYear: year ? String(year) : prev.electionYear,
      }));
      navigate(`${ROUTES.analyticsGis}${searchStr}`);
    },
    [navigate]
  );

  const handleOpenLanding = useCallback(
    (gisSelection) => {
      if (gisSelection) {
        setLandingContext((prev) => ({
          ...prev,
          districtCode: gisSelection.districtCode || "",
          acNo: gisSelection.acNo || "",
          village: gisSelection.village || "",
          electionYear: gisSelection.electionYear || prev.electionYear || "2022",
        }));
      }
      navigate(ROUTES.analytics);
    },
    [navigate]
  );

  const handleChatbotNavigateGIS = useCallback(
    (gisTarget) => {
      if (!gisTarget || !gisTarget.district_code) return;
      const distCode = String(gisTarget.district_code);
      const acNo = gisTarget.ac_no ? String(gisTarget.ac_no) : "";
      const villageName = gisTarget.village_name ? String(gisTarget.village_name) : "";
      const villageId =
        gisTarget.village_id !== null && gisTarget.village_id !== undefined
          ? String(gisTarget.village_id)
          : "";
      const villageDisplay = gisTarget.level === "village" ? villageName || villageId : "";
      const year = gisTarget.election_year ? String(gisTarget.election_year) : "";

      const searchStr = buildGisQuery({
        districtCode: distCode,
        acNo,
        village: villageDisplay,
        year,
      });

      chatbotNonceRef.current += 1;
      setChatbotNavRequest({
        target: gisTarget,
        nonce: chatbotNonceRef.current,
      });

      navigate(`${ROUTES.analyticsGis}${searchStr}`);
    },
    [navigate]
  );

  if (!authAdmin) {
    return <AnalyticsLoginScreen onLoginSuccess={(adminData) => setAuthAdmin(adminData)} />;
  }

  // Legacy ?view=gis query bookmark support on /analytics
  const urlParams = new URLSearchParams(location.search);
  if (!isGisRoute && urlParams.get("view") === "gis") {
    return <Navigate to={`${ROUTES.analyticsGis}${location.search}`} replace />;
  }

  const chatbotSelectedAC = isGisRoute ? gisContext.acNo : landingContext.acNo;
  const chatbotSelectedDistrictCode = isGisRoute
    ? gisContext.districtCode
    : landingContext.districtCode;
  const chatbotSelectedDistrictName = isGisRoute
    ? gisContext.districtName
    : landingContext.districtName;
  const chatbotSelectedVillage = isGisRoute ? gisContext.village : landingContext.village;
  const chatbotSelectedYear = isGisRoute
    ? gisContext.electionYear || "2022"
    : landingContext.electionYear;

  return (
    <>
      <Routes>
        <Route
          index
          element={
            <LandingDashboard
              onOpenGIS={handleOpenGIS}
              onSelectionChange={setLandingContext}
              initialAC={landingContext.acNo}
              initialVillage={landingContext.village}
              initialElectionYear={landingContext.electionYear || "2022"}
              initialDistrictCode={landingContext.districtCode}
              authAdmin={authAdmin}
              onLogout={handleAdminLogout}
            />
          }
        />
        <Route
          path="dashboard"
          element={<Navigate to={`${ROUTES.analytics}${location.search}`} replace />}
        />
        <Route
          path="gis/*"
          element={
            <Suspense fallback={<RouteFallback label="Loading GIS Explorer..." />}>
              <GisExplorerPage
                authAdmin={authAdmin}
                onLogout={handleAdminLogout}
                onOpenLanding={handleOpenLanding}
                onContextChange={setGisContext}
                chatbotNavRequest={chatbotNavRequest}
              />
            </Suspense>
          }
        />
        <Route path="*" element={<Navigate to={ROUTES.analytics} replace />} />
      </Routes>

      <Chatbot
        selectedAC={chatbotSelectedAC}
        selectedDistrictCode={chatbotSelectedDistrictCode}
        selectedDistrictName={chatbotSelectedDistrictName}
        selectedVillage={chatbotSelectedVillage}
        selectedElectionYear={chatbotSelectedYear}
        isGisView={isGisRoute && !gisContext.loading}
        hasInsightPanel={isGisRoute && gisContext.hasInsightPanel}
        onNavigateGIS={handleChatbotNavigateGIS}
        onSelectAC={(ac) => {
          if (!isGisRoute) {
            handleOpenGIS(String(ac), "", chatbotSelectedYear, chatbotSelectedDistrictCode);
          } else {
            chatbotNonceRef.current += 1;
            setChatbotNavRequest({ target: null, nonce: chatbotNonceRef.current });
          }
        }}
        onSelectDistrict={(dist) => {
          if (!isGisRoute) {
            handleOpenGIS("", "", chatbotSelectedYear, String(dist));
          } else {
            chatbotNonceRef.current += 1;
            setChatbotNavRequest({ target: null, nonce: chatbotNonceRef.current });
          }
        }}
      />
    </>
  );
}
