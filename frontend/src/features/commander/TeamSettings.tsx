/** チームの詳細の「設定」タブ（案 E の段 2）。作り直す前はチームの「…」に 18 項目が 1 列に並んでいた物を、見出しと説明つきで並べる。
 *
 * - 入り切りはスイッチ（今の値が見える）。作り直す前は「今の値（押すとこうなる）」という名前のメニューで、押すとすぐ変わった。
 * - 見出し: 進め方／守り／通知（ここまでが普段）・担い手／上限と並列（エキスパート）・危ない操作。
 * - 危ない操作（片付ける・削除・閉じたチームを切にする）は確認つき。 */
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { closeTeam, setTeamNotify, updateTeam, type Team } from "../../api/commander";
import { ConfirmDialog, secondaryButtonClass } from "../../components/ui";
import { useToasts } from "../../stores";
import { endpointText } from "./TeamRoles";

export interface TeamSheetOpeners {
  brief: () => void; leader: () => void; roles: () => void; members: () => void; fallback: () => void; parallel: () => void;
  task: () => void; remove: () => void; handoff: (taskId: number) => void;
}

/** スイッチ（今の値が見える入り切り）。 */
export function Switch({ checked, onChange, label, disabled = false }: { checked: boolean; onChange: (next: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled} onClick={() => onChange(!checked)}
      className="grid h-11 w-12 shrink-0 place-items-center disabled:opacity-50">
      <span className={`relative h-6 w-11 rounded-full transition ${checked ? "bg-accent-600" : "bg-zinc-300 dark:bg-zinc-700"}`}>
        <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${checked ? "left-[22px]" : "left-0.5"}`} />
      </span>
    </button>
  );
}

/** 設定の 1 行: 名前・説明・右に操作（スイッチかボタン）。note は今の値や補足（既定と違う印など）。 */
export function SettingRow({ id, title, help, note, children }: { id: string; title: string; help?: string; note?: ReactNode; children: ReactNode }) {
  return (
    <li data-setting={id} className="flex min-w-0 items-center gap-3 py-2">
      <div className="min-w-0 flex-1">
        <p className="break-words text-sm font-medium">{title}</p>
        {help && <p className="mt-0.5 break-words text-xs leading-relaxed text-zinc-500 dark:text-zinc-400">{help}</p>}
        {note && <p className="mt-0.5 break-words text-xs text-zinc-600 dark:text-zinc-300">{note}</p>}
      </div>
      {children}
    </li>
  );
}

export function SettingGroup({ id, title, hint, children, danger = false }: { id: string; title: string; hint?: string; children: ReactNode; danger?: boolean }) {
  return (
    <section data-setting-group={id} aria-label={title}
      className={`mb-3 rounded-2xl border px-3 pb-1 pt-3 ${danger ? "border-red-200 dark:border-red-900/60" : "border-zinc-200 dark:border-zinc-800"}`}>
      <h3 className={`text-xs font-semibold ${danger ? "text-red-700 dark:text-red-400" : "text-zinc-600 dark:text-zinc-300"}`}>{title}</h3>
      {hint && <p className="mt-0.5 text-[11px] text-zinc-500 dark:text-zinc-400">{hint}</p>}
      <ul className="mt-1 divide-y divide-zinc-100 dark:divide-zinc-800">{children}</ul>
    </section>
  );
}

const editButton = `${secondaryButtonClass} shrink-0`;

export function TeamSettings({ team, expert, onChanged, open, onClosed }: {
  team: Team; expert: boolean; onChanged: () => void; open: TeamSheetOpeners; onClosed: () => void;
}) {
  const show = useToasts((s) => s.show);
  const [busy, setBusy] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);     // 閉じたチームを切にする
  const [confirmClose, setConfirmClose] = useState(false);   // 片付ける
  const save = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try { await fn(); onChanged(); show(done); } catch (e) { show(e instanceof Error ? e.message : "変えられませんでした", "error"); }
    setBusy(false);
  };
  const set = (fields: Parameters<typeof updateTeam>[1], done: string) => save(() => updateTeam(team.id, fields), done);
  const running = team.leader_run?.status === "running";
  const closable = running || team.leader_run?.status !== "done" || team.tasks.some((t) => ["todo", "doing", "blocked", "rejected"].includes(t.status));
  const manual = team.members.filter((m) => !m.auto).length;

  return (
    <div data-team-settings>
      <SettingGroup id="way" title="進め方">
        <SettingRow id="brief" title="チームの前提" help="プロジェクトの説明・決まり・使ってよいコマンドなど。仕事を送るたびに先頭へ付けます。"
          note={team.brief ? `${team.brief.length} 文字` : "未設定"}>
          <button type="button" onClick={open.brief} className={editButton}>編集</button>
        </SettingRow>
        <SettingRow id="autonomy" title="聞かずに最善で進める" help="切にすると、判断が要るたびに質問して待ちます。入では判断を記録して進めます。">
          <Switch label="聞かずに最善で進める" checked={team.autonomy !== "ask"} disabled={busy}
            onChange={(v) => void set({ autonomy: v ? "high" : "ask" }, v ? "聞かずに進めます" : "聞いてから進めます")} />
        </SettingRow>
        <SettingRow id="web_research" title="Web の調査" help="チームリーダーと担い手が、公開の Web を調べてよいか。">
          <Switch label="Web の調査" checked={team.web_research !== false} disabled={busy || Boolean(team.local_only)}
            onChange={(v) => void set({ web_research: v }, v ? "Web の調査を許可しました" : "Web の調査を禁止しました")} />
        </SettingRow>
        <SettingRow id="auto_resume" title="再起動の後に自動で再開" help="ControlDeck の再起動で中断されたとき、続きから自動で再開します。">
          <Switch label="再起動の後に自動で再開" checked={team.auto_resume !== false} disabled={busy}
            onChange={(v) => void set({ auto_resume: v }, v ? "再起動の後に自動で再開します" : "再起動の後に自動で再開しません")} />
        </SettingRow>
      </SettingGroup>

      <SettingGroup id="guard" title="守り">
        <SettingRow id="local_only" title="閉じたチーム" help="ローカル LLM 以外の担い手・外部のモデル・Web の調査を使いません。外へ出したくない仕事に。">
          <Switch label="閉じたチーム" checked={Boolean(team.local_only)} disabled={busy}
            onChange={(v) => (v ? void set({ local_only: true }, "閉じたチームにしました（ローカル LLM 以外と Web を使いません）") : setConfirmOpen(true))} />
        </SettingRow>
        <SettingRow id="git_init" title="git が無い作業場所は git init する" help="変更をブランチに分けて、終わってから取り込めるようにします。">
          <Switch label="git が無い作業場所は git init する" checked={team.git_init !== false} disabled={busy}
            onChange={(v) => void set({ git_init: v }, "git の設定を変えました")} />
        </SettingRow>
      </SettingGroup>

      <SettingGroup id="notify" title="通知">
        <SettingRow id="notify" title="このチームの通知" help="質問・完了・止まったときに知らせます。"
          note={<Link to="/settings/notifications" className="font-semibold text-accent-700 underline dark:text-accent-300">通知する出来事を選ぶ（設定）</Link>}>
          <Switch label="このチームの通知" checked={team.notify !== false} disabled={busy}
            onChange={(v) => void save(() => setTeamNotify(team.id, v), v ? "通知をオンにしました" : "通知をオフにしました")} />
        </SettingRow>
      </SettingGroup>

      {expert ? (<>
        <SettingGroup id="workers" title="担い手" hint="エキスパート">
          <SettingRow id="leader" title="チームリーダー" note={`${endpointText(team.leader ?? team.leader_effective)}${team.leader ? "" : "（既定）"}`}>
            <button type="button" onClick={open.leader} className={editButton}>任命</button>
          </SettingRow>
          <SettingRow id="roles" title="役割（自動の振り分け）" help="仕事の種類ごとに、どの担い手へ振るか。" note={`${(team.roles ?? []).length} 個`}>
            <button type="button" onClick={open.roles} className={editButton}>編集</button>
          </SettingRow>
          <SettingRow id="members" title="メンバー" help="コンソール・ヘッドレスを手で加えます（役割から自動で呼ぶなら不要）。" note={manual ? `${manual} 人` : "手動のメンバーなし"}>
            <button type="button" onClick={open.members} className={editButton}>選ぶ</button>
          </SettingRow>
          <SettingRow id="fallback" title="候補の順番" help="上限で止まったとき、上から順に空いている担い手へ引き継ぎます。" note={(team.fallback ?? []).length ? "指定あり" : "既定の順"}>
            <button type="button" onClick={open.fallback} className={editButton}>変える</button>
          </SettingRow>
          <SettingRow id="reset_before_dispatch" title="送る前に会話をリセット" help="コンソールの担い手へ仕事を送る前に、前の会話を消します。">
            <Switch label="送る前に会話をリセット" checked={team.reset_before_dispatch !== false} disabled={busy}
              onChange={(v) => void set({ reset_before_dispatch: v }, v ? "送る前に会話をリセットします" : "送る前の会話のリセットをやめました")} />
          </SettingRow>
        </SettingGroup>

        <SettingGroup id="limits" title="上限と並列" hint="エキスパート">
          <SettingRow id="on_limit" title="上限で止まったら別の担い手へ引き継ぐ" help="切にすると、回復を待ちます。">
            <Switch label="上限で止まったら別の担い手へ引き継ぐ" checked={team.on_limit !== "wait"} disabled={busy}
              onChange={(v) => void set({ on_limit: v ? "handoff" : "wait" }, v ? "上限で止まったら別の担い手へ引き継ぎます" : "上限で止まったら回復を待ちます")} />
          </SettingRow>
          <SettingRow id="parallel" title="同時並列" note={`同時に ${team.max_parallel ?? 3}・ローカル ${team.local_parallel ?? 1}${team.auto_run === false ? "・自動の割り当て 切" : ""}`}>
            <button type="button" onClick={open.parallel} className={editButton}>変える</button>
          </SettingRow>
          <SettingRow id="swarm" title="スウォーム" help="担い手の自動の増減・仕事の分割・同じ仕事を複数で解く（枠と上限の範囲で増えます）。">
            <Switch label="スウォーム" checked={Boolean(team.swarm)} disabled={busy}
              onChange={(v) => void set({ swarm: v }, v ? "スウォームを入にしました（枠と上限の範囲で担い手が増えます）" : "スウォームをやめました")} />
          </SettingRow>
        </SettingGroup>
      </>) : (
        <p data-setting-expert-hint className="mb-3 px-1 text-xs text-zinc-500 dark:text-zinc-400">担い手・上限と並列の設定は、上の「エキスパート」で開きます。</p>
      )}

      <SettingGroup id="danger" title="危ない操作" danger>
        {closable && (
          <SettingRow id="close" title="片付ける（完了にして閉じる）" help="走っている物を止め、残った仕事を取り下げて「終わった」へ移します。記録は残ります。">
            <button type="button" data-team-close disabled={busy} onClick={() => setConfirmClose(true)} className={editButton}>片付ける</button>
          </SettingRow>
        )}
        <SettingRow id="delete" title="このチームを削除" help="仕事の記録も消えます。取り消せません。">
          <button type="button" data-team-delete onClick={open.remove} className={`${editButton} text-red-600 dark:text-red-400`}>削除</button>
        </SettingRow>
      </SettingGroup>

      {confirmOpen && (
        <ConfirmDialog
          title="閉じたチームをやめますか？"
          message="やめると、ローカル LLM 以外の担い手・外部のモデル・Web の調査を使えるようになります。外へ出したくない資料を扱っているなら、やめないでください。"
          confirmLabel="やめる"
          onConfirm={() => { setConfirmOpen(false); void set({ local_only: false }, "閉じたチームをやめました"); }}
          onClose={() => setConfirmOpen(false)}
        />
      )}
      {confirmClose && (
        <ConfirmDialog
          title={`「${team.name}」を片付けますか？`}
          message={running ? "チームリーダーと走っている担い手を止め、残った仕事を取り下げて「完了」にします。" : "残った仕事を取り下げて「完了」にします。"}
          confirmLabel="片付ける" busy={busy}
          onConfirm={() => { setConfirmClose(false); void save(async () => { await closeTeam(team.id); onClosed(); }, "片付けました（「終わった」へ移しました）"); }}
          onClose={() => setConfirmClose(false)}
        />
      )}
    </div>
  );
}
