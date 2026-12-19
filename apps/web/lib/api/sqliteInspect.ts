// LOWLEVEL (experimental): read-only inspection of a SQLite database exhibit (and the exhibit the
// examiner names as its WAL). The inspection is metadata only (offsets, states, storage classes,
// digests); page bytes come only from the page view, which the API records as viewed first.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseSqliteInspect = S["CaseSqliteInspectResponse"];
export type SqliteInspectPayload = S["SqliteInspectPayload"];
export type SqliteRow = S["RowEntry"];
export type SqliteCellLocation = S["CellLocation"];
export type SqliteFrame = S["WalFrame"];
export type SqliteFreeSpace = S["FreeSpace"];
export type SqliteFreelistPage = S["FreelistPage"];
export type SqlitePageEntry = S["PageEntry"];
export type SqliteTable = S["TableEntry"];
export type SqlitePageView = S["SqlitePageView"];
export type SqlitePageRegion = S["PageRegion"];

export type PageWant = { source: "db"; page: number } | { source: "wal"; frame: number };

const base = (caseId: string, fileId: string) =>
  `/v1/cases/${encodeURIComponent(caseId)}/exhibits/${encodeURIComponent(fileId)}`;

export const sqliteInspectApi = {
  run(caseId: string, fileId: string, walFileId: string | null): Promise<CaseSqliteInspect> {
    return request("POST", `${base(caseId, fileId)}/sqlite-inspect`, walFileId ? { wal_file_id: walFileId } : {});
  },
  page(caseId: string, fileId: string, walFileId: string | null, want: PageWant): Promise<SqlitePageView> {
    return request("POST", `${base(caseId, fileId)}/sqlite-page`, {
      ...want,
      ...(walFileId ? { wal_file_id: walFileId } : {}),
    });
  },
};
