/* Client half of the animated-background bundle.
 * Generated from client.template.js + background.html by: node build.mjs
 * Do not edit client.js directly; edit background.html (or this template) and rebuild.
 */
window.__ModuleLoader__.load({
  id: '@local/animated-background',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    // background.html, embedded by build.mjs so the browser needs no file access.
    const BACKGROUND_HTML = __BACKGROUND_HTML__

    // Neutral reset placed ahead of the user's own styles: the artwork fills
    // the layer and stays on a transparent canvas.
    const BASE_STYLE = 'html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;background:transparent}'

    // Plugin-scoped stylesheet. isolation:isolate on the Conversation body makes
    // the negative-z layer paint above the themed surface and below the
    // transcript in every phase; without it only the blank home is isolated.
    const LAYER_STYLE =
      '[data-conversation-content]{isolation:isolate}' +
      '[data-dsh-animated-background]{--dsh-animated-background-scrim:0.55}' +
      'body[data-ds-dark-theme] [data-dsh-animated-background],' +
      'html[data-ds-dark-theme] [data-dsh-animated-background]' +
      '{--dsh-animated-background-scrim:0.62}'

    function withBaseStyle(html) {
      const base = '<style data-dsh-background-base>' + BASE_STYLE + '</style>'
      let doc = html
      // A fragment without a doctype would load the iframe in quirks mode.
      if (!/^\s*<!doctype/i.test(doc)) doc = '<!doctype html>' + doc
      if (/<head(?:\s[^>]*)?>/i.test(doc)) return doc.replace(/<head(?:\s[^>]*)?>/i, '$&' + base)
      return base + doc
    }

    const SRCDOC = withBaseStyle(BACKGROUND_HTML)
    const artwork = new Set()

    // The sandboxed VRM receives only pose controls and performance numbers.
    // The renderer subscribes to the current main view, never to a transcript dump.
    __GANYU_EVENTS__
    __GANYU_STREAM__

    function AnimatedBackground({ children }) {
      const [showArtwork, setShowArtwork] = React.useState(false)
      const layerRef = React.useRef(null)
      const frameRef = React.useRef(null)
      React.useEffect(() => {
        const layer = layerRef.current
        if (!layer) return
        const host = layer.closest('[data-conversation-content]')
        const variant = host ? host.getAttribute('data-conversation-variant') : null
        // One WebGL artwork for the main conversation; embedded chat occurrences stay plain.
        setShowArtwork(variant === null || variant === 'main')
      }, [])
      React.useEffect(() => {
        const frame = frameRef.current
        if (!frame || !showArtwork) return
        artwork.add(frame)
        return () => { artwork.delete(frame) }
      }, [showArtwork])

      React.useEffect(() => {
        if (!showArtwork) return
        if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
        // Forward the pointer into the sandboxed artwork document (one message per frame).
        // The artwork stops its demo loop on the first message and turns its head toward it.
        let raf = 0
        let latest = null
        const flush = () => {
          raf = 0
          const frame = frameRef.current
          const point = latest
          latest = null
          if (!frame || !frame.contentWindow || !point) return
          const rect = frame.getBoundingClientRect()
          frame.contentWindow.postMessage({
            type: 'dsh-ganyu-pointer',
            x: point.x - rect.left,
            y: point.y - rect.top,
          }, '*')
        }
        const onPointerMove = (event) => {
          latest = { x: event.clientX, y: event.clientY }
          if (!raf) raf = requestAnimationFrame(flush)
        }
        window.addEventListener('pointermove', onPointerMove, { passive: true })
        return () => {
          window.removeEventListener('pointermove', onPointerMove)
          if (raf) cancelAnimationFrame(raf)
        }
      }, [showArtwork])

      return h('div', { style: { display: 'contents' } },
        h('style', { 'data-dsh-animated-background-style': '' }, LAYER_STYLE),
        h('div', {
          ref: layerRef,
          'data-dsh-animated-background': '',
          'aria-hidden': true,
          style: {
            position: 'absolute', inset: 0, zIndex: -1,
            overflow: 'hidden', pointerEvents: 'none',
          },
        },
          showArtwork && h('iframe', {
            ref: frameRef,
            title: 'Animated background',
            srcDoc: SRCDOC,
            sandbox: 'allow-scripts',
            scrolling: 'no',
            tabIndex: -1,
            style: {
              position: 'absolute', inset: 0, width: '100%', height: '100%',
              border: 0, display: 'block', pointerEvents: 'none',
              background: 'transparent', colorScheme: 'normal',
            },
          }),
          // A soft theme-coloured scrim keeps transcript text readable over the artwork.
          showArtwork && h('div', {
            'data-dsh-animated-background-scrim': '',
            style: {
              position: 'absolute', inset: 0,
              background: 'var(--dsw-alias-bg-base)',
              opacity: 'var(--dsh-animated-background-scrim, 0.55)',
              pointerEvents: 'none',
            },
          }),
        ),
        children,
      )
    }

    return {
      inject: ['slots', 'sessions', 'uiSession'],
      apply(ctx) {
        ctx.slots.inject('conversation.hero.frame', () => ctx.slots.register({
          name: 'conversation.hero.frame',
          id: 'animated-background',
        }, AnimatedBackground))
        ctx.effect(() => connectGanyu(ctx, artwork), 'animated-background: foreground voice')
      },
    }
  },
})
