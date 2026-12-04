import { JobPill } from '../components/JobPill'
import { CompactBar } from '../components/CompactBar'
import { DocumentSearch } from '../components/DocumentSearch'
import { DocumentsProvider } from '../context/DocumentsProvider'
import { Header } from '../components/Header'
import { Footer } from '../components/Footer'
import { ModelPanel } from '../components/ModelPanel'
import { Outlet } from 'react-router-dom'
import { useAppContext } from '../context/AppContext'
import { AppProvider } from '../context/AppProvider'

export function AppLayout() {
  return <AppProvider><DocumentsProvider><LayoutContent /></DocumentsProvider></AppProvider>
}

function LayoutContent() {
  const {
    allowed, blockedReason, busy, canSubmit, cfg, cfgError,
    chooseFile, chooseSummaryMode, docId, file, goHome, job,
    jobsConnected, loadConfig, openJob,
    pillJobs, run, savedLoading, showWorkspace, shownTotal, summaryMode, tab, toast,
  } = useAppContext()
  return (
    <div className="app">
      <Header tab={tab} onHome={goHome} fakeMode={cfg?.ai.mode === 'fake'}
        jobPill={pillJobs.length > 0
          ? <JobPill jobs={pillJobs} totalActive={Math.max(shownTotal, pillJobs.length)} connected={jobsConnected} onOpen={openJob} />
          : undefined}
        homeTitle={busy ? '처음 화면으로 (진행 중인 작업은 계속됩니다)' : '처음 화면으로'}
        center={tab === 'upload' && showWorkspace ? (
          <CompactBar
            file={file} accept={allowed.join(',')}
            busy={busy} canSubmit={canSubmit} submitBlockedReason={blockedReason}
            onFile={chooseFile} loading={savedLoading}
            summaryMode={summaryMode} onSummaryMode={chooseSummaryMode}
            onSubmit={() => run(docId !== undefined && (job.stage === 'idle' || job.stage === 'error' || job.stage === 'done'))}
          />
        ) : tab === 'list' ? (
          <DocumentSearch />
        ) : undefined} />
      {cfgError && (
        <div className="banner err">{cfgError} <button className="btn sm" onClick={loadConfig}>다시 연결</button></div>
      )}
      {toast && <div className="toast">{toast}</div>}
      <ModelPanel cfg={cfg} onRefresh={loadConfig} />

      <main className="app-main"><Outlet /></main>
      <Footer />
    </div>
  )
}
