export default function Brand({ children, onClick, compact = false }) {
  return <button className="brand" onClick={onClick} aria-label="OpsPilot home" type="button"><span className="pilot-mark" aria-hidden="true"><i/><b/><em/></span>{!compact && <span>{children || "OpsPilot"}</span>}</button>;
}
