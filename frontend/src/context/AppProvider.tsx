import type { ReactNode } from 'react'
import { useAppController } from '../hooks/useAppController'
import { AppContext } from './AppContext'

/** 공통 레이아웃이 유지되는 동안 작업 구독·검색·선택 문서를 보존한다. */
export function AppProvider({ children }: { children: ReactNode }) {
  const app = useAppController()
  return <AppContext.Provider value={app}>{children}</AppContext.Provider>
}
