'use client';

import * as React from 'react';

const SIDEBAR_COOKIE_NAME = 'syd_admin_sidebar';
const SIDEBAR_COOKIE_MAX_AGE = 60 * 60 * 24 * 365;

export interface AdminShellContextValue {
  collapsed: boolean;
  toggleCollapsed: () => void;
  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;
  quickPeekProjectId: string | null;
  openQuickPeek: (projectId: string) => void;
  closeQuickPeek: () => void;
  breadcrumbLabel: string | null;
  setBreadcrumbLabel: (label: string | null) => void;
}

const AdminShellContext = React.createContext<AdminShellContextValue | null>(null);

function readSidebarCookie(): boolean {
  if (typeof document === 'undefined') return false;
  const match = document.cookie
    .split(';')
    .map((part) => part.trim())
    .find((part) => part.startsWith(`${SIDEBAR_COOKIE_NAME}=`));
  return match?.split('=')[1] === '1';
}

function writeSidebarCookie(collapsed: boolean): void {
  if (typeof document === 'undefined') return;
  document.cookie = `${SIDEBAR_COOKIE_NAME}=${collapsed ? '1' : '0'}; path=/; max-age=${SIDEBAR_COOKIE_MAX_AGE}; SameSite=Lax`;
}

export function AdminShellProvider({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = React.useState(false);
  const [hydrated, setHydrated] = React.useState(false);
  const [commandOpen, setCommandOpen] = React.useState(false);
  const [quickPeekProjectId, setQuickPeekProjectId] = React.useState<string | null>(null);
  const [breadcrumbLabel, setBreadcrumbLabel] = React.useState<string | null>(null);

  React.useEffect(() => {
    setCollapsed(readSidebarCookie());
    setHydrated(true);
  }, []);

  React.useEffect(() => {
    if (!hydrated) return;
    writeSidebarCookie(collapsed);
  }, [collapsed, hydrated]);

  const toggleCollapsed = React.useCallback(() => {
    setCollapsed((prev) => !prev);
  }, []);

  const openQuickPeek = React.useCallback((projectId: string) => {
    setQuickPeekProjectId(projectId);
  }, []);

  const closeQuickPeek = React.useCallback(() => {
    setQuickPeekProjectId(null);
  }, []);

  // Global keyboard shortcuts: Cmd/Ctrl+B (toggle sidebar) and Cmd/Ctrl+K (command palette).
  React.useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === 'b') {
        event.preventDefault();
        toggleCollapsed();
      } else if (key === 'k') {
        event.preventDefault();
        setCommandOpen((open) => !open);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [toggleCollapsed]);

  const value = React.useMemo<AdminShellContextValue>(
    () => ({
      collapsed,
      toggleCollapsed,
      commandOpen,
      setCommandOpen,
      quickPeekProjectId,
      openQuickPeek,
      closeQuickPeek,
      breadcrumbLabel,
      setBreadcrumbLabel,
    }),
    [collapsed, toggleCollapsed, commandOpen, quickPeekProjectId, openQuickPeek, closeQuickPeek, breadcrumbLabel],
  );

  return <AdminShellContext.Provider value={value}>{children}</AdminShellContext.Provider>;
}

const FALLBACK_SHELL: AdminShellContextValue = {
  collapsed: false,
  toggleCollapsed: () => {},
  commandOpen: false,
  setCommandOpen: () => {},
  quickPeekProjectId: null,
  openQuickPeek: () => {},
  closeQuickPeek: () => {},
  breadcrumbLabel: null,
  setBreadcrumbLabel: () => {},
};

/** Returns shell state when inside `AdminShellProvider` (safe fallback for isolated unit tests). */
export function useAdminShell(): AdminShellContextValue {
  return React.useContext(AdminShellContext) ?? FALLBACK_SHELL;
}
