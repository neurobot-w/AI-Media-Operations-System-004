"use client";

import { Check, LoaderCircle, Plus } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { getNichePresets, switchNiche } from "@/lib/api";
import type { NichePreset } from "@/lib/types";

/**
 * One-click niche switching. Choosing a niche re-points research queries,
 * proposals, and editing style; the narrator voice never changes.
 */
export default function NicheSwitcher({ onSwitched }: { onSwitched?: () => void }) {
  const [presets, setPresets] = useState<NichePreset[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [custom, setCustom] = useState("");
  const [message, setMessage] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  const load = useCallback(async () => {
    try {
      setPresets((await getNichePresets()).items);
    } catch {
      setMessage({ tone: "error", text: "Niches could not be loaded right now." });
    }
  }, []);

  useEffect(() => {
    let active = true;
    void getNichePresets()
      .then((result) => {
        if (active) setPresets(result.items);
      })
      .catch(() => {
        if (active) setMessage({ tone: "error", text: "Niches could not be loaded right now." });
      });
    return () => {
      active = false;
    };
  }, []);

  async function choose(payload: { preset_slug?: string; custom_label?: string }, key: string) {
    setBusy(key);
    setMessage(null);
    try {
      const result = await switchNiche(payload);
      setMessage({
        tone: "ok",
        text: `Switched to ${result.niche_label}. New research and proposals will follow this niche; the narrator voice is unchanged.`,
      });
      setCustom("");
      await load();
      window.dispatchEvent(new CustomEvent("niche-switched"));
      onSwitched?.();
    } catch {
      setMessage({ tone: "error", text: "The niche could not be switched. Try again." });
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="niche-switcher" aria-label="Niche switcher" data-testid="niche-switcher">
      <div className="niche-grid">
        {presets.map((preset) => (
          <button
            aria-pressed={preset.active}
            className={`niche-card ${preset.active ? "is-active" : ""}`}
            disabled={busy !== null}
            key={preset.slug}
            onClick={() => !preset.active && void choose({ preset_slug: preset.slug }, preset.slug)}
            type="button"
          >
            <span className="niche-card-emoji" aria-hidden="true">{preset.emoji}</span>
            <strong>{preset.name}</strong>
            <small>{preset.tagline}</small>
            {preset.active ? <span className="niche-card-live"><Check size={11} /> ACTIVE</span> : null}
            {busy === preset.slug ? <LoaderCircle className="spin niche-card-spin" size={14} /> : null}
          </button>
        ))}
      </div>
      <form
        className="niche-custom"
        onSubmit={(event) => {
          event.preventDefault();
          if (custom.trim().length >= 2) void choose({ custom_label: custom.trim() }, "custom");
        }}
      >
        <label htmlFor="custom-niche">Any other niche</label>
        <input
          id="custom-niche"
          maxLength={60}
          onChange={(event) => setCustom(event.target.value)}
          placeholder="e.g. Space exploration, Skincare, Chess…"
          value={custom}
        />
        <button disabled={busy !== null || custom.trim().length < 2} type="submit">
          {busy === "custom" ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />} Use niche
        </button>
      </form>
      {message ? (
        <p className={`niche-message ${message.tone === "error" ? "is-error" : ""}`} role="status">{message.text}</p>
      ) : null}
    </section>
  );
}
