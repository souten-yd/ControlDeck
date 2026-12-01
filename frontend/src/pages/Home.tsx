/** ホームの入口。既定は新しいホーム（ホームの作り直し 段 4）。設定 → 表示「新しいホーム」を切にした端末だけ今までのホーム（Dashboard）。
 *  設定の切り替えと旧い画面（Dashboard.tsx）は 1 リリースだけ残し、次の版で消す（docs/design-home-redesign.md 6 章）。 */
import { lazy, Suspense } from "react";
import DashboardPage from "./Dashboard";
import { useUxPrefs } from "../stores/uxPrefs";

const NewHomePage = lazy(() => import("../features/home/NewHome"));

export default function HomeRoute() {
  const newHome = useUxPrefs((s) => s.newHome);
  if (!newHome) return <DashboardPage />;
  return <Suspense fallback={null}><NewHomePage /></Suspense>;
}
