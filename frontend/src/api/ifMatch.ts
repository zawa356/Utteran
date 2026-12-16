/**
 * `If-Match` header value shared by all production v1 clients (jobs, queue, setup, worksets,
 * re-export, resources). Kept apart from `./v1` so these clients do not depend on the
 * sync/events client, which only the UI-2/B9 transport tests exercise.
 */

/** `If-Match` takes the strong ETag form the B5/B7 servers emit: `"<revision>"`. */
export function ifMatch(revision: number): string {
  if (!Number.isSafeInteger(revision) || revision < 0) throw new Error("revision");
  return `"${revision}"`;
}
