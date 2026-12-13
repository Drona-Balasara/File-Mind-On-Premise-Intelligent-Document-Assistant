// The toolbar's tools: one set for employees, one for admins.
export type Tool = { to: string; label: string; key: string; icon: string }

export const APP_TOOLS: Tool[] = [
  { to: '/app/documents', label: 'Documents', key: '1', icon: 'M5 3h10l4 4v14H5z M15 3v4h4 M8 12h8 M8 16h8' },
  { to: '/app/ask', label: 'Ask', key: '2', icon: 'M4 5h16v11H9l-4 4v-4H4z M9 9.5h6 M9 12.5h4' },
  { to: '/app/history', label: 'History', key: '3', icon: 'M12 4a8 8 0 1 1-8 8 M12 8v4l3 2 M4 6v4h4' },
]

// Seven tools, numbered like Excalidraw's own toolbar.
export const ADMIN_TOOLS: Tool[] = [
  { to: '/admin/dashboard', label: 'Dashboard', key: '1', icon: 'M4 20h16 M7 20v-6 M12 20V8 M17 20v-10' },
  { to: '/admin/cluster', label: 'Cluster', key: '2', icon: 'M10 3h4v4h-4z M3 17h4v4H3z M17 17h4v4h-4z M12 7v5 M5 17v-5h14v5' },
  { to: '/admin/workers', label: 'Workers', key: '3', icon: 'M4 5h16v10H4z M9 19h6 M12 15v4' },
  { to: '/admin/tasks', label: 'Tasks', key: '4', icon: 'M10 6h10 M10 12h10 M10 18h10 M4 6l1.5 1.5L8 5 M4 12l1.5 1.5L8 11 M4 18h3' },
  { to: '/admin/users', label: 'Users', key: '5', icon: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M4 21c0-4 4-6 8-6s8 2 8 6' },
  { to: '/admin/models', label: 'Models', key: '6', icon: 'M7 7h10v10H7z M10 3v4 M14 3v4 M10 17v4 M14 17v4 M3 10h4 M3 14h4 M17 10h4 M17 14h4' },
  { to: '/admin/audit', label: 'Audit', key: '7', icon: 'M5 3h10l4 4v14H5z M8 9h7 M8 13h4 M13 17l2.5 2.5 M13.5 15a2 2 0 1 0-.01 0' },
]
