import { useEffect, useState, useSyncExternalStore, type ComponentPropsWithoutRef, type ReactNode } from "react";

export type EntryButtonProps = Pick<ComponentPropsWithoutRef<"button">, "children" | "className" | "disabled" | "type">;
export type EntryCardProps = Pick<ComponentPropsWithoutRef<"div">, "children">;

const modeKey = "finops.glass.effects";
const reducedEffects = "(prefers-reduced-motion: reduce), (prefers-reduced-transparency: reduce), (forced-colors: active)";
type Effects = typeof import("./EntryGlassEffects");

function subscribe(onChange: () => void) {
  const preference = window.matchMedia(reducedEffects);
  preference.addEventListener("change", onChange);
  return () => preference.removeEventListener("change", onChange);
}

function canEnhance() {
  return !window.matchMedia(reducedEffects).matches;
}

function readPreference() {
  try {
    return window.localStorage.getItem(modeKey) !== "off";
  } catch {
    return false;
  }
}

export function useEntryGlass() {
  const allowed = useSyncExternalStore(subscribe, canEnhance, () => false);
  const [enabled, setEnabled] = useState(readPreference);
  const [effects, setEffects] = useState<Effects>();
  const [unavailable, setUnavailable] = useState(false);

  useEffect(() => {
    if (!allowed || !enabled || effects || unavailable) return;
    const context = document.createElement("canvas").getContext("webgl2", {
      failIfMajorPerformanceCaveat: true
    });
    if (!context) {
      setUnavailable(true);
      return;
    }
    context.getExtension("WEBGL_lose_context")?.loseContext();
    let active = true;
    import("./EntryGlassEffects").then(
      module => { if (active) setEffects(module); },
      () => { if (active) setUnavailable(true); }
    );
    return () => { active = false; };
  }, [allowed, enabled, effects, unavailable]);

  function toggle() {
    const next = !enabled;
    setEnabled(next);
    try {
      window.localStorage.setItem(modeKey, next ? "on" : "off");
    } catch {
      // The preference still applies until the next reload.
    }
  }

  return { effects: allowed && enabled ? effects : undefined, allowed, enabled, unavailable, toggle };
}

export function EntryGlassButton({ effects, ...props }: EntryButtonProps & { effects?: Effects }) {
  return effects ? <effects.EntryGlassButton {...props} /> : <button {...props} />;
}

export function EntryGlassCard({ effects, children }: { effects?: Effects; children: ReactNode }) {
  return effects ? <effects.EntryGlassCard>{children}</effects.EntryGlassCard> : <div className="entry-glass-card">{children}</div>;
}

export function GlassDetailSetting({ preference }: { preference: ReturnType<typeof useEntryGlass> }) {
  if (!preference.allowed || preference.unavailable) return null;
  return <label className="glass-effects-setting">
    <input type="checkbox" role="switch" checked={preference.enabled} onChange={preference.toggle} />
    Преломление стекла
  </label>;
}
