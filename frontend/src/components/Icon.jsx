const paths = {
  chat: 'M5 5h14v11H9l-4 3V5Zm3 4h8m-8 3h5',
  atlas: 'M7 8l10 3M7 16l10-4M6 8v8m0-12a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm0 12a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm13-7a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z',
  upload: 'M12 16V4m-4 4 4-4 4 4M5 15v5h14v-5',
  send: 'M12 20V5m-6 6 6-6 6 6',
  arrow: 'M4 12h15m-6-6 6 6-6 6',
  diagonal: 'M5 19 19 5M9 5h10v10',
  close: 'm6 6 12 12M18 6 6 18',
  search: 'M10 17a7 7 0 1 0 0-14 7 7 0 0 0 0 14Zm5-2 5 5',
  route: 'M7 6h8a3 3 0 0 1 0 6H9a3 3 0 0 0 0 6h8M5 4a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm14 12a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z',
  fit: 'M8 4H4v4m12-4h4v4m0 8v4h-4m-8 0H4v-4m5-7h6v6H9z',
  plus: 'M12 5v14M5 12h14',
  minus: 'M5 12h14',
  stats: 'M5 19h14M6 15v-4m6 4V5m6 10V8',
  more: 'M5 12h.01m6.99 0H12m7 0h.01',
  code: 'm8 7-5 5 5 5m8-10 5 5-5 5m-3-13-2 16',
  file: 'M6 3h8l4 4v14H6zm8 0v5h4M9 12h6m-6 4h6',
  check: 'm5 12 4 4L19 6',
}
export default function Icon({ name, className = 'h-4 w-4' }) {
  return <svg aria-hidden="true" className={`${className} shrink-0`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={name === 'more' ? 3 : 1.6} strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>
}
