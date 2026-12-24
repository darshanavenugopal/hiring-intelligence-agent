export const TAGS = { retail: "Retail / e-commerce / consumer", startup: "Startup / high-growth", tech: "Major tech employer" };

export function Message({ value }) {
  if (!value) return null;
  return <p role={value.error ? "alert" : "status"} className={`text-sm ${value.error ? "text-red-700" : "text-teal-800"}`}>{value.text}</p>;
}

export function Labelled({ label, hint, children }) {
  return (
    <label className="block text-sm">
      <span className="font-medium">{label}</span>
      {hint && <span className="block text-stone-500">{hint}</span>}
      <span className="mt-1 block">{children}</span>
    </label>
  );
}
