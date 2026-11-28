import { BrowserRouter, NavLink, Route, Routes } from 'react-router'

import { JobsProvider } from '@/components/JobsProvider'
import { Toaster } from '@/components/ui/sonner'
import { cn } from '@/lib/utils'
import { CollectionPage } from '@/pages/CollectionPage'
import { LibraryPage } from '@/pages/LibraryPage'
import { SettingsPage } from '@/pages/SettingsPage'

const NAV = [
  { to: '/', label: 'Library' },
  { to: '/settings', label: 'Settings' },
]

export default function App() {
  return (
    <BrowserRouter>
      <JobsProvider>
        <div className="min-h-svh bg-muted/40">
          <header className="border-b bg-background">
            <div className="mx-auto flex h-14 max-w-3xl items-center gap-6 px-6">
              <span className="font-heading font-semibold">YouTube Transcript Manager</span>
              <nav className="flex gap-1">
                {NAV.map(({ to, label }) => (
                  <NavLink
                    key={to}
                    to={to}
                    end
                    className={({ isActive }) =>
                      cn(
                        'rounded-md px-3 py-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground',
                        isActive && 'bg-muted font-medium text-foreground',
                      )
                    }
                  >
                    {label}
                  </NavLink>
                ))}
              </nav>
            </div>
          </header>
          <main className="mx-auto max-w-3xl px-6 py-8">
            <Routes>
              <Route path="/" element={<LibraryPage />} />
              <Route path="/collections/:name" element={<CollectionPage />} />
              <Route path="/settings" element={<SettingsPage />} />
            </Routes>
          </main>
        </div>
        <Toaster position="bottom-right" />
      </JobsProvider>
    </BrowserRouter>
  )
}
