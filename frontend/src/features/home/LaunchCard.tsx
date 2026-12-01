/** ⑦ 入口: よく使う 8 画面（並びは固定）と Add-on の状態の点。権限・機能が無い画面は出さない。 */
import { Link } from "react-router-dom";
import { useHomeSummary, type HomeSummary } from "../../api/homeSummary";
import { useNavigationCandidates } from "../../navigationEntries";
import { HomeIcon, type HomeIconName } from "./icons";
import { HomeCard, StatusDot, type DotTone } from "./parts";

const LAUNCH: { to: string; label: string; icon: HomeIconName }[] = [
  { to: "/assistant", label: "AI Assistant", icon: "chat" },
  { to: "/opencode-v2", label: "OpenCode", icon: "code" },
  { to: "/commander", label: "Nexarch", icon: "team" },
  { to: "/terminal", label: "Terminal", icon: "term" },
  { to: "/models", label: "Models", icon: "chip" },
  { to: "/knowledge", label: "Knowledge", icon: "book" },
  { to: "/patents", label: "Patent", icon: "patent" },
  { to: "/news", label: "News", icon: "news" },
];
const selectAddons = (s: HomeSummary) => s.sections.addons;
const addonTone = (state: string): DotTone => (state === "healthy" ? "ok" : state === "enabling" || state === "setup_required" || state === "degraded" || state === "installed_disabled" ? "wait" : "err");

export function LaunchCard() {
  const { visibleNav } = useNavigationCandidates();
  const allowed = new Set(visibleNav.map((n) => n.to));
  const addons = useHomeSummary(selectAddons).data;
  return (
    <HomeCard title="入口" titleId="h-go" index={6} className="hm-go" testId="home-launch">
      <div className="hm-launch">
        {LAUNCH.filter((l) => allowed.has(l.to)).map((l) => (
          <Link key={l.to} to={l.to} className="hm-lz"><HomeIcon name={l.icon} /><span>{l.label}</span></Link>
        ))}
      </div>
      {addons && addons.items.length > 0 && (
        <div className="hm-addons" data-testid="home-addons">
          <span className="k">Add-on</span>
          {addons.items.map((a) => <span key={a.id} className="hm-ad" title={`${a.name}: ${a.state}`}><StatusDot tone={addonTone(a.state)} />{a.name}</span>)}
        </div>
      )}
    </HomeCard>
  );
}
