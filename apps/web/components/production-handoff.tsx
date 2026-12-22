"use client";

import { ArrowRight, Check, LoaderCircle, RefreshCw, Trash2, Upload } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  sectionFileUrl,
  sectionsApi,
  type Material,
  type Production,
  type SectionDetail,
} from "@/lib/sections-api";

function message(reason: unknown): string {
  return reason instanceof Error ? reason.message : "The request could not be completed.";
}

/**
 * What the compiled film is offered with: thumbnails, titles, a description and caption
 * files, and where the film goes next (Short-Form Studio, Publishing Studio).
 */
export function UploadPackage({ production, onChange }: { production: Production; onChange: () => Promise<void> | void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ownTitle, setOwnTitle] = useState("");
  const pack = production.package ?? {};
  const chosen = pack.chosen ?? {};
  const titles = pack.captions?.long?.titles ?? [];
  const long = (pack.thumbnails ?? []).filter((item) => item.format === "long");
  const short = (pack.thumbnails ?? []).filter((item) => item.format === "short");
  const stamp = pack.created_at ? `?v=${encodeURIComponent(pack.created_at)}` : "";

  useEffect(() => {
    if (!pack.rebuilding) return;
    const tick = window.setInterval(() => void onChange(), 2500);
    return () => window.clearInterval(tick);
  }, [pack.rebuilding, onChange]);

  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await work();
      await onChange();
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  const pick = (choice: Parameters<typeof sectionsApi.choosePackage>[1]) =>
    void run(() => sectionsApi.choosePackage(production.id, choice));

  if (!pack.thumbnails?.length) {
    return (
      <div className="prod-pack">
        <h4>Thumbnails, titles and captions</h4>
        {pack.rebuilding ? (
          <p role="status">
            <LoaderCircle className="spin" size={14} /> Making the thumbnails, titles and caption files.
          </p>
        ) : (
          <>
            <p className={pack.error ? "ref-bad" : "audio-muted"}>
              {pack.error ?? "This film was compiled before thumbnails, titles and captions were made here."}
            </p>
            <button className="audio-secondary-button" disabled={busy} onClick={() => void run(() => sectionsApi.rebuildPackage(production.id))} type="button">
              <RefreshCw size={12} /> Make them now
            </button>
          </>
        )}
        {error ? <p className="ref-bad">{error}</p> : null}
      </div>
    );
  }

  return (
    <div className="prod-pack">
      <h4>Thumbnails, titles and captions</h4>
      <p className="audio-muted">
        {pack.basis} Pick the ones to use; your picks go with the film to the Publishing Studio.
      </p>
      {error ? <p className="ref-bad" role="alert">{error}</p> : null}

      <h5>Title</h5>
      <div className="prod-titles">
        {[...titles, ...(chosen.title && !titles.includes(chosen.title) ? [chosen.title] : [])].map((option) => (
          <button
            aria-pressed={chosen.title === option}
            className={`prod-title${chosen.title === option ? " is-picked" : ""}`}
            disabled={busy}
            key={option}
            onClick={() => pick({ title: option })}
            type="button"
          >
            {chosen.title === option ? <Check size={12} /> : null} {option}
            <span className="audio-muted"> · {option.length} characters</span>
          </button>
        ))}
        <form
          className="prod-own-title"
          onSubmit={(event) => {
            event.preventDefault();
            if (ownTitle.trim()) pick({ title: ownTitle.trim() });
            setOwnTitle("");
          }}
        >
          <input aria-label="Your own title" maxLength={100} onChange={(event) => setOwnTitle(event.target.value)} placeholder="Or write your own title" value={ownTitle} />
          <button className="audio-secondary-button" disabled={busy || !ownTitle.trim()} type="submit">
            Use
          </button>
        </form>
      </div>

      <h5>Thumbnail for the full film (1280 × 720)</h5>
      <div className="prod-thumbs">
        {long.map((item) => (
          <button
            aria-label={`Use thumbnail ${item.name}`}
            aria-pressed={chosen.thumbnail_long === item.name}
            className={`prod-thumb${chosen.thumbnail_long === item.name ? " is-picked" : ""}`}
            disabled={busy}
            key={item.name}
            onClick={() => pick({ thumbnail_long: item.name })}
            type="button"
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img alt={`Thumbnail reading “${item.text}”`} src={`${sectionFileUrl(item.key)}${stamp}`} />
            <span>{chosen.thumbnail_long === item.name ? "Chosen" : "Use this"}</span>
          </button>
        ))}
      </div>

      <h5>Cover for vertical shorts (1080 × 1920)</h5>
      <div className="prod-thumbs prod-thumbs-tall">
        {short.map((item) => (
          <button
            aria-label={`Use cover ${item.name}`}
            aria-pressed={chosen.thumbnail_short === item.name}
            className={`prod-thumb${chosen.thumbnail_short === item.name ? " is-picked" : ""}`}
            disabled={busy}
            key={item.name}
            onClick={() => pick({ thumbnail_short: item.name })}
            type="button"
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img alt={`Cover reading “${item.text}”`} src={`${sectionFileUrl(item.key)}${stamp}`} />
            <span>{chosen.thumbnail_short === item.name ? "Chosen" : "Use this"}</span>
          </button>
        ))}
      </div>

      <h5>Captions</h5>
      {pack.caption_files ? (
        <p>
          {pack.caption_files.cues} caption lines, timed to the{" "}
          {pack.caption_files.timing === "word" ? "spoken words" : "spoken sentences"}:{" "}
          <a download href={sectionFileUrl(pack.caption_files.srt)}>SRT file</a> ·{" "}
          <a download href={sectionFileUrl(pack.caption_files.vtt)}>WebVTT file</a>
        </p>
      ) : null}

      <details>
        <summary>Description, tags and captions for shorts</summary>
        <h5>Description</h5>
        <pre className="prod-text">{pack.captions?.long?.description}</pre>
        {pack.captions?.long?.sourcing_note ? <p className="audio-muted">{pack.captions.long.sourcing_note}</p> : null}
        {pack.captions?.long?.tags?.length ? (
          <>
            <h5>Tags</h5>
            <p>{pack.captions.long.tags.join(", ")}</p>
          </>
        ) : null}
        {pack.captions?.shorts?.captions?.length ? (
          <>
            <h5>Captions for short clips</h5>
            <ul className="prod-list">
              {pack.captions.shorts.captions.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </>
        ) : null}
      </details>

      <button className="audio-secondary-button" disabled={busy || pack.rebuilding} onClick={() => void run(() => sectionsApi.rebuildPackage(production.id))} type="button">
        {pack.rebuilding ? <LoaderCircle className="spin" size={12} /> : <RefreshCw size={12} />} Make these again
      </button>

      <div className="prod-next">
        <h5>Next</h5>
        {production.handed_off ? (
          <>
            <p className="ref-ok">The film is in the Short-Form Studio and the Publishing Studio.</p>
            <div className="prod-next-links">
              <Link className="audio-primary-button" href="/intelligence/shorts">
                Cut shorts from it <ArrowRight size={14} />
              </Link>
              <Link className="audio-secondary-button" href="/intelligence/publishing">
                Schedule or post it <ArrowRight size={14} />
              </Link>
            </div>
          </>
        ) : (
          <p className="audio-muted">
            Approve the film and it goes to the Short-Form Studio, to cut vertical clips, and to the Publishing
            Studio, to schedule or post.
          </p>
        )}
      </div>
    </div>
  );
}

const WAITING = new Set(["analysing", "understanding"]);

/**
 * Your own pictures and clips. You add them; the system looks at each one and places it
 * only with narration it matches, or says why it was not used.
 */
export function YourMaterial({
  production,
  section,
  onRebuild,
}: {
  production: Production;
  section: SectionDetail | null;
  onRebuild: (sectionId: string) => Promise<void>;
}) {
  const [items, setItems] = useState<Material[]>([]);
  const [note, setNote] = useState("");
  const [rights, setRights] = useState("");
  const [credit, setCredit] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const productionId = production.id;

  const load = useCallback(async () => {
    try {
      setItems(await sectionsApi.materials(productionId));
    } catch (reason) {
      setError(message(reason));
    }
  }, [productionId]);

  useEffect(() => {
    const first = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(first);
  }, [load]);

  const waiting = items.some((item) => WAITING.has(item.status));
  useEffect(() => {
    if (!waiting) return;
    const tick = window.setInterval(() => void load(), 2500);
    return () => window.clearInterval(tick);
  }, [waiting, load]);

  async function add() {
    const picked = file.current?.files?.[0];
    if (!picked) {
      setError("Choose a picture or a clip first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await sectionsApi.addMaterial(productionId, picked, { note, rights, credit, section: section?.number });
      setNote("");
      setCredit("");
      if (file.current) file.current.value = "";
      await load();
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: string) {
    setBusy(true);
    try {
      await sectionsApi.deleteMaterial(id);
      await load();
    } catch (reason) {
      setError(message(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="prod-materials">
      <h4>Your own material</h4>
      <p className="audio-muted">
        Add a picture or a clip you would rather see. You do not say where it goes: the system looks at it and
        uses it only with narration it matches. If nothing in the script matches, it is not used and you are told why.
      </p>
      <p className="audio-muted">
        A clip in which someone speaks is heard with its own sound: the narrator stops, the clip plays, the music
        steps back, then the narration carries on. Write “mute” in the description to keep it silent, or “play the
        real audio” to hear a clip that has no speech (a launch, a crowd). This applies to the newest section; a
        section that already has later sections keeps its timing and shows the clip silently.
      </p>
      <div className="prod-material-form">
        <label className="audio-field">
          <span>Picture or clip (JPEG, PNG, WebP, MP4, MOV, WebM — up to 300 MB)</span>
          <input accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime,video/webm" ref={file} type="file" />
        </label>
        <label className="audio-field">
          <span>What it shows (helps place it correctly)</span>
          <input maxLength={400} onChange={(event) => setNote(event.target.value)} placeholder="e.g. Steam dredgers working in the canal, 1867" value={note} />
        </label>
        <label className="audio-field">
          <span>Why you may use it (kept in the rights record)</span>
          <input maxLength={400} onChange={(event) => setRights(event.target.value)} placeholder="e.g. I took this photograph / licensed from …" value={rights} />
        </label>
        <label className="audio-field">
          <span>Credit (optional)</span>
          <input maxLength={200} onChange={(event) => setCredit(event.target.value)} value={credit} />
        </label>
        <button className="audio-primary-button" disabled={busy || rights.trim().length < 3} onClick={() => void add()} type="button">
          {busy ? <LoaderCircle className="spin" size={14} /> : <Upload size={14} />} Add material
        </button>
      </div>
      {error ? <p className="ref-bad" role="alert">{error}</p> : null}

      {items.length ? (
        <ul className="prod-material-list">
          {items.map((item) => {
            const where = item.placement;
            const here = section !== null && where.section === section.number;
            return (
              <li className="prod-material" key={item.id}>
                {item.media_kind === "image" ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img alt={item.note || item.filename} src={sectionFileUrl(item.key)} />
                ) : (
                  <video controls muted preload="metadata" src={sectionFileUrl(item.key)} />
                )}
                <div>
                  <strong>{item.filename}</strong>
                  {WAITING.has(item.status) ? (
                    <p role="status">
                      <LoaderCircle className="spin" size={12} /> Looking at it to decide where it belongs.
                    </p>
                  ) : null}
                  {item.status === "failed" ? <p className="ref-bad">{item.error_message}</p> : null}
                  {item.status === "withdrawn" ? <p className="audio-muted">Withdrawn: it will not be used in new renders.</p> : null}
                  {item.status === "ready" ? (
                    <>
                      <p className={where.decision === "placed" ? "ref-ok" : "ref-bad"}>
                        {where.decision === "placed"
                          ? `Placed${where.section ? ` in section ${where.section}` : ""}.`
                          : "Not used."}{" "}
                        <span className="prod-reason">{where.reason}</span>
                      </p>
                      {where.next ? <p>{where.next}</p> : null}
                      <p className="audio-muted">
                        Understood as: {item.understanding.kind ?? "not classified"}
                        {item.understanding.text_on_screen ? ` · words in it: “${item.understanding.text_on_screen.slice(0, 120)}”` : ""}
                        {item.understanding.speech ? ` · said in it: “${item.understanding.speech.slice(0, 120)}”` : ""}
                        {where.method ? ` · judged by ${where.method}` : ""}
                      </p>
                      {(item.understanding.missing ?? []).map((gap) => (
                        <p className="audio-muted" key={gap}>Not checked: {gap}</p>
                      ))}
                      {where.needs_rebuild && where.section_id ? (
                        <button className="audio-secondary-button" disabled={busy} onClick={() => void onRebuild(where.section_id as string)} type="button">
                          <RefreshCw size={12} /> Rebuild section {where.section} with it{here ? "" : " (another section)"}
                        </button>
                      ) : null}
                    </>
                  ) : null}
                </div>
                <button aria-label={`Remove ${item.filename}`} className="audio-secondary-button" disabled={busy} onClick={() => void remove(item.id)} type="button">
                  <Trash2 size={12} />
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
