import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import Button from '../components/Button.jsx'
import Icon from '../components/Icon.jsx'
import { useAuth } from '../context/AuthContext.jsx'
import { ChatApiError, sendChatMessage } from '../services/chat.js'

const languages = [
  { value: 'en', label: 'English' },
  { value: 'yo', label: 'Yoruba' },
  { value: 'ha', label: 'Hausa' },
  { value: 'ig', label: 'Igbo' },
]

function ChatPage() {
  const { token, expireSession } = useAuth()
  const navigate = useNavigate()
  const [messages, setMessages] = useState([])
  const [conversationId, setConversationId] = useState(null)
  const [language, setLanguage] = useState('en')
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [retryPayload, setRetryPayload] = useState(null)
  const endOfMessagesRef = useRef(null)
  const activeRequestRef = useRef(null)
  const generationRef = useRef(0)
  const messageSequenceRef = useRef(0)

  useEffect(() => {
    endOfMessagesRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, sending, error])

  useEffect(
    () => () => {
      generationRef.current += 1
      activeRequestRef.current?.abort()
    },
    [],
  )

  async function sendMessage(text, retry = false) {
    const message = text.trim()
    if (!message || sending || (retryPayload && !retry)) return

    const generation = generationRef.current
    const requestLanguage = retry ? retryPayload.language : language
    const userMessageId = retry
      ? retryPayload.messageId
      : `user-${++messageSequenceRef.current}`
    const assistantMessageId = `assistant-${++messageSequenceRef.current}`
    if (!retry) {
      setMessages((current) => [
        ...current,
        { id: userMessageId, role: 'user', text: message },
      ])
      setInput('')
    }
    setMessages((current) => [
      ...current.filter((item) => item.id !== assistantMessageId),
      { id: assistantMessageId, role: 'assistant', text: '' },
    ])

    setError('')
    setSending(true)
    const controller = new AbortController()
    activeRequestRef.current = controller

    try {
      const result = await sendChatMessage({
        message,
        language: requestLanguage,
        conversationId,
        token,
        signal: controller.signal,
        onDelta: (delta) => {
          if (generation !== generationRef.current) return
          setMessages((current) =>
            current.map((item) =>
              item.id === assistantMessageId
                ? { ...item, text: item.text + delta }
                : item,
            ),
          )
        },
      })
      if (generation !== generationRef.current) return

      setConversationId(result.conversationId)
      setRetryPayload(null)
    } catch (requestError) {
      if (controller.signal.aborted || generation !== generationRef.current) return
      // A partial answer was never saved, so drop it instead of showing it as a reply.
      setMessages((current) =>
        current.filter((item) => item.id !== assistantMessageId),
      )
      if (requestError instanceof ChatApiError && requestError.status === 401) {
        expireSession()
        navigate('/login', {
          replace: true,
          state: { notice: 'Your session expired. Please sign in again.' },
        })
        return
      }

      setError(requestError.message || 'Your message could not be sent.')
      if (requestError.status === 422) {
        setMessages((current) =>
          current.filter((item) => item.id !== userMessageId),
        )
        setInput(message)
        setRetryPayload(null)
      } else {
        setRetryPayload({
          language: requestLanguage,
          message,
          messageId: userMessageId,
        })
      }
    } finally {
      if (generation === generationRef.current) {
        if (activeRequestRef.current === controller) {
          activeRequestRef.current = null
        }
        setSending(false)
      }
    }
  }

  function handleSubmit(event) {
    event.preventDefault()
    sendMessage(input)
  }

  function handleInputKeyDown(event) {
    if (
      event.key === 'Enter' &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      event.preventDefault()
      sendMessage(input)
    }
  }

  function startNewChat() {
    generationRef.current += 1
    activeRequestRef.current?.abort()
    activeRequestRef.current = null
    setConversationId(null)
    setMessages([])
    setInput('')
    setError('')
    setRetryPayload(null)
    setSending(false)
  }

  const selectedLanguage =
    languages.find((item) => item.value === language)?.label || 'English'
  const awaitingFirstToken = sending && !messages.at(-1)?.text

  return (
    <section className="flex min-h-[min(76vh,860px)] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-3">
          <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-teal-50 text-teal-800">
            <Icon name="chat" size={20} />
          </span>
          <div className="min-w-0">
            <h2 className="truncate font-semibold text-slate-900">
              {conversationId ? 'Conversation' : 'New conversation'}
            </h2>
            <p className="text-xs text-slate-500">
              {selectedLanguage} · Informational support
            </p>
          </div>
        </div>
        <div className="flex w-full items-center gap-2 sm:w-auto">
          <label className="sr-only" htmlFor="chat-language">
            Response language
          </label>
          <select
            className="min-h-10 min-w-0 flex-1 rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-700 outline-none focus:border-teal-600 focus:ring-2 focus:ring-teal-600/20 sm:flex-none"
            id="chat-language"
            onChange={(event) => setLanguage(event.target.value)}
            value={language}
          >
            {languages.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
          <Button
            aria-label="Start a new chat"
            className="shrink-0 px-3"
            onClick={startNewChat}
            variant="secondary"
          >
            <span className="hidden sm:inline">New chat</span>
            <span className="sm:hidden">New</span>
          </Button>
        </div>
      </div>

      <div
        aria-label="Conversation messages"
        aria-live="polite"
        className="flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-6 sm:py-6"
        role="log"
      >
        {messages.length === 0 ? (
          <div className="flex min-h-[300px] flex-col items-center justify-center px-2 py-10 text-center sm:min-h-[360px]">
            <span className="grid size-14 place-items-center rounded-2xl bg-slate-100 text-slate-600">
              <Icon name="medical" size={26} />
            </span>
            <h3 className="mt-5 text-lg font-semibold text-slate-900">
              How can we help you understand your health?
            </h3>
            <p className="mt-2 max-w-md text-sm leading-6 text-slate-600">
              Ask a health question to get informational support. MedOpsis
              cannot confirm a diagnosis or replace a healthcare professional.
            </p>
          </div>
        ) : (
          messages.map((message) => (
            <article
              className={`flex gap-3 ${
                message.role === 'user' ? 'justify-end' : 'justify-start'
              }`}
              key={message.id}
            >
              {message.role === 'assistant' && (
                <span className="mt-1 grid size-8 shrink-0 place-items-center rounded-lg bg-teal-50 text-teal-800">
                  <Icon name="medical" size={17} />
                </span>
              )}
              <div
                className={`max-w-[min(88%,44rem)] rounded-2xl px-4 py-3 ${
                  message.role === 'user'
                    ? 'bg-teal-700 text-white'
                    : 'border border-slate-200 bg-slate-50 text-slate-800'
                }`}
              >
                <p
                  className={`mb-1 text-xs font-semibold ${
                    message.role === 'user' ? 'text-teal-100' : 'text-slate-500'
                  }`}
                >
                  {message.role === 'user' ? 'You' : 'MedOpsis'}
                </p>
                <p className="whitespace-pre-wrap break-words text-sm leading-6">
                  {message.text}
                </p>
              </div>
            </article>
          ))
        )}

        {awaitingFirstToken && (
          <div
            aria-label="MedOpsis is responding"
            className="flex items-center gap-3"
            role="status"
          >
            <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-teal-50 text-teal-800">
              <Icon name="medical" size={17} />
            </span>
            <span className="inline-flex items-center gap-2 rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600">
              <span className="size-2 animate-pulse rounded-full bg-teal-600" />
              MedOpsis is preparing a response…
            </span>
          </div>
        )}

        {error && (
          <div
            aria-live="assertive"
            className="mx-auto flex max-w-xl flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3"
            role="alert"
          >
            <p className="text-sm leading-5 text-red-800">{error}</p>
            {retryPayload && (
              <Button
                className="min-h-9 px-3 py-1.5"
                disabled={sending}
                onClick={() => sendMessage(retryPayload.message, true)}
                variant="secondary"
              >
                Retry
              </Button>
            )}
          </div>
        )}
        <div ref={endOfMessagesRef} />
      </div>

      <form
        className="border-t border-slate-200 bg-slate-50/70 p-4 sm:p-5"
        onSubmit={handleSubmit}
      >
        <label className="sr-only" htmlFor="chat-message">
          Message
        </label>
        <div className="flex items-end gap-2 rounded-2xl border border-slate-200 bg-white p-2 shadow-sm focus-within:border-teal-600 focus-within:ring-2 focus-within:ring-teal-600/15">
          <textarea
            className="max-h-32 min-h-11 flex-1 resize-none overflow-y-auto border-0 bg-transparent px-2 py-2 text-sm text-slate-800 outline-none placeholder:text-slate-400 focus:ring-0"
            id="chat-message"
            maxLength={8000}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={handleInputKeyDown}
            placeholder={
              retryPayload
                ? 'Retry the previous message or start a new chat'
                : 'Write your health question…'
            }
            rows={2}
            disabled={Boolean(retryPayload)}
            value={input}
          />
          <Button
            aria-label="Send message"
            className="size-11 min-h-11 shrink-0 px-0"
            disabled={!input.trim() || sending || Boolean(retryPayload)}
            type="submit"
          >
            <Icon name="send" size={19} />
          </Button>
        </div>
        <p className="mt-2 text-center text-xs leading-5 text-slate-500">
          MedOpsis provides health information and does not replace professional
          medical care.
        </p>
      </form>
    </section>
  )
}

export default ChatPage
