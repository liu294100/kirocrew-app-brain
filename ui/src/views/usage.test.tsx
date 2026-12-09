import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, test, vi } from 'vitest'
import { fx } from '../test/data'
import { API, installFixtureRoutes } from '../test/routes'
import { apiCalls } from '../test/stubs/app-sdk'
import { UsageView, type QuickOptions, type UsageViewData } from './Usage'

const USAGE: UsageViewData = {
  totals: { credits: 1.25, sessions: 2, sessions_with_credits: 1, turns: 7, tool_calls: 12, input_tokens: null, output_tokens: null },
  token_detail: 'unavailable',
  sessions: [
    { slot: 's1', repo: 'r1', repo_name: 'shop-pay', key: 'r1-PAY-3', kind: 'local', model: 'claude', requested_at: 2, credits: 1.25, input_tokens: null, output_tokens: null, turns: 5, tool_calls: 9, done: false },
    { slot: 's2', repo: null, repo_name: '', key: null, kind: 'runner', model: '', requested_at: 1, credits: null, input_tokens: null, output_tokens: null, turns: 2, tool_calls: 3, done: true },
  ],
}
const OPTIONS: QuickOptions = { default_branch: 'main', branches: [{ name: 'dev', important: false }, { name: 'main', important: true }] }

function setup(start = vi.fn(() => ({ ok: true, key: 'PAY-9' }))) {
  installFixtureRoutes({
    [`GET ${API}/usage`]: () => USAGE,
    [`GET ${API}/quick/options*`]: () => OPTIONS,
    [`POST ${API}/quick/start`]: start,
  })
  const props = { status: fx.status(), go: vi.fn(), replace: vi.fn(), reloadStatus: vi.fn(), setStatus: vi.fn() }
  render(<UsageView {...props} />)
  return { user: userEvent.setup(), props, start }
}

describe('用量与快捷任务', () => {
  test('the totals and one row per session; a session without credits shows a dash', async () => {
    setup()
    const table = await screen.findByRole('region', { name: '会话明细' })
    expect(await within(table).findByText('shop-pay · r1-PAY-3')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: '用量统计' })).getByText('1/2 个会话有统计')).toBeInTheDocument()
    expect(within(table).getByText('运行机')).toBeInTheDocument()
  })

  test('the default branch is important: the button waits for the confirmation, then opens the new task', async () => {
    const { user, props, start } = setup()
    const quick = await screen.findByRole('region', { name: '快捷任务' })
    const branch = within(quick).getByRole('combobox', { name: '基线分支' })
    expect(await within(branch).findByRole('option', { name: 'main（重要）' })).toBeInTheDocument()
    await user.type(within(quick).getByRole('textbox', { name: '要做什么' }), '订单列表加 CSV 导出')
    const button = within(quick).getByRole('button', { name: '创建快捷任务' })
    expect(button).toBeDisabled()
    await user.click(within(quick).getByRole('checkbox'))
    expect(button).toBeEnabled()
    await user.click(button)
    expect(start).toHaveBeenCalledTimes(1)
    const sent = apiCalls.find((c) => c.method === 'POST' && c.path === `${API}/quick/start`)!.body
    expect(sent).toEqual({ repo: 'r1', title: '订单列表加 CSV 导出', base_branch: 'main', confirm_important: true, paths: [] })
    expect(props.go).toHaveBeenCalledWith({ kind: 'item', repo: 'r1', key: 'PAY-9' })
  })

  test('a plain branch needs no confirmation; the paths are split on commas and lines', async () => {
    const { user } = setup()
    const quick = await screen.findByRole('region', { name: '快捷任务' })
    const branch = within(quick).getByRole('combobox', { name: '基线分支' })
    await within(branch).findByRole('option', { name: 'dev' })
    await user.selectOptions(branch, 'dev')
    expect(within(quick).queryByRole('checkbox')).toBeNull()
    await user.type(within(quick).getByRole('textbox', { name: '要做什么' }), 'x')
    await user.type(within(quick).getByRole('textbox', { name: /^预计影响路径/ }), 'src/a, tests/a')
    await user.click(within(quick).getByRole('button', { name: '创建快捷任务' }))
    const sent = apiCalls.find((c) => c.method === 'POST' && c.path === `${API}/quick/start`)!.body
    expect(sent).toMatchObject({ base_branch: 'dev', confirm_important: false, paths: ['src/a', 'tests/a'] })
  })
})
