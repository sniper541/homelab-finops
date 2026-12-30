import { GlassButton } from "@/components/liquid-glass/glass-button";
import { GlassCard } from "@/components/liquid-glass/glass-card";
import { GlassLayer } from "@/components/liquid-glass/glass-layer";
import type { EntryButtonProps, EntryCardProps } from "./EntryGlass";
import "./glass-utilities.css";

export function EntryGlassButton(props: EntryButtonProps) {
  return <GlassButton {...props} surface="liquid" tint={0.29} pull={false} />;
}

export function EntryGlassCard({ children }: EntryCardProps) {
  return <GlassCard surface="clear" tintAmount={0.3} adaptive={false} className="entry-glass-card">{children}</GlassCard>;
}

export function NavigationGlass() {
  return <GlassLayer surface="frosted" look={{ amount: 0.35 }} backdrop=".workspace-chrome"
    floating swell={false} pull={false} />;
}

export function ActionGlass() {
  return <GlassLayer surface="liquid" tint={0.32} blur={3} backdrop=".workspace-header" pull={false} />;
}
