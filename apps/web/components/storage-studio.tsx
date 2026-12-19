"use client";

import { RefreshCw, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  cleanStorage,
  deleteStorageItem,
  formatBytes,
  getStorage,
  type StorageItem,
  type StorageOverview,
  type StorageProduction,
} from "@/lib/storage-api";

const WHAT_GOES: Record<StorageItem["kind"], string> = {
  video: "the final video, its downloads and its shorts",
  audio: "the voiceover, music, effects and final mix",
  visual: "every scene picture and clip",
  script: "the script and everything made from it: films, visuals, audio, final videos and shorts",
  dossier: "the research dossier, every script written from it, and everything those scripts made",
  production: "the Production Studio film: its sections, narration, renders and final cut",
};

function deleteLabel(item: StorageItem): string {
  if (item.kind === "video") return "Delete final video";
  if (item.kind === "audio") return "Delete audio";
  if (item.kind === "visual") return "Delete visuals";
  if (item.kind === "script") return "Delete script";
  if (item.kind === "production") return "Delete film";
  return "Delete dossier";
}

export function StorageStudio() {
  const [data, setData] = useState<StorageOverview | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState("");
  const [confirming, setConfirming] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await getStorage());
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Storage could not be loaded.");
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  async function remove(production: StorageProduction, item: StorageItem) {
    const key = `${item.kind}:${item.id}`;
    setBusy(key);
    setNotice("");
    setError("");
    try {
      const result = await deleteStorageItem(item.kind, item.id);
      setNotice(
        `Deleted ${item.label.toLowerCase()} of “${production.title}”. Freed ${formatBytes(result.freed_bytes)}; ${formatBytes(result.free_bytes)} is free now.`,
      );
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "That could not be deleted.");
    } finally {
      setBusy("");
      setConfirming("");
    }
  }

  async function clean() {
    setBusy("cleanup");
    setNotice("");
    setError("");
    try {
      const result = await cleanStorage();
      setNotice(`Cleared leftover files. Freed ${formatBytes(result.freed_bytes)}; ${formatBytes(result.free_bytes)} is free now.`);
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Leftover files could not be cleared.");
    } finally {
      setBusy("");
    }
  }

  if (!data) {
    return <section className="storage">{error ? <p className="storage-error">{error}</p> : <p className="storage-muted">Measuring storage…</p>}</section>;
  }

  const { disk } = data;
  const usedShare = disk.total_bytes ? Math.min(100, (disk.used_bytes / disk.total_bytes) * 100) : 0;
  const tight = disk.free_bytes < 1.2e9;

  return (
    <section className="storage">
      <header className="storage-head">
        <div>
          <span className="flow-eyebrow">STORAGE</span>
          <h2>
            {formatBytes(disk.free_bytes)} free of {formatBytes(disk.total_bytes)}
          </h2>
          <p className="storage-muted">
            A new 14-minute video needs about 1 GB for its audio mix alone. Delete productions you no longer need to make room.
          </p>
        </div>
        <button className="flow-secondary" disabled={busy !== ""} onClick={() => void load()} type="button">
          <RefreshCw size={13} /> Refresh
        </button>
      </header>
      <div aria-label={`${Math.round(usedShare)}% of storage used`} className={`storage-bar${tight ? " storage-bar-tight" : ""}`} role="img">
        <span style={{ width: `${usedShare}%` }} />
      </div>
      <p className="storage-legend">
        <span>{formatBytes(disk.used_bytes)} used</span>
        <span>{formatBytes(data.productions_bytes)} in the productions below</span>
        {data.leftover_bytes > 0 ? (
          <span>
            {formatBytes(data.leftover_bytes)} in leftover files{" "}
            <button className="storage-link" disabled={busy !== ""} onClick={() => void clean()} type="button">
              {busy === "cleanup" ? "Clearing…" : "Clear them"}
            </button>
          </span>
        ) : null}
      </p>
      {notice ? <p className="storage-notice" role="status">{notice}</p> : null}
      {error ? <p className="storage-error" role="alert">{error}</p> : null}

      {data.productions.length === 0 ? <p className="storage-muted">Nothing is stored yet.</p> : null}
      <ul className="storage-list">
        {data.productions.map((production) => (
          <li className="storage-card" key={production.id}>
            <div className="storage-card-head">
              <h3>{production.title}</h3>
              <strong>{formatBytes(production.bytes)}</strong>
            </div>
            <ul className="storage-items">
              {production.items.map((item) => {
                const key = `${item.kind}:${item.id}`;
                const blocked = item.busy || item.scheduled;
                const files = item.kind === "video" || item.kind === "audio" || item.kind === "visual" || item.kind === "production";
                return (
                  <li className="storage-item" key={key}>
                    <div className="storage-item-main">
                      <span className="storage-item-label">{item.label}</span>
                      <span className="storage-item-meta">
                        {files ? formatBytes(item.bytes) : "No files of its own"} · {item.status.replaceAll("_", " ")}
                        {item.updated_at ? ` · ${new Date(item.updated_at).toLocaleDateString()}` : ""}
                      </span>
                      {item.busy ? <span className="storage-item-warn">Still being produced; it can be deleted when it finishes.</span> : null}
                      {item.scheduled ? <span className="storage-item-warn">Scheduled to publish; remove it from the publishing plan first.</span> : null}
                      {!blocked && item.note ? <span className="storage-item-note">{item.note}</span> : null}
                    </div>
                    {confirming === key ? (
                      <div className="storage-confirm">
                        <span>This permanently deletes {WHAT_GOES[item.kind]}. It cannot be undone.</span>
                        <button className="storage-danger" disabled={busy !== ""} onClick={() => void remove(production, item)} type="button">
                          {busy === key ? "Deleting…" : "Yes, delete"}
                        </button>
                        <button className="flow-secondary" disabled={busy !== ""} onClick={() => setConfirming("")} type="button">
                          Keep
                        </button>
                      </div>
                    ) : (
                      <button className="storage-delete" disabled={blocked || busy !== ""} onClick={() => setConfirming(key)} type="button">
                        <Trash2 size={13} /> {deleteLabel(item)}
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}
