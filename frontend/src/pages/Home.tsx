/** ホームの入口。ホームの作り直し（docs/design-home-redesign.md）の新しいホームだけ。
 *  旧い画面（Dashboard）と設定の切り替えは消した。保存済みの設定に旧い画面を選んだ値（newHome: false）が残っていても読まない（常に新しいホーム）。 */
import { lazy, Suspense } from "react";

const NewHomePage = lazy(() => import("../features/home/NewHome"));

export default function HomeRoute() {
  return <Suspense fallback={null}><NewHomePage /></Suspense>;
}
