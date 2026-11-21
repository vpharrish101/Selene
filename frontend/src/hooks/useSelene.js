import { useState, useCallback } from 'react'

const API = ''

export function useQuery() {
  const [state, setState] = useState({ data: null, loading: false, error: null })

  const run = useCallback(async (text) => {
    setState({ data: null, loading: true, error: null })
    try {
      const data = await callApi('/query', 'POST', { question: text, max_results: 5 })
      setState({ data, loading: false, error: null })
      return data
    } catch (e) {
      setState({ data: null, loading: false, error: e.message })
      return null
    }
  }, [])

  return { ...state, run }
}

export function useEntity() {
  const [state, setState] = useState({ data: null, loading: false, error: null })

  const fetch_ = useCallback(async (name) => {
    setState({ data: null, loading: true, error: null })
    try {
      const data = await callApi(`/graph/entity/${encodeURIComponent(name)}`)
      setState({ data, loading: false, error: null })
      return data
    } catch (e) {
      setState({ data: null, loading: false, error: e.message })
      return null
    }
  }, [])

  return { ...state, fetch: fetch_ }
}

export function useStats() {
  const [state, setState] = useState({ data: null, loading: false, error: null })

  const fetch_ = useCallback(async () => {
    setState(s => ({ ...s, loading: true }))
    try {
      const data = await callApi('/stats')
      setState({ data, loading: false, error: null })
    } catch (e) {
      setState({ data: null, loading: false, error: e.message })
    }
  }, [])

  return { ...state, fetch: fetch_ }
}

export function useGraphData() {
  const [state, setState] = useState({ data: null, loading: false, error: null })

  const fetch_ = useCallback(async () => {
    setState(s => ({ ...s, loading: true }))
    try {
      const data = await callApi('/graph/data')
      setState({ data, loading: false, error: null })
      return data
    } catch (e) {
      setState({ data: null, loading: false, error: e.message })
      return null
    }
  }, [])

  return { ...state, fetch: fetch_ }
}

export async function callApi(endpoint, method = 'GET', body = null, params = {}, signal) {
  const url = new URL(`${window.location.origin}${API}${endpoint}`)
  for (const [key, value] of Object.entries(params)) {
    for (const item of Array.isArray(value) ? value : [value]) {
      if (item !== null && item !== undefined && item !== '') url.searchParams.append(key, item)
    }
  }
  const opts = {
    method,
    signal,
    headers: { 'Content-Type': 'application/json' },
  }
  if (body && method !== 'GET') opts.body = JSON.stringify(body)
  const res = await fetch(url.toString(), opts)
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    const detail = typeof data?.detail === 'string'
      ? data.detail
      : Array.isArray(data?.detail)
        ? data.detail.map(issue => issue.msg).join(', ')
        : null
    throw new Error(detail || `Request failed (HTTP ${res.status})`)
  }
  if (data === null) throw new Error('The API returned an invalid response.')
  return data
}
