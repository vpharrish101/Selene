import { useEffect, useState } from 'react'
import { callApi } from './useSelene'

export function useResource(endpoint, key) {
  const [result, setResult] = useState(null)
  const identity = endpoint ? JSON.stringify([endpoint, key]) : null

  useEffect(() => {
    if (!identity) return
    const abort = new AbortController()
    const [url] = JSON.parse(identity)
    callApi(url, 'GET', null, {}, abort.signal).then(
      data => { if (!abort.signal.aborted) setResult({ identity, data, error: '' }) },
      error => { if (!abort.signal.aborted) setResult({ identity, data: null, error: error.message }) },
    )
    return () => abort.abort()
  }, [identity])

  const current = identity && result?.identity === identity ? result : null
  return { data: current?.data, error: current?.error, loading: Boolean(identity && !current) }
}
