"use client";

import { Menu, PanelLeftClose } from "lucide-react";
import { useCallback, useSyncExternalStore } from "react";

const KEY = "neuro.sidebar.pinned";

/**
 * The side menu is hidden by default to give the work area the full width. It slides
 * in while the pointer rests on the left edge (or on the menu itself), and the menu
 * button pins it open; the choice is remembered per browser.
 */
const listeners = new Set<() => void>();

function read(): boolean {
  try {
    return window.localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useSidebarPinned(): [boolean, () => void] {
  // Server render and first paint: hidden; then the browser's remembered choice.
  const pinned = useSyncExternalStore(subscribe, read, () => false);
  const toggle = useCallback(() => {
    try {
      window.localStorage.setItem(KEY, read() ? "0" : "1");
    } catch {
      /* not remembered */
    }
    listeners.forEach((listener) => listener());
  }, []);
  return [pinned, toggle];
}

export function SidebarHotzone() {
  return <div aria-hidden="true" className="sidebar-hotzone" />;
}

export function SidebarToggle({ pinned, onToggle }: { pinned: boolean; onToggle: () => void }) {
  return (
    <button
      aria-expanded={pinned}
      aria-label={pinned ? "Hide menu" : "Show menu"}
      className="sidebar-toggle"
      onClick={onToggle}
      title={pinned ? "Hide menu" : "Keep menu open"}
      type="button"
    >
      {pinned ? <PanelLeftClose size={17} /> : <Menu size={17} />}
    </button>
  );
}
