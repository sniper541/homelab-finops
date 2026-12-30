import { GlassButton } from "@/components/liquid-glass/glass-button";
import { GlassCard } from "@/components/liquid-glass/glass-card";
import type { EntryButtonProps, EntryCardProps } from "./EntryGlass";
import "./glass-utilities.css";

export function EntryGlassButton(props: EntryButtonProps) {
  return <GlassButton {...props} material="tinted" pull={false} />;
}

export function EntryGlassCard({ children }: EntryCardProps) {
  return <GlassCard material="tinted" adaptive={false} className="entry-glass-card">{children}</GlassCard>;
}
