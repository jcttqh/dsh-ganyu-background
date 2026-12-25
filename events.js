function watchGanyu(ctx, update) {
  const main = ctx.uiSession.adapter.current
  const completed = new Map()
  let binding, releaseFeed, active, disposed = false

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

  function focus(reset, blur) {
    const next = !!binding && !blur && document.visibilityState === 'visible' && document.hasFocus()
    if (reset || active !== next) {
      active = next
      update({ type: 'Focus', active })
    }
  }

  function follow(owner) {
    const id = owner.sessionId
    const source = owner.eventSource
    let revision = source.getSnapshot().revision
    let turn = -1, step = -1, message

    function consume(row) {
      if (row?.type !== 'event') return
      const event = row.event
      if (event.type !== 'turn/start' && event.type !== 'turn/end' &&
          event.type !== 'step/start' && event.type !== 'assistant/message') return
      const data = event.data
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
        focus(false, false)
        if (fresh && active) update({ type: 'UserPromptSubmit', turn: key })
      } else if (event.type === 'step/start' || event.type === 'assistant/message') {
        if (Number.isSafeInteger(data.step)) {
          if (data.step < step) return
          if (data.step > step) message = undefined
          step = data.step
        }
        if (event.type !== 'assistant/message') return
        if (event.surfaceOp !== undefined && event.surfaceOp !== 'append') return
        // A binding can gain focus after the model finishes a step and before
        // the turn closes. Defer reading the final message until that boundary.
        message = data.interrupted ? undefined : data.message
      } else if (event.type === 'turn/end') {
        focus(false, false)
        const finalMessage = message
        message = undefined
        completed.delete(id)
        completed.set(id, number)
        if (completed.size > 128) completed.delete(completed.keys().next().value)
        if (!active) return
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

  function sync() {
    if (disposed) return
    const id = main.getSnapshot().key
    const next = id === undefined ? undefined : ctx.sessions.binding(id)
    if (binding === next && active !== undefined) return
    releaseFeed?.()
    binding = next
    releaseFeed = binding ? follow(binding) : undefined
    // A -> B must cancel A's playback even if the window stays focused.
    focus(true, false)
  }

  function onFocus(event) {
    if (!disposed) focus(false, event.type === 'blur')
  }

  const releaseMain = main.subscribe(sync)
  window.addEventListener('focus', onFocus)
  window.addEventListener('blur', onFocus)
  document.addEventListener('visibilitychange', onFocus)
  sync()
  return function dispose() {
    if (disposed) return
    disposed = true
    releaseMain()
    releaseFeed?.()
    window.removeEventListener('focus', onFocus)
    window.removeEventListener('blur', onFocus)
    document.removeEventListener('visibilitychange', onFocus)
    if (active) update({ type: 'Focus', active: false })
  }
}
