export function toMessage(error: unknown): string {
  if (error instanceof Error && error.message.trim()) return error.message.trim();
  if (typeof error === "string" && error.trim()) return error.trim();
  return "Something went wrong.";
}

export function shortRunId(id: string): string {
  const cleaned = id.replace(/^run_/, "");
  if (!cleaned) return id;
  return cleaned.length > 18 ? cleaned.slice(0, 8) : cleaned;
}
