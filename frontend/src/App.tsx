import { Routes, Route, Navigate } from 'react-router-dom'
import { Layout } from '@/components/Layout'
import { Login } from '@/pages/Login'
import { Dashboard } from '@/pages/Dashboard'
import { NetworkSetup, SetupEntry } from '@/pages/NetworkSetup'
import { Nodes } from '@/pages/Nodes'
import { Routing } from '@/pages/Routing'
import { Subscriptions } from '@/pages/Subscriptions'
import { GeoData } from '@/pages/GeoData'
import { DNS } from '@/pages/DNS'
import { DomainStats } from '@/pages/DomainStats'
import { Logs } from '@/pages/Logs'
import { KnowledgeBase } from '@/pages/KnowledgeBase'
import { Balancers } from '@/pages/Balancers'
import { NodeCircles } from '@/pages/NodeCircles'
import { Devices } from '@/pages/Devices'
import { Group } from '@/pages/Group'
import { Diagnostics } from '@/pages/Diagnostics'
import RouterPage from '@/pages/Router'
import { Settings } from '@/pages/Settings'
import { AssistantSection } from '@/components/AssistantSection'
import { Servers } from '@/pages/Servers'
import { ServerTasks } from '@/pages/ServerTasks'
import XuiPage from '@/pages/Xui'
import ChainsPage from '@/pages/Chains'

function isTokenValid(token: string): boolean {
  try {
    const payload = JSON.parse(atob(token.split('.')[1]))
    return payload.exp * 1000 > Date.now()
  } catch {
    return false
  }
}

function AuthGuard({ children }: { children: React.ReactNode }) {
  const token = localStorage.getItem('pitun_token')
  if (!token || !isTokenValid(token)) {
    localStorage.removeItem('pitun_token')
    return <Login />
  }
  return <>{children}</>
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <AuthGuard>
            <Layout />
          </AuthGuard>
        }
      >
        <Route path="/"              element={<SetupEntry><Dashboard /></SetupEntry>} />
        <Route path="/setup/network" element={<NetworkSetup />} />
        <Route path="/nodes"         element={<Nodes />} />
        <Route path="/servers"       element={<Servers />} />
        <Route path="/xui"           element={<XuiPage />} />
        <Route path="/chains"        element={<ChainsPage />} />
        {/* Server-tasks (async deploy jobs) — accessible only via the
            "Tasks" link on the Servers page header, not in the main
            sidebar (per the v1.3.0 design). */}
        <Route path="/server-tasks"  element={<ServerTasks />} />
        <Route path="/routing"       element={<Routing />} />
        <Route path="/balancers"     element={<Balancers />} />
        <Route path="/circles"       element={<NodeCircles />} />
        <Route path="/subscriptions" element={<Subscriptions />} />
        <Route path="/devices"       element={<Devices />} />
        <Route path="/group"         element={<Group />} />
        <Route path="/dns"           element={<DNS />} />
        <Route path="/statistics"    element={<DomainStats />} />
        <Route path="/domains"       element={<Navigate to="/statistics" replace />} />
        <Route path="/geodata"       element={<GeoData />} />
        <Route path="/logs"          element={<Logs />} />
        <Route path="/diagnostics"   element={<Diagnostics />} />
        <Route path="/router"        element={<RouterPage />} />
        <Route path="/settings"      element={<Settings />}>
          <Route path="assistant" element={<AssistantSection />} />
        </Route>
        <Route path="/kb"            element={<KnowledgeBase />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
