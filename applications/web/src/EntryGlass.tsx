import { useSyncExternalStore, type ComponentPropsWithoutRef } from "react";
import { GlassButton } from "@/components/liquid-glass/glass-button";
import { GlassCard } from "@/components/liquid-glass/glass-card";
import "./glass.css";

const reducedEffects = "(prefers-reduced-motion: reduce), (prefers-reduced-transparency: reduce), (max-width: 760px), (forced-colors: active)";

function subscribe(onChange: () => void) {
  const preference = window.matchMedia(reducedEffects);
  preference.addEventListener("change", onChange);
  return () => preference.removeEventListener("change", onChange);
}

function enhancedEffects() {
  return !window.matchMedia(reducedEffects).matches;
}

function cssOnly() {
  return false;
}

export function EntryGlassButton(props: Pick<ComponentPropsWithoutRef<"button">, "children" | "className" | "disabled" | "type">) {
  const enhanced = useSyncExternalStore(subscribe, enhancedEffects, cssOnly);
  return enhanced
    ? <GlassButton {...props} material="tinted" pull={false} />
    : <button {...props} />;
}

export function EntryGlassCard({ children }: Pick<ComponentPropsWithoutRef<"div">, "children">) {
  const enhanced = useSyncExternalStore(subscribe, enhancedEffects, cssOnly);
  return enhanced
    ? <GlassCard material="tinted" adaptive={false} className="entry-glass-card">{children}</GlassCard>
    : <div className="entry-glass-card">{children}</div>;
}
