import { ApiError } from "@/lib/api";

// Types mirroring /api/v1/storage responses.

export type StorageKind = "video" | "audio" | "visual" | "script" | "dossier" | "production";

export interface StorageItem {
  kind: StorageKind;
  id: string;
  label: string;
  title: string;
  status: string;
  bytes: number;
  busy: boolean;
  scheduled: boolean;
  note: string;
  updated_at: string | null;
}

export interface StorageProduction {
  id: string;
  title: string;
  updated_at: string | null;
  bytes: number;
  items: StorageItem[];
}

export interface DiskUsage {
  total_bytes: number;
  used_bytes: number;
  free_bytes: number;
}

export interface StorageOverview {
  disk: DiskUsage;
  productions: StorageProduction[];
  productions_bytes: number;
  leftover_bytes: number;
}

export interface StorageFreed extends DiskUsage {
  freed_bytes: number;
}

const BASE = "/api/backend/api/v1/storage";

function makeKey(): string {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

async function call<T>(path: string, method = "GET"): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      method,
      cache: "no-store",
      headers: method === "GET" ? {} : { "Idempotency-Key": makeKey() },
    });
  } catch {
    throw new ApiError("The dashboard could not reach the storage API.", 0, {});
  }
  const payload = (await response.json().catch(() => ({}))) as {
    detail?: string | { message?: string };
    error?: { message?: string };
  };
  if (!response.ok) {
    const detail = typeof payload.detail === "string" ? payload.detail : payload.detail?.message;
    throw new ApiError(
      payload.error?.message ?? detail ?? "The storage request could not be completed.",
      response.status,
      {},
    );
  }
  return payload as T;
}

export const getStorage = () => call<StorageOverview>("");
export const cleanStorage = () => call<StorageFreed>("/cleanup", "POST");
export const deleteStorageItem = (kind: StorageKind, id: string) =>
  call<StorageFreed>(`/${kind}/${id}`, "DELETE");

export function formatBytes(bytes: number): string {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(bytes >= 1e10 ? 0 : 1)} GB`;
  if (bytes >= 1e6) return `${Math.round(bytes / 1e6)} MB`;
  if (bytes >= 1e3) return `${Math.round(bytes / 1e3)} KB`;
  return bytes > 0 ? `${bytes} B` : "0 MB";
}
