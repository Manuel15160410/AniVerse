import type { ReactNode } from "react";

export type BadgeVariant = "blue" | "purple" | "success" | "error" | "warn" | "muted";

interface BadgeProps {
  variant?: BadgeVariant;
  children: ReactNode;
}

export function Badge({ variant = "muted", children }: BadgeProps) {
  return <span className={`badge badge--${variant}`}>{children}</span>;
}
