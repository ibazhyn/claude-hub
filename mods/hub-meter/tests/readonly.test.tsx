import { expect, mock, test } from 'claude-code/testing'

// What the mod reads, and only that: the hub's own files under the session root,
// never outside it, and nothing at all is written or run.

test('reads only hub files under the session root and writes nothing', async ($: any, on: any) => {
  const clock = mock.clock(on, { now: 1_000_000 })
  const reads: string[] = []
  const forbidden: string[] = []
  on('ui.render', ($$: any, e: any) => {
    const { Box } = $$.ui.resolve(e)
    return <Box key="engine" />
  })
  on('session.start', (_$: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  on('session.root', () => ({ value: '/r' }))
  on('session.id', () => ({ value: 's' }))
  on('session.turns', () => ({ value: 1 }))
  on('session.model', () => ({ value: 'm' }))
  on('session.usage', () => ({ value: { startedAt: 0, context: { window: 0 }, rateLimits: [] } }))
  on('agent.list', () => ({ value: [] }))
  on('command.register', (_$: unknown, e: { name: string }) => ({ value: { command: e.name } }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('ui.status', () => ({ value: undefined }))
  on('fs.exists', (_$: unknown, e: { path: string }) => {
    reads.push(e.path.replace(/\\/g, '/'))
    return { value: true }
  })
  on('fs.read', (_$: unknown, e: { path: string }) => {
    reads.push(e.path.replace(/\\/g, '/'))
    return { value: '{}' }
  })
  on('fs.stat', () => ({ deny: 'ENOENT' }))
  on('fs.list', () => ({ value: [] }))
  for (const op of ['fs.write', 'fs.remove', 'fs.rename', 'fs.copy', 'process.run']) {
    on(op, (_$: unknown, e: unknown) => {
      forbidden.push(`${op} ${JSON.stringify(e)}`)
      return { deny: 'not allowed in this test' }
    })
  }
  await $.session.start({ cwd: '/r', surface: 'desktop', isInteractive: true })
  await clock.settle()
  await clock.advance(65_000)
  expect(reads.length).toBeGreaterThan(0)
  expect(reads.every(p => /\/r\/(control|tools|tmp\/_hub)\//.test(p))).toBe(true)
  expect(forbidden).toEqual([])
  const ui = await $.ui.mount({ plugin: 'hub-meter', surface: 'desktop', component: 'Pane', requestId: 'hub-meter', props: { title: 'x', isFocused: false, bodyColumns: 100, placement: 'dock' } })
  expect(await ui.find({ type: 'Text', text: '◆ Hub meter' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /Plan limits appear after the first reply/ })).toBeDefined()
  await ui.unmount()
})
