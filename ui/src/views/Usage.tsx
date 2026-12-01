import { useMemo, useState } from 'react'
import { useAppApi } from '@kirocrew/app-sdk'
import { paths, useAction, usePoll } from '../api'
import type { ViewProps } from './props'

export type UsageSession = {
  slot: string | null
  repo: string | null
  repo_name: string
  key: string | null
  kind: string
  model: string
  requested_at: number
  credits: number | null
  input_tokens: number | null
  output_tokens: number | null
  turns: number
  tool_calls: number
  done: boolean
}

export type UsageViewData = {
  totals: { credits: number; sessions: number; sessions_with_credits: number; turns: number; tool_calls: number; input_tokens: number | null; output_tokens: number | null }
  token_detail: 'unavailable' | 'available'
  sessions: UsageSession[]
}

export type QuickStartResult = { ok: boolean; key: string | null }
export type QuickOptions = { default_branch: string; branches: { name: string; important: boolean }[] }

export function UsageView(props: ViewProps) {
  const api = useAppApi()
  const usage = usePoll<UsageViewData>(paths.usage(), props.pollMs ?? 30_000)
  const [repo, setRepo] = useState(props.status?.repos[0]?.id ?? '')
  const branchOptions = usePoll<QuickOptions>(repo ? paths.quickOptions(repo) : null, 0)
  const [baseBranch, setBaseBranch] = useState('')
  const [confirmedImportant, setConfirmedImportant] = useState(false)
  const [title, setTitle] = useState('')
  const [pathsText, setPathsText] = useState('')
  const quick = useAction((body: { repo: string; title: string; paths: string[]; base_branch: string; confirm_important: boolean }) => api.post<QuickStartResult>(paths.quickStart(), body))
  const rows = useMemo(() => usage.data?.sessions ?? [], [usage.data])
  const selectedBranch = baseBranch || branchOptions.data?.default_branch || ''
  const importantBranch = !!branchOptions.data?.branches.find((b) => b.name === selectedBranch)?.important
  const totals = usage.data?.totals
  const start = async () => {
    const out = await quick.run({ repo, title: title.trim(), base_branch: selectedBranch, confirm_important: confirmedImportant,
      paths: pathsText.split(/[\n,]/).map((x) => x.trim()).filter(Boolean) })
    if (out?.ok && out.key) {
      props.reloadStatus()
      props.go({ kind: 'item', repo, key: out.key })
    }
  }
  return <main className="kt-root br-view" data-testid="br-usage">
    <style>{CSS}</style>
    <section className="br-hero usage-hero">
      <div><h2>用量与快捷任务</h2><p>查看 Brain 已打开会话的 credits、轮次和工具调用。输入 token / 输出 token 会在 KiroCrew 暴露模型明细后显示。</p></div>
    </section>
    <section className="br-card usage-grid" aria-label="用量统计">
      <Metric label="Credits" value={totals ? String(totals.credits) : '—'} hint={totals ? `${totals.sessions_with_credits}/${totals.sessions} 个会话有统计` : '读取中'} />
      <Metric label="轮次" value={totals ? String(totals.turns) : '—'} hint="所有 Brain 会话" />
      <Metric label="工具调用" value={totals ? String(totals.tool_calls) : '—'} hint="读、写、命令与搜索" />
      <Metric label="模型 Token" value="待 KiroCrew 提供" hint="当前只提供 credits" />
    </section>
    <section className="br-card usage-card" aria-label="快捷任务">
      <h3>一句话快捷任务</h3>
      <p className="br-hint">创建 Fast 任务和独立分支，但不打开本地开发会话。需要 AI 写代码时，可在任务详情中手动打开会话或交接给运行机。任务不会自动合并到 main/master。</p>
      <label>仓库<select value={repo} onChange={(e) => { setRepo(e.target.value); setBaseBranch(''); setConfirmedImportant(false) }}>{(props.status?.repos ?? []).map((r) => <option value={r.id} key={r.id}>{r.name}</option>)}</select></label>
      <label>基线分支<select value={selectedBranch} onChange={(e) => { setBaseBranch(e.target.value); setConfirmedImportant(false) }} disabled={!branchOptions.data}>{branchOptions.data?.branches.map((b) => <option value={b.name} key={b.name}>{b.name}{b.important ? '（重要）' : ''}</option>)}</select></label>
      {importantBranch && <label className="usage-confirm"><input type="checkbox" checked={confirmedImportant} onChange={(e) => setConfirmedImportant(e.target.checked)} />我确认从重要分支创建任务，不会自动合并回该分支</label>}
      <label>要做什么<input value={title} maxLength={200} placeholder="例如：订单列表增加 CSV 导出" onChange={(e) => setTitle(e.target.value)} /></label>
      <label>预计影响路径（选填）<input value={pathsText} placeholder="src/orders, tests/orders" onChange={(e) => setPathsText(e.target.value)} /></label>
      <button type="button" className="br-btn is-primary" disabled={!repo || !selectedBranch || !title.trim() || quick.busy || (importantBranch && !confirmedImportant)} onClick={() => void start()}>{quick.busy ? '正在创建…' : '创建快捷任务'}</button>
      {quick.error && <p className="br-error" role="alert">{quick.error}</p>}
    </section>
    <section className="br-card usage-card" aria-label="会话明细">
      <h3>会话明细</h3>
      {usage.error && <p className="br-error" role="alert">{usage.error}</p>}
      <div className="usage-table"><div className="usage-head"><span>需求 / 运行</span><span>模型</span><span>Credits</span><span>轮次</span><span>工具</span></div>{rows.map((r) => <div className="usage-row" key={r.slot ?? `${r.key}-${r.requested_at}`}><span>{r.repo_name || '运行机'} {r.key ? `· ${r.key}` : ''}</span><span>{r.model || '—'}</span><span>{r.credits ?? '—'}</span><span>{r.turns}</span><span>{r.tool_calls}</span></div>)}{!rows.length && !usage.loading && <p className="br-hint">还没有 Brain 会话统计。</p>}</div>
    </section>
  </main>
}

function Metric({ label, value, hint }: { label: string; value: string; hint: string }) { return <div className="usage-metric"><small>{label}</small><b>{value}</b><span>{hint}</span></div> }

const CSS = `
.usage-hero { margin-bottom: 14px; }.usage-grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:10px; padding:14px; }
.usage-metric { display:grid; gap:5px; border:1px solid var(--border); border-radius:12px; padding:13px; background:var(--kt-glass); }.usage-metric b { font-size:1.3rem; color:var(--text-strong); }.usage-metric span,.usage-metric small { color:var(--text-muted); }
.usage-card { display:grid; gap:10px; margin-top:14px; padding:16px; }.usage-card h3,.usage-card p { margin:0; }.usage-card label { display:grid; gap:5px; color:var(--text-strong); font-weight:650; }.usage-card .usage-confirm { display:flex; align-items:center; gap:8px; color:var(--kt-warn); }.usage-card input,.usage-card select { border:1px solid var(--border); background:var(--surface); color:var(--text); border-radius:8px; padding:9px 10px; font:inherit; }
.usage-table { display:grid; gap:1px; border:1px solid var(--border); border-radius:10px; overflow:hidden; }.usage-head,.usage-row { display:grid; grid-template-columns:2fr 1.2fr .8fr .6fr .6fr; gap:8px; padding:9px 11px; align-items:center; }.usage-head { background:var(--kt-glass); font-weight:700; }.usage-row { background:var(--surface); }.usage-row span:not(:first-child) { color:var(--text-muted); }
@container (max-width:760px) { .usage-grid{grid-template-columns:repeat(2,minmax(0,1fr));}.usage-head,.usage-row{grid-template-columns:1.4fr 1fr .7fr .5fr .5fr;font-size:.84rem;} }
`
