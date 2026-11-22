import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import Icon from '../components/Icon'
import RetrievedGraph from '../components/RetrievedGraph'
import { evidenceTitle, queryEvidence } from '../components/queryEvidence'
import { callApi } from '../hooks/useSelene'

function Answer({ message, index, onReference, onGraph, active }) {
  const sources = message.evidence.filter(item => item.source_type !== 'graph')
  const references = new Map(message.evidence.map(item => [item.reference, item]))
  const text = message.response.answer.split(/(\[\d+\])/g)
  const graphCount = message.evidence.filter(item => item.source_type === 'graph').length

  return <article className="chat-turn">
    <p aria-label="Your question" className="chat-question">{message.question}</p>
    <p className="answer-author">Selene</p>
    <p className="chat-answer">{text.map((part, i) => {
      const item = /^\[(\d+)\]$/.test(part) && references.get(Number(part.slice(1, -1)))
      return item ? <button key={i} className={`answer-reference mx-0.5 ${active?.reference === item.reference ? 'is-current' : ''}`}
        aria-label={`Evidence ${item.reference}, ${evidenceTitle(item)}`} title={evidenceTitle(item)}
        onClick={() => onReference(index, item)}>{item.reference}</button> : part
    })}</p>
    {graphCount > 0 && <button className="study-link mt-3" aria-controls="answer-graph" onClick={() => onGraph(index)}>
      View retrieved graph
    </button>}
    {sources.length > 0 && <section className="chat-sources" aria-label="Document excerpts">
      <h2 className="text-base font-semibold">Document excerpts</h2>
      {sources.map(item => <details className="source-row" key={item.reference} id={`answer-${index}-source-${item.reference}`}>
        <summary><span className="answer-reference" aria-hidden="true">{item.reference}</span>{evidenceTitle(item)}</summary>
        <p className="whitespace-pre-wrap break-words">{item.content}</p>
      </details>)}
    </section>}
  </article>
}

export default function Workbench({ openIngest, openAtlas, visible }) {
  const [question, setQuestion] = useState('')
  const [messages, setMessages] = useState([])
  const [pending, setPending] = useState('')
  const [error, setError] = useState('')
  const [selection, setSelection] = useState(null)
  const request = useRef(null)
  const input = useRef(null)
  const conversation = useRef(null)
  const send = useRef(null)
  const evidenceRoom = useRef(null)
  const evidenceCard = useRef(null)
  const index = selection?.index ?? messages.length - 1
  const active = messages[index]
  const ready = Boolean(question.trim()) && !pending

  useLayoutEffect(() => {
    if (!visible) return
    const area = input.current
    area.style.height = '0px'
    area.style.height = `${Math.min(area.scrollHeight, 106)}px`
  }, [question, visible])

  useLayoutEffect(() => {
    if (!visible || !matchMedia('(min-width: 1041px)').matches) return
    const transcript = conversation.current
    const latest = transcript.lastElementChild
    if (latest) transcript.scrollTop += latest.getBoundingClientRect().top - transcript.getBoundingClientRect().top - 20
  }, [messages, pending, error, visible])

  useLayoutEffect(() => { evidenceCard.current.scrollTop = 0 }, [index])

  useEffect(() => () => request.current?.abort(), [])

  async function submit(event) {
    event.preventDefault()
    const text = question.trim()
    if (!text || request.current) return
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
      send.current.animate([{ scale: 1 }, { scale: .86 }, { scale: 1 }], { duration: 155, easing: 'ease-out' })
    }
    const abort = new AbortController()
    request.current = abort
    setPending(text)
    setError('')
    try {
      const response = await callApi('/query', 'POST', { question: text, max_results: 10 }, {}, abort.signal)
      if (abort.signal.aborted) return
      setMessages(previous => [...previous, { question: text, response, evidence: queryEvidence(response) }])
      setSelection(null)
      setQuestion('')
    } catch (failure) {
      if (!abort.signal.aborted) setError(failure.message)
    } finally {
      if (request.current === abort) {
        request.current = null
        setPending('')
      }
    }
  }

  function reset() {
    request.current?.abort()
    request.current = null
    setMessages([])
    setPending('')
    setError('')
    setQuestion('')
    setSelection(null)
    input.current?.focus()
  }

  function showGraph(answer, reference = null) {
    setSelection({ index: answer, reference })
    evidenceCard.current.scrollTop = 0
    if (matchMedia('(max-width: 1040px)').matches) evidenceRoom.current?.scrollIntoView({ block: 'start' })
  }

  function openSource(answer, reference) {
    const detail = document.getElementById(`answer-${answer}-source-${reference}`)
    if (detail) {
      detail.open = true
      detail.querySelector('summary')?.focus()
    }
  }

  function selectReference(answer, item) {
    if (item.source_type === 'graph') showGraph(answer, item.reference)
    else openSource(answer, item.reference)
  }

  const pickGraphReference = useCallback(reference => setSelection({ index, reference }), [index])
  const pickGraphNode = useCallback(node => setSelection({ index, node }), [index])

  return <main className="query-layout selene-study">
    <section className="chat-room" aria-labelledby="query-heading">
      <header className="chat-heading">
        <h1 id="query-heading" className="study-title">Ask the library</h1>
        {(messages.length > 0 || pending) && <button className="study-link" onClick={reset}>New conversation</button>}
      </header>

      <div className="chat-conversation" ref={conversation} role="log" aria-live="polite" aria-label="Conversation" tabIndex={0}>
        {!messages.length && !pending && !error && <div className="py-6">
          <p>Ask about a document, entity, or relationship in your library.</p>
          <button className="study-link mt-3" onClick={openIngest}>Add documents</button>
        </div>}
        {messages.map((message, i) => <Answer key={i} message={message} index={i} onReference={selectReference} onGraph={showGraph} active={i === index ? selection : null}/>)}
        {pending && <div className="chat-turn"><p className="chat-question">{pending}</p><p className="mt-4 text-sm text-muted" role="status">Finding sources and preparing an answer…</p></div>}
        {error && <p className="report-error mt-3" role="alert">{error}</p>}
      </div>

      <div className="mt-auto shrink-0 pt-3">
        <form className="chat-composer" onSubmit={submit}>
          <textarea ref={input} id="question" rows={1} aria-label="Question" placeholder="Ask about your library" value={question}
            onChange={event => setQuestion(event.target.value)} readOnly={Boolean(pending)} onKeyDown={event => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault()
                event.currentTarget.form.requestSubmit()
              }
            }}/>
          <button ref={send} className="chat-send" type="submit" aria-label="Send question" disabled={!ready}>
            <span>Send</span><Icon name="send" className="h-5 w-5"/>
          </button>
        </form>
        <p className="mt-1.5 text-sm text-[#644b34]">Enter to send · Shift + Enter for a new line</p>
      </div>
    </section>

    <section id="answer-graph" ref={evidenceRoom} className="evidence-room" aria-labelledby="evidence-heading">
      <div ref={evidenceCard} className="retrieved-card" tabIndex={0}>
        <h2 className="study-title" id="evidence-heading">Retrieved graph</h2>
        {active ? <>
          <p className="mt-1 break-words text-sm text-[#aab6bf]">{active.question}</p>
          <RetrievedGraph key={index} evidence={active.evidence} reference={selection?.reference} selectedNode={selection?.node} onReference={pickGraphReference} onNode={pickGraphNode}
            onSource={reference => openSource(index, reference)} openAtlas={openAtlas} visible={visible}/>
        </> : <p className="mt-6 text-sm text-[#aab6bf]">A graph appears here when an answer retrieves graph evidence.</p>}
      </div>
    </section>
  </main>
}
