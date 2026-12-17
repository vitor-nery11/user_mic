import { MobileMic } from "./pages/MobileMic";
import { PcDashboard } from "./pages/PcDashboard";

export function App() {
  const path = window.location.pathname;
  if (path.startsWith("/pc")) {
    return <PcDashboard />;
  }
  return <MobileMic />;
}
