/** ホームの入口。設定 → 表示「新しいホーム」が入なら新しい画面、切なら今までのホーム（Dashboard）。
 *  段 3 の戻し方は設定を切ること。段 4 で新しい画面を既定にして、Dashboard.tsx を消す（docs/design-home-redesign.md 6 章）。 */
import { lazy, Suspense } from "react";
import DashboardPage from "./Dashboard";
import { useUxPrefs } from "../stores/uxPrefs";

const NewHomePage = lazy(() => import("../features/home/NewHome"));

export default function HomeRoute() {
  const newHome = useUxPrefs((s) => s.newHome);
  if (!newHome) return <DashboardPage />;
  return <Suspense fallback={null}><NewHomePage /></Suspense>;
}
