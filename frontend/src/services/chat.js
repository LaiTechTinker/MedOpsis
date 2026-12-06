import { API_BASE_URL } from './api.js'
import { readEvents } from './sse.js'

export class ChatApiError extends Error {
  constructor(message, { status = 0, fieldErrors = {} } = {}) {
    super(message)
    this.name = 'ChatApiError'
    this.status = status
    this.fieldErrors = fieldErrors
  }
}

function validationDetails(detail) {
  if (!Array.isArray(detail)) {
    return typeof detail === 'string' ? detail : null
  }
  const messages = detail
    .map((item) => (item && typeof item.msg === 'string' ? item.msg : null))
    .filter(Boolean)
  return messages[0] || 'Please check your message and try again.'
}

export async function sendChatMessage({
  message,
  language,
  conversationId,
  token,
  signal,
  onDelta,
}) {
  if (!token) {
    throw new ChatApiError('Your session has expired. Please sign in again.', {
      status: 401,
    })
  }

  const body = { message, language }
  if (conversationId) body.conversation_id = conversationId

  let response
  try {
    response = await fetch(`${API_BASE_URL}/api/chat`, {
      method: 'POST',
      headers: {
        Accept: 'text/event-stream',
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(body),
      signal,
    })
  } catch {
    if (signal?.aborted) {
      throw new ChatApiError('The request was cancelled.')
    }
    throw new ChatApiError(
      'Unable to reach MedOpsis. Check your connection and try again.',
    )
  }

  if (!response.ok) {
    let data
    try {
      data = await response.json()
    } catch {
      data = null
    }
    const detail = validationDetails(data?.detail)
    const errorMessage =
      response.status === 401
        ? 'Your session has expired. Please sign in again.'
        : response.status === 502 || response.status === 503
          ? detail || 'The medical AI service is temporarily unavailable.'
          : response.status >= 500
            ? 'The medical AI service is temporarily unavailable. Please try again.'
            : detail || 'Your message could not be sent.'
    throw new ChatApiError(errorMessage, { status: response.status })
  }

  const reader = response.body?.getReader()
  if (!reader) {
    throw new ChatApiError('The server returned an unexpected chat response.', {
      status: response.status,
    })
  }

  const decoder = new TextDecoder()
  let buffer = ''
  let completedId = null

  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buffer = readEvents(
        buffer + decoder.decode(value, { stream: true }),
        (event) => {
          if (event.type === 'delta' && typeof event.text === 'string') {
            onDelta?.(event.text)
          } else if (
            event.type === 'complete' &&
            typeof event.conversation_id === 'string' &&
            event.conversation_id
          ) {
            completedId = event.conversation_id
          } else if (event.type === 'error') {
            throw new ChatApiError(
              typeof event.message === 'string' && event.message
                ? event.message
                : 'The medical AI service is temporarily unavailable.',
              { status: 502 },
            )
          }
        },
      )
    }
  } catch (streamError) {
    if (signal?.aborted) {
      throw new ChatApiError('The request was cancelled.')
    }
    throw streamError instanceof ChatApiError
      ? streamError
      : new ChatApiError('The response was interrupted. Please try again.', {
          status: 502,
        })
  } finally {
    reader.cancel().catch(() => {})
  }

  // No `complete` frame means the turn was never saved; do not present it as an answer.
  if (!completedId) {
    throw new ChatApiError('The response was interrupted. Please try again.', {
      status: 502,
    })
  }

  return { conversationId: completedId }
}
