import { SearchIsland } from './SearchIsland'
import { useDocumentsContext } from '../context/DocumentsContext'
export function DocumentSearch() {
  const { listQ, listMode, listLoading, setListQ, setListMode, searchList } = useDocumentsContext()
  return <SearchIsland q={listQ} mode={listMode} loading={listLoading} onQ={setListQ} onMode={setListMode} onSubmit={() => searchList(listMode, listQ, 1)} />
}
