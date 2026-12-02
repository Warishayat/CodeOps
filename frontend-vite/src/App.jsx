import { useEffect, useMemo, useState } from 'react'
import './App.css'

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')
const HISTORY_KEY = 'codeops.recent-runs.v2'
const MAX_HISTORY = 6

const PIPELINE_STEPS = [
  { label: 'Validate repository URL', icon: 'link' },
  { label: 'Create job & checkpoint', icon: 'branch' },
  { label: 'Explore repository', icon: 'github' },
  { label: 'Analyze codebase', icon: 'spark' },
  { label: 'Detect bugs', icon: 'bug' },
  { label: 'Classify & prioritize', icon: 'shield' },
  { label: 'Generate & validate fixes', icon: 'file' },
  { label: 'Generate tests', icon: 'test' },
  { label: 'Human approval / PR', icon: 'check' },
  { label: 'Send final report', icon: 'mail' },
]

const INITIAL_FORM = {
  repoUrl: '',
  branch: 'codeops/bug-fixes',
  email: '',
  threadId: '',
  decision: 'approve',
  resume: false,
}

const STATUS_LABELS = {
  invalid_url: 'Invalid repository URL',
  started: 'Run started',
  url_validated: 'URL validated',
  exploration_completed: 'Repository explored',
  exploration_failed: 'Repository exploration failed',
  analysis_completed: 'Analysis completed',
  analysis_failed: 'Analysis failed',
  bug_detection_failed: 'Bug detection failed',
  classification_completed: 'Bugs classified',
  classification_failed: 'Bug classification failed',
  fixes_pushed_to_fork: 'Fixes pushed',
  fix_validation_failed: 'Fix validation failed',
  fix_bugs_failed: 'Fix generation failed',
  tests_ready: 'Tests ready',
  test_generation_failed: 'Test generation failed',
  tests_push_failed: 'Test push failed',
  approved: 'Approved',
  rejected: 'Rejected',
  pr_approved: 'PR approved',
  pr_rejected: 'PR rejected',
  pr_created: 'Pull request created',
  pr_skipped_by_user: 'PR creation skipped',
  create_pr_failed: 'PR creation failed',
  report_sent: 'Report sent',
  report_failed: 'Report delivery failed',
  completed: 'Completed',
  cancelled: 'Cancelled',
  unknown: 'Unknown status',
}

// --------------------------------------------------
// API helper
// --------------------------------------------------

async function api(path, { threadId, ...options } = {}) {
  const headers = { Accept: 'application/json', ...(options.headers || {}) }
  if (options.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json'
  if (threadId) headers['X-Thread-Id'] = threadId

  let response
  try {
    response = await fetch(`${API_BASE}${path}`, { ...options, headers })
  } catch {
    throw new Error('Cannot reach the backend. Start the FastAPI server on port 8000 and try again.')
  }

  const raw = await response.text()
  let payload = raw
  try {
    payload = raw ? JSON.parse(raw) : null
  } catch {
    /* keep plain text */
  }

  if (!response.ok) {
    const detail = payload?.detail ?? payload?.message ?? `Request failed (${response.status})`
    const error = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail))
    error.status = response.status
    throw error
  }
  return payload
}

// --------------------------------------------------
// Small utilities
// --------------------------------------------------

function Icon({ name, size = 18, strokeWidth = 1.8, className = '' }) {
  const props = {
    width: size,
    height: size,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth,
    strokeLinecap: 'round',
    strokeLinejoin: 'round',
    className,
    'aria-hidden': true,
  }
  switch (name) {
    case 'logo':
      return <svg {...props}><path d="m8 6-6 6 6 6" /><path d="m16 6 6 6-6 6" /><path d="m14 4-4 16" /></svg>
    case 'github':
      return <svg {...props}><path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.9a3.4 3.4 0 0 0-.9-2.6c3.1-.4 6.4-1.5 6.4-7A5.4 5.4 0 0 0 20 4.8 5 5 0 0 0 19.9 1S18.7.7 16 2.5a13 13 0 0 0-7 0C6.3.7 5.1 1 5.1 1A5 5 0 0 0 5 4.8a5.4 5.4 0 0 0-1.5 3.8c0 5.5 3.3 6.6 6.4 7a3.4 3.4 0 0 0-.9 2.6V22" /></svg>
    case 'spark':
      return <svg {...props}><path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8" /><circle cx="12" cy="12" r="3" /></svg>
    case 'arrow':
      return <svg {...props}><path d="M5 12h14M13 6l6 6-6 6" /></svg>
    case 'check':
      return <svg {...props}><path d="m5 12 4 4L19 6" /></svg>
    case 'alert':
      return <svg {...props}><path d="M12 9v4M12 17h.01" /><path d="M10.3 3.9 2.6 17a2 2 0 0 0 1.7 3h15.4a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" /></svg>
    case 'clock':
      return <svg {...props}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></svg>
    case 'copy':
      return <svg {...props}><rect x="9" y="9" width="12" height="12" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg>
    case 'download':
      return <svg {...props}><path d="M12 3v12M7 10l5 5 5-5" /><path d="M5 21h14" /></svg>
    case 'refresh':
      return <svg {...props}><path d="M21 12a9 9 0 1 1-2.6-6.4" /><path d="M21 3v6h-6" /></svg>
    case 'chevron':
      return <svg {...props}><path d="m6 9 6 6 6-6" /></svg>
    case 'link':
      return <svg {...props}><path d="M10 13a5 5 0 0 0 7.5.5l3-3A5 5 0 0 0 13.5 3.5l-1.7 1.7" /><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3A5 5 0 0 0 10.5 20.5l1.7-1.7" /></svg>
    case 'mail':
      return <svg {...props}><rect x="2" y="4" width="20" height="16" rx="2" /><path d="m2 7 10 6 10-6" /></svg>
    case 'branch':
      return <svg {...props}><circle cx="6" cy="5" r="2" /><circle cx="6" cy="19" r="2" /><circle cx="18" cy="7" r="2" /><path d="M6 7v10M18 9a8 8 0 0 1-8 8H6" /></svg>
    case 'bug':
      return <svg {...props}><rect x="8" y="6" width="8" height="14" rx="4" /><path d="M8 12H4M20 12h-4M9 6l-1.5-2M15 6l1.5-2M9 20l-1.5 2M15 20l1.5 2" /></svg>
    case 'file':
      return <svg {...props}><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z" /><path d="M14 3v5h5M9 13h6M9 17h6" /></svg>
    case 'test':
      return <svg {...props}><path d="m9 3 6 3-2 5 4 2-3 8-5-3-4 2 2-6-3-3 5-3Z" /></svg>
    case 'shield':
      return <svg {...props}><path d="M12 3 5 6v5c0 4.4 3 8.2 7 10 4-1.8 7-5.6 7-10V6Z" /><path d="m9 12 2 2 4-4" /></svg>
    case 'loader':
      return <svg {...props} className={`spin ${className}`}><path d="M12 3a9 9 0 1 0 9 9" /></svg>
    default:
      return <svg {...props}><circle cx="12" cy="12" r="9" /></svg>
  }
}

function humanize(value) {
  return String(value ?? '')
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function statusLabel(status) {
  const key = String(status || 'unknown').toLowerCase()
  return STATUS_LABELS[key] || humanize(key)
}

function asArray(value) {
  if (value == null) return []
  if (Array.isArray(value)) return value
  if (typeof value === 'object') {
    return Object.entries(value).map(([key, item]) => ({
      key,
      ...(item && typeof item === 'object' ? item : { value: item }),
    }))
  }
  return [value]
}

function errorList(detail = {}) {
  const rows = [...asArray(detail.errors), ...asArray(detail.error)]
    .filter((item) => item != null && item !== '')
    .map((item) => (typeof item === 'string' ? item : JSON.stringify(item)))
  return [...new Set(rows)]
}

function readHistory() {
  try {
    const parsed = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]')
    return Array.isArray(parsed) ? parsed.slice(0, MAX_HISTORY) : []
  } catch {
    return []
  }
}

function saveHistory(items) {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, MAX_HISTORY)))
  } catch {
    /* storage may be disabled */
  }
}

function normalizeRepoUrl(value) {
  const trimmed = String(value || '').trim()
  if (!trimmed) return ''
  return /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`
}

function parseGithubRepo(value) {
  try {
    const url = new URL(normalizeRepoUrl(value))
    const host = url.hostname.toLowerCase().replace(/^www\./, '')
    if (host !== 'github.com') return null
    const parts = url.pathname.replace(/\.git$/i, '').split('/').filter(Boolean)
    if (parts.length !== 2) return null
    return {
      owner: parts[0],
      name: parts[1],
      url: `https://github.com/${parts[0]}/${parts[1]}`,
    }
  } catch {
    return null
  }
}

function statusTone(status, detail = {}, needsApproval = false) {
  const text = String(status || '').toLowerCase()
  const approval = String(detail.approval_status || '').toLowerCase()
  if (/invalid|fail|error|cancel/.test(text) || approval === 'rejected' || /pr_rejected/.test(text)) {
    return 'danger'
  }
  if (needsApproval || /approval|waiting|pending/.test(text)) return 'warning'
  if (errorList(detail).length > 0) return 'warning'
  if (/report_sent|completed|success|pr_created|approved/.test(text)) return 'success'
  return 'info'
}

function needsApproval(status, detail = {}) {
  const text = String(status || '').toLowerCase()
  const approval = String(detail.approval_status || 'pending').toLowerCase()
  if (['approved', 'approve', 'rejected', 'reject'].includes(approval)) return false
  if (/invalid|fail|error|cancel|reject|pr_created|report_sent|pr_skipped/.test(text)) return false
  if (text === 'tests_ready') return approval === 'pending'
  if (/waiting_for_approval|awaiting_approval|pending_approval/.test(text)) return true
  return asArray(detail.__interrupt__).length > 0 && approval === 'pending'
}

function progressForStatus(status) {
  const text = String(status || '').toLowerCase()
  if (!text) return { done: -1, failed: -1 }
  if (text === 'invalid_url') return { done: -1, failed: 0 }
  if (/report_sent|completed|success/.test(text)) return { done: PIPELINE_STEPS.length - 1, failed: -1 }
  if (/report_failed/.test(text)) return { done: 8, failed: 9 }
  if (/pr_|create_pr/.test(text)) return { done: 8, failed: -1 }
  if (/tests?_/.test(text)) return { done: /fail/.test(text) ? 6 : 7, failed: /fail/.test(text) ? 7 : -1 }
  if (/fix|fixes/.test(text)) return { done: /fail/.test(text) ? 5 : 6, failed: /fail/.test(text) ? 6 : -1 }
  if (/classif/.test(text)) return { done: /fail/.test(text) ? 4 : 5, failed: /fail/.test(text) ? 5 : -1 }
  if (/bug/.test(text)) return { done: /fail/.test(text) ? 3 : 4, failed: /fail/.test(text) ? 4 : -1 }
  if (/analy/i.test(text)) return { done: /fail/.test(text) ? 2 : 3, failed: /fail/.test(text) ? 3 : -1 }
  if (/explor/.test(text)) return { done: /fail/.test(text) ? 1 : 2, failed: /fail/.test(text) ? 2 : -1 }
  return { done: 1, failed: -1 }
}

function formatRelative(timestamp) {
  if (!timestamp) return ''
  const seconds = Math.max(0, Math.round((Date.now() - timestamp) / 1000))
  if (seconds < 45) return 'just now'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  return new Date(timestamp).toLocaleDateString()
}

// --------------------------------------------------
// Presentational components
// --------------------------------------------------

function DataTree({ value }) {
  if (value == null) return <span className="data-empty">—</span>
  if (Array.isArray(value)) {
    if (!value.length) return <span className="data-empty">Empty</span>
    return (
      <ul className="data-list">
        {value.map((item, index) => (
          <li key={index}><DataTree value={item} /></li>
        ))}
      </ul>
    )
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value)
    if (!entries.length) return <span className="data-empty">Empty</span>
    return (
      <div className="data-object">
        {entries.map(([key, item]) => (
          <div className="data-row" key={key}>
            <span className="data-key">{humanize(key)}</span>
            <div className="data-val"><DataTree value={item} /></div>
          </div>
        ))}
      </div>
    )
  }
  if (typeof value === 'boolean') {
    return <span className={`data-bool ${value ? 'is-true' : ''}`}>{value ? 'Yes' : 'No'}</span>
  }
  if (typeof value === 'string' && value.length > 180) {
    return <p className="wrapped-text">{value}</p>
  }
  return <span className="data-value">{String(value)}</span>
}

function CodeViewer({ filePath, code, accent = false }) {
  const shown = String(code ?? '')
  return (
    <details className={`code-viewer ${accent ? 'accent' : ''}`}>
      <summary>
        <Icon name="file" size={15} />
        <span>{filePath}</span>
        <Icon name="chevron" size={15} className="chevron" />
      </summary>
      <pre>{shown.length > 6000 ? `${shown.slice(0, 6000)}\n… truncated` : shown}</pre>
    </details>
  )
}

function BugCard({ bug, index }) {
  const item = bug && typeof bug === 'object' ? bug : { description: String(bug) }
  const itemFile = item.file_path || item.file || item.path
  const line = item.line_number ?? item.line
  const severity = String(item.severity || item.priority || 'info').toLowerCase()
  const known = [
    'title', 'name', 'file_path', 'file', 'path', 'line_number', 'line',
    'severity', 'priority', 'description', 'evidence', 'recommendation',
    'impact', 'classification_reasoning',
  ]
  const extras = Object.entries(item)
    .filter(([key, value]) => !known.includes(key) && value != null && value !== '')

  return (
    <article className="bug-card">
      <div className="bug-card-head">
        <div className="bug-title-wrap">
          <span className="bug-index">{String(index + 1).padStart(2, '0')}</span>
          <h4>{item.title || item.name || `Finding ${index + 1}`}</h4>
        </div>
        <div className="badge-row">
          {item.severity && <span className={`badge sev-${severity}`}>{humanize(severity)}</span>}
          {item.priority && <span className="badge badge-soft">{humanize(item.priority)}</span>}
        </div>
      </div>

      {(itemFile || line != null) && (
        <div className="bug-location">
          <Icon name="file" size={14} />
          <span>{itemFile || 'Unknown file'}{line != null ? ` · line ${line}` : ''}</span>
        </div>
      )}

      {item.description && <p className="bug-description">{String(item.description)}</p>}

      {item.evidence && (
        <div className="inline-code">
          <span>Evidence</span>
          <code>{String(item.evidence)}</code>
        </div>
      )}

      {item.recommendation && (
        <p className="bug-recommendation">
          <Icon name="spark" size={14} /> {String(item.recommendation)}
        </p>
      )}

      {(item.impact || item.classification_reasoning) && (
        <div className="note-grid">
          {item.impact && (
            <div><span>Impact</span><p>{String(item.impact)}</p></div>
          )}
          {item.classification_reasoning && (
            <div><span>Why this priority</span><p>{String(item.classification_reasoning)}</p></div>
          )}
        </div>
      )}

      {extras.length > 0 && (
        <div className="extra-chips">
          {extras.slice(0, 8).map(([key, value]) => (
            <span key={key} className="mini-chip">
              {humanize(key)}: {typeof value === 'object' ? JSON.stringify(value) : String(value)}
            </span>
          ))}
        </div>
      )}
    </article>
  )
}

function ResultsPanel({
  result,
  tab,
  onTab,
  onDecision,
  decisionBusy,
  decisionNote,
  onCopy,
  onDownload,
  onReset,
}) {
  const detail = result.detail || {}
  const bugs = asArray(detail.classified_bugs?.length ? detail.classified_bugs : detail.bugs)
  const fixedFiles = detail.validated_files && Object.keys(detail.validated_files).length
    ? detail.validated_files
    : detail.fixed_files || {}
  const testFiles = detail.test_files || {}
  const testResults = asArray(detail.test_results)
  const fixSummaries = asArray(detail.fix_summaries)
  const errors = errorList(detail)
  const approval = String(detail.approval_status || 'pending').toLowerCase()
  const repoLabel = [detail.repo_owner, detail.repo_name].filter(Boolean).join('/')
    || normalizeRepoUrl(detail.repo_url || '').replace(/^https?:\/\//, '')
  const awaitingApproval = needsApproval(result.status, detail)
  const tone = statusTone(result.status, detail, awaitingApproval)
  const prStatus = awaitingApproval
    ? 'Required'
    : approval === 'approved'
      ? 'Approved'
      : approval === 'rejected'
        ? 'Rejected'
        : /pr_created/.test(String(result.status || ''))
          ? 'Approved'
          : 'Not required'

  const tabs = [
    { id: 'overview', label: 'Overview', icon: 'spark' },
    { id: 'bugs', label: 'Bugs', icon: 'bug', count: bugs.length },
    { id: 'fixes', label: 'Fixes', icon: 'file', count: Object.keys(fixedFiles).length },
    { id: 'tests', label: 'Tests', icon: 'test', count: Object.keys(testFiles).length },
    { id: 'analysis', label: 'Analysis', icon: 'shield' },
    { id: 'json', label: 'Raw JSON', icon: 'branch' },
  ]

  const statusKey = String(result.status || '').toLowerCase()
  const fallbackSummary = awaitingApproval
    ? `CodeOps found ${bugs.length} bug(s), prepared fixes for ${Object.keys(fixedFiles).length} file(s), and generated ${Object.keys(testFiles).length} test file(s). Review the changed files and approve to create the pull request.`
    : statusKey === 'invalid_url'
      ? 'The repository URL could not be validated, so the pipeline stopped before exploring the codebase.'
      : `CodeOps finished this run with status "${statusLabel(result.status)}". It found ${bugs.length} bug(s), fixed ${Object.keys(fixedFiles).length} file(s), and generated ${Object.keys(testFiles).length} test file(s).`
  const summaryText = String(detail.report_summary || '').trim() || fallbackSummary

  return (
    <section className="results" aria-live="polite">
      <div className="results-head">
        <div>
          <div className="eyebrow"><span className="eyebrow-line" /> Results</div>
          <h2>Pipeline report</h2>
          <p className="results-sub">
            {repoLabel || 'Repository analysis'}
            {detail.fix_branch ? <span className="sub-branch">{detail.fix_branch}</span> : null}
          </p>
        </div>
        <div className="results-actions">
          <button type="button" className="btn btn-ghost" onClick={onDownload}>
            <Icon name="download" size={16} /> Download JSON
          </button>
          <button type="button" className="btn btn-ghost" onClick={onReset}>
            <Icon name="refresh" size={16} /> New run
          </button>
        </div>
      </div>

      <div className={`status-banner tone-${tone}`}>
        <div className="status-icon">
          <Icon name={tone === 'danger' ? 'alert' : tone === 'warning' ? 'clock' : 'check'} size={20} />
        </div>
        <div className="status-copy">
          <strong>{statusLabel(result.status)}</strong>
          <p>
            {tone === 'success'
              ? 'The pipeline finished and the report is ready.'
              : tone === 'warning'
                ? 'The pipeline is waiting for a decision or finished with warnings.'
                : tone === 'danger'
                  ? 'The pipeline stopped before finishing. Review the details below.'
                  : 'The pipeline returned a result.'}
          </p>
        </div>
        <div className="status-meta">
          <span className="meta-chip">Run <b>{String(result.run_id).slice(0, 12)}</b></span>
          <span className="meta-chip">Job <b>{detail.job_id || '—'}</b></span>
        </div>
      </div>

      <div className="stat-grid">
        <div className="stat-card">
          <span className="stat-icon stat-indigo"><Icon name="bug" size={18} /></span>
          <div><strong>{bugs.length}</strong><span>Bugs found</span></div>
        </div>
        <div className="stat-card">
          <span className="stat-icon stat-teal"><Icon name="file" size={18} /></span>
          <div><strong>{Object.keys(fixedFiles).length}</strong><span>Files fixed</span></div>
        </div>
        <div className="stat-card">
          <span className="stat-icon stat-violet"><Icon name="test" size={18} /></span>
          <div><strong>{Object.keys(testFiles).length}</strong><span>Tests created</span></div>
        </div>
        <div className="stat-card">
          <span className="stat-icon stat-amber"><Icon name="shield" size={18} /></span>
          <div><strong>{prStatus}</strong><span>PR approval</span></div>
        </div>
      </div>

      {awaitingApproval && (
        <div className="approval-card">
          <div className="approval-copy">
            <span className="approval-icon"><Icon name="shield" size={20} /></span>
            <div>
              <h3>Human approval required</h3>
              <p>Review the generated fixes and decide whether CodeOps should create the pull request.</p>
            </div>
          </div>
          <div className="approval-actions">
            <button
              type="button"
              className="btn btn-secondary"
              disabled={decisionBusy}
              onClick={() => onDecision('reject')}
            >
              Reject
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={decisionBusy}
              onClick={() => onDecision('approve')}
            >
              {decisionBusy ? <Icon name="loader" size={16} /> : <Icon name="check" size={16} />}
              Approve &amp; create PR
            </button>
          </div>
          {decisionNote && <p className="approval-note">{decisionNote}</p>}
        </div>
      )}

      {!awaitingApproval && decisionNote && (
        <div className="decision-note"><Icon name="check" size={15} /> {decisionNote}</div>
      )}

      <div className="detail-card">
        <div className="tabs" role="tablist" aria-label="Result sections">
          {tabs.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={tab === item.id}
              className={`tab ${tab === item.id ? 'active' : ''}`}
              onClick={() => onTab(item.id)}
            >
              <Icon name={item.icon} size={15} /> {item.label}
              {item.count != null && <span className="tab-count">{item.count}</span>}
            </button>
          ))}
        </div>

        <div className="tab-panel" role="tabpanel">
          {tab === 'overview' && (
            <div className="overview-grid">
              <div className="overview-main">
                {errors.length > 0 && (
                  <div className="error-box overview-errors">
                    <strong>Warnings &amp; errors</strong>
                    <ul>{errors.map((err, index) => <li key={index}>{err}</li>)}</ul>
                  </div>
                )}
                <h3 className="section-title">Report summary</h3>
                <p className="summary-text">
                  {summaryText}
                </p>
                {detail.diff_summary && (
                  <>
                    <h3 className="section-title">Change summary</h3>
                    <p className="summary-text">{String(detail.diff_summary)}</p>
                  </>
                )}
                {detail.pr_url && (
                  <a className="pr-link" href={detail.pr_url} target="_blank" rel="noreferrer">
                    <Icon name="github" size={16} /> Open pull request <Icon name="arrow" size={15} />
                  </a>
                )}
              </div>
              <div className="overview-side">
                <h3 className="section-title">Run details</h3>
                <dl className="detail-list">
                  <div><dt>Repository</dt><dd>{repoLabel || '—'}</dd></div>
                  <div><dt>Run ID</dt><dd className="mono">{result.run_id}</dd></div>
                  <div><dt>Job ID</dt><dd className="mono">{detail.job_id || '—'}</dd></div>
                  <div><dt>Status</dt><dd>{statusLabel(result.status)}</dd></div>
                  <div><dt>Approval</dt><dd>{prStatus}</dd></div>
                  <div><dt>Fix branch</dt><dd className="mono">{detail.fix_branch || '—'}</dd></div>
                  <div><dt>Recipient</dt><dd>{detail.recipient_email || detail.report_recipient || '—'}</dd></div>
                  <div><dt>Email sent</dt><dd>{detail.report_email_sent ? 'Yes' : 'No'}</dd></div>
                </dl>
              </div>
            </div>
          )}

          {tab === 'bugs' && (bugs.length
            ? <div className="bug-list">{bugs.map((bug, index) => <BugCard key={index} bug={bug} index={index} />)}</div>
            : (
              <div className="empty-state">
                <Icon name="check" size={24} />
                <strong>No bugs detected</strong>
                <p>The analysis did not find issues that met the detection criteria.</p>
              </div>
            ))}

          {tab === 'fixes' && (
            <div className="stack">
              {fixSummaries.length > 0 && (
                <div>
                  <h3 className="section-title">Generated fix notes</h3>
                  <div className="fix-list">
                    {fixSummaries.map((item, index) => (
                      <div className="fix-item" key={index}>
                        <Icon name="file" size={16} />
                        <div>
                          <strong>{item.file_path || item.file || `Fix ${index + 1}`}</strong>
                          <p>{item.summary || humanize(item.value || '')}</p>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              <div>
                <h3 className="section-title">Validated files</h3>
                {Object.keys(fixedFiles).length
                  ? (
                    <div className="viewer-list">
                      {Object.entries(fixedFiles).map(([path, code]) => (
                        <CodeViewer key={path} filePath={path} code={code} accent />
                      ))}
                    </div>
                  )
                  : <p className="muted-text">No validated fixes were returned.</p>}
              </div>
              {detail.diff_summary && (
                <div>
                  <h3 className="section-title">Diff summary</h3>
                  <p className="summary-text">{String(detail.diff_summary)}</p>
                </div>
              )}
            </div>
          )}

          {tab === 'tests' && (
            <div className="stack">
              {testResults.length > 0 && (
                <div className="test-grid">
                  {testResults.map((item, index) => {
                    const obj = typeof item === 'object' ? item : { value: item }
                    const passed = /pass|valid|success/i.test(String(obj.status || ''))
                    return (
                      <div className="test-card" key={index}>
                        <span className={`test-status ${passed ? 'ok' : 'bad'}`}>
                          <Icon name={passed ? 'check' : 'alert'} size={15} /> {humanize(obj.status || 'unknown')}
                        </span>
                        <strong>{obj.test_file || obj.key || `Test ${index + 1}`}</strong>
                        {obj.source_file && <p>Source: {obj.source_file}</p>}
                        {obj.notes && <p className="muted-text">{String(obj.notes)}</p>}
                        {obj.error && <p className="error-text">{String(obj.error)}</p>}
                      </div>
                    )
                  })}
                </div>
              )}
              <div>
                <h3 className="section-title">Test files</h3>
                {Object.keys(testFiles).length
                  ? (
                    <div className="viewer-list">
                      {Object.entries(testFiles).map(([path, code]) => (
                        <CodeViewer key={path} filePath={path} code={code} />
                      ))}
                    </div>
                  )
                  : <p className="muted-text">No test files were generated.</p>}
              </div>
              {errors.length > 0 && (
                <div className="error-box">
                  <strong>Warnings &amp; errors</strong>
                  <ul>{errors.map((err, index) => <li key={index}>{err}</li>)}</ul>
                </div>
              )}
            </div>
          )}

          {tab === 'analysis' && (
            <div>
              <h3 className="section-title">Repository analysis</h3>
              {detail.repo_analysis && Object.keys(detail.repo_analysis).length
                ? <DataTree value={detail.repo_analysis} />
                : <p className="muted-text">No analysis payload was returned.</p>}
            </div>
          )}

          {tab === 'json' && (
            <div>
              <div className="json-toolbar">
                <span>Full pipeline state</span>
                <button type="button" className="btn btn-ghost btn-sm" onClick={onCopy}>
                  <Icon name="copy" size={15} /> Copy JSON
                </button>
              </div>
              <pre className="json-view">{JSON.stringify(detail, null, 2)}</pre>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}

// --------------------------------------------------
// App
// --------------------------------------------------

function App() {
  const [form, setForm] = useState(INITIAL_FORM)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [health, setHealth] = useState('checking')
  const [mode, setMode] = useState('idle')
  const [phase, setPhase] = useState(0)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null)
  const [tab, setTab] = useState('overview')
  const [history, setHistory] = useState(readHistory)
  const [toast, setToast] = useState('')
  const [decisionBusy, setDecisionBusy] = useState(false)
  const [decisionNote, setDecisionNote] = useState('')

  const busy = mode !== 'idle'
  const running = mode === 'running'
  const threadId = useMemo(
    () => result?.detail?.job_id || form.threadId.trim() || '',
    [result, form.threadId],
  )

  useEffect(() => {
    let cancelled = false
    api('/health')
      .then((data) => { if (!cancelled) setHealth(data?.status === 'ok' ? 'ok' : 'error') })
      .catch(() => { if (!cancelled) setHealth('error') })
    return () => { cancelled = true }
  }, [])

  useEffect(() => {
    if (!running) return undefined
    const timer = setInterval(() => {
      setPhase((current) => Math.min(current + 1, PIPELINE_STEPS.length - 2))
    }, 5500)
    return () => clearInterval(timer)
  }, [running])

  useEffect(() => {
    if (!toast) return undefined
    const timer = setTimeout(() => setToast(''), 2600)
    return () => clearTimeout(timer)
  }, [toast])

  function recheckHealth() {
    setHealth('checking')
    api('/health')
      .then((data) => setHealth(data?.status === 'ok' ? 'ok' : 'error'))
      .catch(() => setHealth('error'))
  }

  function updateField(key, value) {
    setForm((current) => ({ ...current, [key]: value }))
  }

  function pushHistory(entry) {
    const next = [entry, ...history.filter((item) => item.runId !== entry.runId)]
      .slice(0, MAX_HISTORY)
    setHistory(next)
    saveHistory(next)
  }

  function removeHistory(runId) {
    const next = history.filter((item) => item.runId !== runId)
    setHistory(next)
    saveHistory(next)
  }

  function clearHistory() {
    setHistory([])
    saveHistory([])
  }

  function applyResult(runId, detail) {
    const normalized = {
      run_id: runId || detail?.job_id || 'unknown',
      status: detail?.current_status || 'unknown',
      detail: detail || {},
    }
    setResult(normalized)
    setTab('overview')
    setDecisionNote('')
    pushHistory({
      runId: normalized.run_id,
      threadId: normalized.detail?.job_id || '',
      status: normalized.status,
      repoUrl: normalized.detail?.repo_url || '',
      at: Date.now(),
    })
  }

  async function handleSubmit(event) {
    event.preventDefault()
    setError('')

    const repo = parseGithubRepo(form.repoUrl)
    if (!repo) {
      setError('Enter a GitHub repository like https://github.com/owner/repo or owner/repo.')
      return
    }
    if (form.email.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim())) {
      setError('Enter a valid report email address, or leave the field empty.')
      return
    }

    setResult(null)
    setPhase(0)
    setMode('running')

    const payload = {
      repo_url: repo.url,
      branch: form.branch.trim() || 'codeops/bug-fixes',
      email: form.email.trim() || null,
    }
    if (form.threadId.trim()) payload.thread_id = form.threadId.trim()
    if (form.resume) {
      payload.resume = true
      payload.decision = form.decision
    }

    try {
      const data = await api('/runs', { method: 'POST', body: JSON.stringify(payload) })
      const detail = data?.detail ?? data ?? {}
      applyResult(data?.run_id, detail)
    } catch (err) {
      setError(err.message)
    } finally {
      setMode('idle')
    }
  }

  async function loadRun(entry) {
    setError('')
    setResult(null)
    setMode('loading')
    if (entry.repoUrl) updateField('repoUrl', entry.repoUrl)
    try {
      const detail = await api(`/runs/${encodeURIComponent(entry.runId)}`, {
        threadId: entry.threadId,
      })
      setResult({
        run_id: entry.runId,
        status: detail?.current_status || 'unknown',
        detail: detail || {},
      })
      setTab('overview')
      setDecisionNote('')
    } catch (err) {
      if (err.status === 404 || err.status === 400) {
        removeHistory(entry.runId)
        setError('That saved run is no longer available on the backend. Start a new run to continue.')
      } else {
        setError(err.message)
      }
    } finally {
      setMode('idle')
    }
  }

  async function handleDecision(decision) {
    if (!result) return
    if (!threadId) {
      setDecisionNote('This run has no job ID, so a decision cannot be submitted.')
      return
    }
    setDecisionBusy(true)
    setDecisionNote('')
    try {
      const data = await api(`/hitl/${encodeURIComponent(result.run_id)}/decision`, {
        method: 'POST',
        threadId,
        body: JSON.stringify({ decision }),
      })

      if (data?.detail) {
        // The backend finishes PR creation / reporting and returns the full
        // updated state, so refresh everything instead of patching two fields.
        applyResult(result.run_id, data.detail)
      } else {
        setResult((current) => ({
          ...current,
          status: data?.status || current.status,
          detail: {
            ...current.detail,
            approval_status:
              data?.decision === 'approve' ? 'approved'
                : data?.decision === 'reject' ? 'rejected'
                  : decision,
            current_status: data?.status || current.status,
          },
        }))
      }

      setDecisionNote(
        data?.already_decided
          ? 'This decision was already recorded. The latest run state has been loaded.'
          : `Decision recorded: ${decision}. The backend finished the run with status: ${statusLabel(data?.status).toLowerCase()}.`,
      )
    } catch (err) {
      setDecisionNote(err.message)
      // If the decision was saved but finishing the run failed (or another tab
      // already handled it), pull the latest backend state so the UI unsticks.
      if (err.status >= 400) {
        try {
          const latest = await api(`/runs/${encodeURIComponent(result.run_id)}`, { threadId })
          applyResult(result.run_id, latest)
          setDecisionNote(err.message)
        } catch {
          /* keep the original message */
        }
      }
    } finally {
      setDecisionBusy(false)
    }
  }

  async function copyJson() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(result?.detail || {}, null, 2))
      setToast('JSON copied to clipboard')
    } catch {
      setToast('Clipboard is not available in this browser')
    }
  }

  function downloadJson() {
    const blob = new Blob([JSON.stringify(result?.detail || {}, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `codeops-${result?.run_id || 'run'}.json`
    anchor.click()
    URL.revokeObjectURL(url)
    setToast('Report downloaded')
  }

  function reset() {
    setResult(null)
    setError('')
    setDecisionNote('')
    setTab('overview')
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  const progress = result ? progressForStatus(result.status) : { done: -1, failed: -1 }
  const activePhase = running ? Math.min(phase, PIPELINE_STEPS.length - 1) : -1

  return (
    <div className="app-shell">
      <div className="ambient" aria-hidden="true" />

      <header className="topbar">
        <a className="brand" href="#workspace">
          <span className="brand-mark"><Icon name="logo" size={21} /></span>
          <span className="brand-text">
            <strong>CodeOps</strong>
            <small>Autonomous software engineering</small>
          </span>
        </a>
        <div className="topbar-actions">
          <button
            type="button"
            className={`health-pill ${health}`}
            onClick={recheckHealth}
            title="Check backend status"
          >
            <span className="health-dot" />
            {health === 'checking' ? 'Checking API' : health === 'ok' ? 'API online' : 'API offline'}
          </button>
          <a className="top-link" href="#workspace">Workspace</a>
        </div>
      </header>

      <main>
        <section className="hero">
          <span className="hero-badge">
            <span className="hero-badge-dot" /> LangGraph pipeline · human in the loop
          </span>
          <h1>Give it a repo.<br /><span>Get a verified fix.</span></h1>
          <p className="hero-sub">
            CodeOps explores your codebase, detects and classifies real bugs, writes fixes
            with tests, and prepares a pull request for your approval.
          </p>
          <div className="hero-points">
            <span><Icon name="github" size={15} /> GitHub MCP</span>
            <span><Icon name="test" size={15} /> Tests included</span>
            <span><Icon name="shield" size={15} /> Approval before PR</span>
          </div>
        </section>

        <div className="workspace" id="workspace">
          <section className="card form-card">
            <div className="card-head">
              <div>
                <div className="eyebrow"><span className="eyebrow-line" /> Configure</div>
                <h2>Start a pipeline run</h2>
              </div>
              <span className="step-chip">01</span>
            </div>

            <form onSubmit={handleSubmit} noValidate>
              <div className="field">
                <label htmlFor="repoUrl">Repository URL <span className="required">*</span></label>
                <div className="input-wrap">
                  <Icon name="github" size={18} />
                  <input
                    id="repoUrl"
                    type="text"
                    required
                    value={form.repoUrl}
                    onChange={(event) => updateField('repoUrl', event.target.value)}
                    placeholder="https://github.com/owner/repository"
                    autoComplete="off"
                    spellCheck="false"
                  />
                </div>
                <small><code>owner/repo</code> also works — the URL is normalized automatically.</small>
              </div>

              <div className="field-row">
                <div className="field">
                  <label htmlFor="branch">Fix branch</label>
                  <div className="input-wrap">
                    <Icon name="branch" size={17} />
                    <input
                      id="branch"
                      type="text"
                      value={form.branch}
                      onChange={(event) => updateField('branch', event.target.value)}
                      placeholder="codeops/bug-fixes"
                      spellCheck="false"
                    />
                  </div>
                </div>
                <div className="field">
                  <label htmlFor="email">Report email <span className="optional">optional</span></label>
                  <div className="input-wrap">
                    <Icon name="mail" size={17} />
                    <input
                      id="email"
                      type="email"
                      value={form.email}
                      onChange={(event) => updateField('email', event.target.value)}
                      placeholder="you@company.com"
                    />
                  </div>
                </div>
              </div>

              <button
                type="button"
                className="advanced-toggle"
                onClick={() => setShowAdvanced((value) => !value)}
                aria-expanded={showAdvanced}
              >
                <Icon name="chevron" size={16} className={showAdvanced ? 'rotated' : ''} />
                Advanced options
                <span>resume a paused run</span>
              </button>

              {showAdvanced && (
                <div className="advanced-panel">
                  <div className="field-row">
                    <div className="field">
                      <label htmlFor="threadId">Thread / job ID</label>
                      <div className="input-wrap">
                        <Icon name="branch" size={17} />
                        <input
                          id="threadId"
                          type="text"
                          value={form.threadId}
                          onChange={(event) => updateField('threadId', event.target.value)}
                          placeholder="codeops-a1b2c3d4"
                          spellCheck="false"
                        />
                      </div>
                    </div>
                    <div className="field">
                      <label htmlFor="decision">Decision on resume</label>
                      <select
                        id="decision"
                        value={form.decision}
                        onChange={(event) => updateField('decision', event.target.value)}
                      >
                        <option value="approve">Approve PR creation</option>
                        <option value="reject">Reject PR creation</option>
                      </select>
                    </div>
                  </div>
                  <label className="check-field">
                    <input
                      type="checkbox"
                      checked={form.resume}
                      onChange={(event) => updateField('resume', event.target.checked)}
                    />
                    <span>Resume an existing HITL checkpoint instead of starting a new run</span>
                  </label>
                </div>
              )}

              {error && (
                <div className="alert" role="alert">
                  <Icon name="alert" size={18} />
                  <div><strong>Request failed</strong><p>{error}</p></div>
                </div>
              )}

              {health === 'error' && (
                <div className="alert alert-soft" role="status">
                  <Icon name="alert" size={18} />
                  <div>
                    <strong>Backend is offline</strong>
                    <p>Start the API with <code>uvicorn app:app --reload</code> in the Backend folder, then retry.</p>
                  </div>
                </div>
              )}

              <div className="form-actions">
                <button type="submit" className="btn btn-primary btn-run" disabled={busy} aria-busy={busy}>
                  {mode === 'running' ? <Icon name="loader" size={19} /> : <Icon name="spark" size={19} />}
                  {mode === 'running'
                    ? 'Pipeline is running…'
                    : mode === 'loading'
                      ? 'Loading run…'
                      : 'Analyze & fix bugs'}
                  {!busy && <Icon name="arrow" size={18} />}
                </button>
                <p className="run-note">
                  <Icon name="clock" size={15} />
                  A full run can take a few minutes. The report appears here when it finishes.
                </p>
              </div>
            </form>
          </section>

          <aside className="card plan-card">
            <div className="plan-head">
              <div>
                <h3>Pipeline plan</h3>
                <p>Ten stages, one clean run</p>
              </div>
              <span className={`plan-state ${running ? 'is-live' : result ? `tone-${statusTone(result.status, result.detail, needsApproval(result.status, result.detail))}` : ''}`}>
                {running ? 'Running' : result ? statusLabel(result.status) : 'Ready'}
              </span>
            </div>

            <ol className="plan-list">
              {PIPELINE_STEPS.map((step, index) => {
                const done = running ? index < activePhase : result ? index <= progress.done : false
                const active = running && index === activePhase
                const failed = !running && result ? index === progress.failed : false
                return (
                  <li
                    key={step.label}
                    className={`${done ? 'done' : ''} ${active ? 'active' : ''} ${failed ? 'failed' : ''}`}
                  >
                    <span className="plan-icon">
                      {failed
                        ? <Icon name="alert" size={13} />
                        : done
                          ? <Icon name="check" size={13} />
                          : active
                            ? <Icon name="loader" size={14} />
                            : <Icon name={step.icon} size={14} />}
                    </span>
                    <span className="plan-label">{step.label}</span>
                    {active && <span className="live-tag">LIVE</span>}
                  </li>
                )
              })}
            </ol>

            <div className="recent-block">
              <div className="recent-head">
                <h3>Recent runs</h3>
                <div className="recent-head-actions">
                  <span className="recent-count">{history.length}</span>
                  {history.length > 0 && (
                    <button type="button" className="link-btn" onClick={clearHistory}>Clear</button>
                  )}
                </div>
              </div>
              {history.length > 0 ? (
                <ul className="recent-list">
                  {history.map((item) => (
                    <li key={item.runId}>
                      <button type="button" disabled={busy} onClick={() => loadRun(item)}>
                        <span className={`recent-dot tone-${statusTone(item.status)}`} />
                        <span className="recent-info">
                          <strong>
                            {(item.repoUrl || '').replace(/^https?:\/\//, '').replace(/\.git$/, '')
                              || item.runId.slice(0, 10)}
                          </strong>
                          <small>
                            {statusLabel(item.status)}
                            {item.at ? ` · ${formatRelative(item.at)}` : ''}
                          </small>
                        </span>
                        <Icon name="arrow" size={14} />
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="recent-empty">Your runs will show up here for quick access.</p>
              )}
            </div>
          </aside>
        </div>

        {running && (
          <div className="progress-card" role="status">
            <div className="progress-top">
              <span className="progress-pulse"><Icon name="loader" size={18} /></span>
              <div>
                <strong>{PIPELINE_STEPS[activePhase].label}</strong>
                <p>Working through the graph — this page updates automatically when the run completes.</p>
              </div>
              <span className="progress-count">{activePhase + 1} / {PIPELINE_STEPS.length}</span>
            </div>
            <div className="progress-track">
              <div style={{ width: `${((activePhase + 1) / PIPELINE_STEPS.length) * 100}%` }} />
            </div>
          </div>
        )}

        {result && (
          <ResultsPanel
            result={result}
            tab={tab}
            onTab={setTab}
            onDecision={handleDecision}
            decisionBusy={decisionBusy}
            decisionNote={decisionNote}
            onCopy={copyJson}
            onDownload={downloadJson}
            onReset={reset}
          />
        )}
      </main>

      <footer className="footer">
        <span>CodeOps — backend-driven AI engineering workflow</span>
        <span>React + FastAPI</span>
      </footer>
      {toast && <div className="toast"><Icon name="check" size={16} /> {toast}</div>}
    </div>
  )
}

export default App
