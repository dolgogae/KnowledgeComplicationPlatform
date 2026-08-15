import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement> & { size?: number };

const base = (size: number): SVGProps<SVGSVGElement> => ({
  width: size,
  height: size,
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.7,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": true,
});

export function ArrowUpRight({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="M7 17 17 7M8 7h9v9" /></svg>;
}

export function ArrowRight({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="M5 12h14M14 7l5 5-5 5" /></svg>;
}

export function Search({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><circle cx="11" cy="11" r="6.5" /><path d="m16 16 4 4" /></svg>;
}

export function Key({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><circle cx="8" cy="15" r="4" /><path d="m11 12 8-8m-2 2 2 2m-5 1 2 2" /></svg>;
}

export function Vault({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><rect x="3" y="4" width="18" height="16" rx="2" /><circle cx="12" cy="12" r="4" /><path d="M12 8v4l2.5 1.5M6 4v16" /></svg>;
}

export function Nodes({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><circle cx="5" cy="12" r="2.2" /><circle cx="18" cy="6" r="2.2" /><circle cx="18" cy="18" r="2.2" /><path d="m7 11 8.8-4M7 13l8.8 4" /></svg>;
}

export function Shield({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="M12 3 5 6v5c0 4.7 2.9 8.3 7 10 4.1-1.7 7-5.3 7-10V6l-7-3Z" /><path d="m9 12 2 2 4-4" /></svg>;
}

export function Clock({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3.2 2" /></svg>;
}

export function Copy({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><rect x="8" y="8" width="11" height="11" rx="2" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" /></svg>;
}

export function Check({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="m5 12 4 4L19 6" /></svg>;
}

export function Close({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="m6 6 12 12M18 6 6 18" /></svg>;
}

export function Spark({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="m12 2 1.4 6.6L20 10l-6.6 1.4L12 18l-1.4-6.6L4 10l6.6-1.4L12 2Z" /></svg>;
}

export function Sync({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="M20 7h-6V1M4 17h6v6" /><path d="M5.7 8A8 8 0 0 1 19 5.3L20 7M4 17l1-1.7A8 8 0 0 0 18.3 16" /></svg>;
}

export function ExternalLink({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="M14 4h6v6M20 4l-9 9" /><path d="M18 13v5a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h5" /></svg>;
}

export function ChevronDown({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="m6 9 6 6 6-6" /></svg>;
}

export function Alert({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><path d="M12 3 2.8 20h18.4L12 3Z" /><path d="M12 9v4m0 3.5v.1" /></svg>;
}

export function Lock({ size = 18, ...props }: IconProps) {
  return <svg {...base(size)} {...props}><rect x="4" y="10" width="16" height="11" rx="2" /><path d="M8 10V7a4 4 0 0 1 8 0v3" /></svg>;
}
