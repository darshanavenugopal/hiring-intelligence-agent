export async function api(path, method = "GET", body) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message = Array.isArray(detail) ? detail[0]?.msg?.replace("Value error, ", "") : detail;
    throw new Error(message || `Request failed (${response.status})`);
  }
  return data;
}

export function ago(iso, precision) {
  const hours = (Date.now() - new Date(iso)) / 3.6e6;
  if (precision === "day") return hours < 24 ? "today" : hours < 48 ? "yesterday" : `${Math.floor(hours / 24)} days ago`;
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} min ago`;
  if (hours < 24) return `${Math.floor(hours)} h ago`;
  const days = Math.floor(hours / 24);
  return `${days} day${days === 1 ? "" : "s"} ago`;
}

export function pay(salaries) {
  if (!salaries.length) return "Salary not listed";
  const best = salaries.find((s) => s.currency === "CAD") || salaries[0];
  const amount = (n) => `${Math.round(n / 1000)}K`;
  return `${best.currency} ${amount(best.min)} to ${amount(best.max)}`;
}
