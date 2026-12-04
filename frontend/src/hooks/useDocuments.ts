import { useCallback, useEffect, useRef, useState } from 'react'
import { api, toApiError } from '../api/client'
import type { JobInfo, SummaryMode } from '../api/types'
import { listRowKey, type ListRow } from '../lib/list'
import type { SearchMode } from '../lib/seg'
import { jobsSnapshotDiff } from '../lib/jobs'
import { shortTime } from '../lib/format'
import { MODE_LABEL, deleteConfirm, similarCoverageNote } from '../messages'

export function useDocuments({ active, liveJobs, onDeleted }: { active: boolean; liveJobs: JobInfo[]; onDeleted: (id: number, mode: SummaryMode | null, deleted: boolean) => void }) {
  const tab = active ? 'list' : 'upload'
  // SCR-05 문서 목록 검색 상태: 검색 아일랜드(헤더)와 목록 표가 공유
  const [listQ, setListQ] = useState('')
  const [listMode, setListMode] = useState<SearchMode>('keyword')
  const [listRows, setListRows] = useState<ListRow[] | null>(null)
  const [listPage, setListPage] = useState(1)
  const [listTotal, setListTotal] = useState(0)
  const [listSize, setListSize] = useState(10)
  const [listLoading, setListLoading] = useState(false)
  const [listError, setListError] = useState<string | null>(null)
  const [listNote, setListNote] = useState<string | null>(null)
  const [deletingKey, setDeletingKey] = useState<string | null>(null)       // 목록에서 삭제 중인 행 key

  const [reindexingId, setReindexingId] = useState<number | null>(null)     // 목록에서 다시 색인 중인 문서 (v0.26)

  // SCR-05 문서 목록 검색: 목록 탭에 처음 들어가면 최신순 10건
  const requestId = useRef(0)
  useEffect(() => () => { requestId.current += 1 }, [])
  const searchList = useCallback(async (m: SearchMode, query: string, p: number) => {
    const request = ++requestId.current
    setListLoading(true); setListError(null); setListNote(null)
    try {
      if (m === 'keyword') {
        const r = await api.list(query.trim(), p)
        if (request !== requestId.current) return
        setListRows(r.items); setListTotal(r.total); setListSize(r.page_size); setListPage(r.page)
      } else {
        const r = await api.similar(query.trim())
        if (request !== requestId.current) return
        setListRows(r.items); setListTotal(r.items.length); setListPage(1)
        // 요약된 문서 중 색인에서 빠진 게 있으면 알린다 (v0.26 — 예전엔 0건일 때만 안내해 일부 누락을 알 수 없었음)
        const coverage = similarCoverageNote(r.summarized_documents ?? 0, r.indexed_documents, r.failed_documents ?? 0)
        if (coverage) setListNote(coverage)
        else if (!r.indexed_documents) setListNote('아직 유사 검색용 색인이 만들어진 문서가 없습니다. (요약을 마친 문서가 색인됩니다)')
      }
    } catch (e) {
      if (request !== requestId.current) return
      setListError(toApiError(e).message); setListRows([])
    } finally {
      if (request === requestId.current) setListLoading(false)
    }
  }, [])
  useEffect(() => {
    if (tab === 'list' && listRows === null && !listLoading) void searchList('keyword', '', 1)
  }, [tab, listRows, listLoading, searchList])
  const listPages = Math.max(1, Math.ceil(listTotal / listSize))


  /** 목록에서 결과 삭제 (v0.22): 마지막 결과면 업로드 파일까지 */
  const removeListRow = async (r: ListRow) => {
    const mode = r.mode ?? null
    if (!window.confirm(deleteConfirm(r.file_name, mode, shortTime(r.created_at), r.doc_modes ?? []))) return
    const key = listRowKey(r)
    setDeletingKey(key); setListError(null)
    try {
      const res = await api.remove(r.document_id, mode)
      onDeleted(r.document_id, mode, res.document_deleted)
      // 지금 쪽이 비면 앞 쪽으로 (행 1개 남은 상태에서 지운 경우)
      const lastOnPage = (listRows?.length ?? 0) <= 1 && listPage > 1
      await searchList('keyword', listQ, lastOnPage ? listPage - 1 : listPage)
      setListNote(res.document_deleted ? `'${r.file_name}' 을(를) 삭제했습니다 (업로드 파일 포함).`
        : `'${r.file_name}' 의 ${MODE_LABEL[mode!]} 요약 결과를 삭제했습니다.`)
    } catch (e) {
      setListError(toApiError(e).message)
    } finally {
      setDeletingKey(null)
    }
  }

  /** 목록에서 다시 색인 (v0.26): 실패하면 이유를 안내 */
  const reindexListRow = async (r: ListRow) => {
    setReindexingId(r.document_id); setListError(null)
    try {
      const res = await api.reindex(r.document_id)
      await searchList('keyword', listQ, listPage)
      setListNote(res.failed.length ? `'${r.file_name}' 다시 색인 실패: ${res.failed[0].error}`
        : `'${r.file_name}' 을(를) 다시 색인했습니다. 이제 유사 문서 검색에 나옵니다.`)
    } catch (e) {
      setListError(toApiError(e).message)
    } finally {
      setReindexingId(null)
    }
  }


  const jobsSig = useRef(new Map<string, string>())
  const snapInit = useRef(false)
  const listStale = useRef(false)
  const lastListRefresh = useRef(0)
  const prevTab = useRef(tab)
  useEffect(() => {
    const changed = jobsSnapshotDiff(jobsSig.current, liveJobs)
    if (!snapInit.current) {   // 첫 스냅샷은 기록만 (목록 탭 자체 로딩과 중복 호출 방지)
      snapInit.current = true
      if (changed && tab !== 'list') listStale.current = true
      return
    }
    if (changed && tab !== 'list') listStale.current = true
    if (tab !== 'list' || listLoading) return
    const due = changed || listStale.current
    if (!due || Date.now() - lastListRefresh.current < 5000) return
    listStale.current = false
    lastListRefresh.current = Date.now()
    void searchList(listMode, listQ, listPage)
  }, [liveJobs, tab, listLoading, listMode, listQ, listPage, searchList])
  // 목록 탭으로 들어오면 쌓인 변경을 쿨다운 없이 1회 즉시 반영
  useEffect(() => {
    const entered = prevTab.current !== 'list' && tab === 'list'
    prevTab.current = tab
    if (!entered || listStale.current === false || listLoading) return
    listStale.current = false
    lastListRefresh.current = Date.now()
    void searchList(listMode, listQ, listPage)
  }, [tab, listLoading, listMode, listQ, listPage, searchList])

  return { listQ, setListQ, listMode, setListMode, listRows, listPage, listTotal, listLoading, listError, listNote, deletingKey, reindexingId, listPages, searchList, removeListRow, reindexListRow }
}
