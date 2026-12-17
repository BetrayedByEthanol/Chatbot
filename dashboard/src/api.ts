export const API = "/api/v1/admin";
export type InspectionSession = {kind: "inspection"; instance_id: string};
export type ApplicationSession = {kind: "application"; instance_id: string};
export type LifecycleSession = {kind: "lifecycle"; instance_id: string};
export type OperatorSession = {kind: "operator"; instance_id: null};
export type ConfigurationSession = {kind: "configuration"; instance_id: string};
export type AdminSession = {kind:"admin";instance_id:string};
export type Session = InspectionSession | ApplicationSession | LifecycleSession | OperatorSession | ConfigurationSession | AdminSession;

export class RequestError extends Error {
  constructor(readonly status: number) { super("Request unavailable"); }
}
export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(API + path, { ...options, credentials: "same-origin", cache: "no-store",
    headers: options.method === "POST" ? {"Content-Type": "application/json"} : undefined });
  if (!response.ok) throw new RequestError(response.status);
  return response.status === 204 ? undefined as T : await response.json() as T;
}
export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, {method: "POST", body: JSON.stringify(body)});
}
export const denied = (error: unknown) => error instanceof RequestError && [401, 403].includes(error.status);
export function isSession(value: unknown): value is Session {
  if (!value || typeof value !== "object") return false;
  const s = value as Record<string, unknown>;
  return s.kind === "operator" ? s.instance_id === null :
    (s.kind === "inspection" || s.kind === "application" || s.kind === "lifecycle" || s.kind === "configuration" || s.kind === "admin") && typeof s.instance_id === "string";
}
