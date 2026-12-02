import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

// The left column must not change between workspaces and Settings: the main
// sidebar (navigation, library, status) is rendered on every route, so
// opening Settings never swaps it for a different panel.

const route = vi.hoisted(() => ({ pathname: '/clone' }));
vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: any) => select({ location: route }),
  Outlet: () => <div data-testid="outlet" />,
}));
vi.mock('./workspace-sidebar', () => ({
  WorkspaceSidebar: () => <aside data-testid="main-sidebar" />,
}));
vi.mock('./repair-agent-dock', () => ({ RepairAgentDock: () => null }));
vi.mock('./app-titlebar', () => ({
  AppTitlebar: () => <header data-testid="window-titlebar" />,
  TitlebarSlotProvider: ({ children }: any) => <>{children}</>,
}));
vi.mock('./system-notifications', () => ({ SystemNotifications: () => null }));
vi.mock('@/components/command-palette', () => ({ CommandPalette: () => null }));
// The real gate covers its container with `absolute inset-0`, like this one.
vi.mock('../backend-gate', () => ({
  BackendGate: ({ children }: any) => (
    <>
      <div data-testid="gate-overlay" className="absolute inset-0" />
      {children}
    </>
  ),
}));
vi.mock('../bridge', () => ({ isMac: () => false }));
vi.mock('@/hooks/use-backend-status', () => ({ useBackendStatus: () => ({ stage: 'ready' }) }));
import { AppShell } from './app-shell';

it('keeps the main sidebar on Settings routes', () => {
  route.pathname = '/settings/models/tts';
  render(<AppShell />);
  expect(screen.getByTestId('main-sidebar')).toBeInTheDocument();
  expect(screen.getByTestId('outlet')).toBeInTheDocument();
});

it('renders the main sidebar on workspace routes as before', () => {
  route.pathname = '/clone';
  render(<AppShell />);
  expect(screen.getByTestId('main-sidebar')).toBeInTheDocument();
});

// An absolute overlay fills its nearest positioned ancestor. If that ancestor
// holds the title bar, the gate's brand lands under the macOS traffic lights.
it('opens the startup gate below the window title bar', () => {
  route.pathname = '/clone';
  render(<AppShell />);
  let anchor = screen.getByTestId('gate-overlay').parentElement;
  while (anchor && !/(^|\s)(relative|absolute|fixed|sticky)(\s|$)/.test(anchor.className)) {
    anchor = anchor.parentElement;
  }
  expect(anchor).not.toBeNull();
  expect(anchor).not.toContainElement(screen.getByTestId('window-titlebar'));
});
