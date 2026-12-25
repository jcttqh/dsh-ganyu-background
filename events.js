function watchGanyu(ctx, update) {
  const main = ctx.uiSession.adapter.current
  const completed = new Map()
  let binding, releaseFeed, initialized = false, disposed = false

  // Called on the successful close only. Never read reasoning, streams,
  // attachments, tool arguments or the transcript's historical entries.
  function visibleText(message) {
    const blocks = message?.content
    if (!Array.isArray(blocks) || blocks.some(b => b?.type === 'tool-call')) return ''
    let text = ''
    for (const b of blocks) {
      if (b?.type !== 'text' || typeof b.text !== 'string') continue
      text += b.text.slice(0, 8192 - text.length)
      if (text.length >= 8192) break
    }
    return text.replace(/[\uD800-\uDBFF]$/, '').trim()
  }

  function follow(owner) {
    const { id, source } = owner
    let revision = source.getSnapshot().revision
    let turn = -1, step = -1, message

    function consume(row) {
      if (row?.type !== 'event' || !row.event) return
      const event = row.event
      if ((row.sessionId != null && row.sessionId !== id) ||
          (event.sessionId != null && event.sessionId !== id)) return
      if (event.type !== 'turn/start' && event.type !== 'turn/end' &&
          event.type !== 'step/start' && event.type !== 'assistant/message') return
      const data = event.data
      if (data?.sessionId != null && data.sessionId !== id) return
      const number = data?.turn
      if (!Number.isSafeInteger(number) || number < 0 ||
          number <= (completed.get(id) ?? -1) || number < turn) return
      const key = 'dsh:' + id + ':' + number
      const fresh = number !== turn
      if (fresh) {
        turn = number
        step = -1
        message = undefined
      }
      if (event.type === 'turn/start') {
        if (fresh) update({ type: 'UserPromptSubmit', turn: key })
      } else if (event.type === 'step/start' || event.type === 'assistant/message') {
        if (Number.isSafeInteger(data.step)) {
          if (data.step < step) return
          if (data.step > step) message = undefined
          step = data.step
        }
        if (event.type !== 'assistant/message') return
        if (event.surfaceOp !== undefined && event.surfaceOp !== 'append') return
        // A later step may supersede this message. Read text only on completion.
        message = data.interrupted ? undefined : data.message
      } else if (event.type === 'turn/end') {
        const finalMessage = message
        message = undefined
        completed.delete(id)
        completed.set(id, number)
        if (completed.size > 128) completed.delete(completed.keys().next().value)
        const text = data.reason?.kind === 'completed' ? visibleText(finalMessage) : ''
        update(text ? { type: 'Stop', turn: key, text } : { type: 'Interrupt', turn: key })
      }
    }

    return source.subscribe(() => {
      if (disposed || binding !== owner || main.getSnapshot().key !== id) return
      const snapshot = source.getSnapshot()
      if (snapshot.revision <= revision) return
      revision = snapshot.revision
      const change = snapshot.change
      if (change.kind === 'replace') {
        // History installs and reconnect baselines are never speech inputs.
        message = undefined
        return
      }
      if (change.kind === 'prepend') return
      if (change.kind === 'append') {
        for (const row of change.entries) consume(row)
      } else if (change.kind === 'settle-assistant') {
        consume(change.entry)
      }
    })
  }

  // Focus is the existing wire name for the selected main session. A dimmed,
  // minimized or background window keeps its binding and receives live finals.
  function sync() {
    if (disposed) return
    const key = main.getSnapshot().key
    const owner = key == null ? undefined : ctx.sessions.binding(key)
    const source = owner?.sessionId === key ? owner?.eventSource : undefined
    const id = source ? key : undefined
    // The adapter can recreate the owner wrapper for an unchanged event feed.
    if (initialized && binding?.id === id && binding?.source === source) return
    const notify = !initialized || binding?.id !== id
    initialized = true
    releaseFeed?.()
    binding = source ? { id, source } : undefined
    releaseFeed = binding ? follow(binding) : undefined
    if (notify) update({ type: 'Focus', active: !!binding })
  }

  const releaseMain = main.subscribe(sync)
  sync()
  return function dispose() {
    if (disposed) return
    disposed = true
    releaseMain()
    releaseFeed?.()
    if (binding) update({ type: 'Focus', active: false })
  }
}
