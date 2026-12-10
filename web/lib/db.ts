import Database from "better-sqlite3";
import path from "node:path";
import {collapseDuplicateGroups, OtherLocation} from "@/lib/duplicates";

// Points at the SAME sqlite file the Python pipeline (dedup.py) writes to
// — this app is a read/write viewer on top of it, not a separate data
// store. Override with DB_PATH if your job-search-tool checkout lives
// somewhere other than the parent of this web/ folder.
const DB_PATH = process.env.DB_PATH || path.join(process.cwd(), "..", "data", "seen_jobs.sqlite3");

export const MY_STATUS_VALUES = ["applied", "interview", "rejected", "skipped", "silence"] as const;
export type MyStatus = (typeof MY_STATUS_VALUES)[number];

export type JobRow = {
  url: string;
  company: string;
  title: string;
  location: string;
  posted_at: string | null;
  description: string;
  passed_filters: number;
  source: string | null;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  match_score: number | null;
  stack_fit: number | null;
  recommendation: string | null;
  genuine_gaps: string | null;
  transferable_strengths: string | null;
  risk_factors: string | null;
  my_status: MyStatus | null;
  notes: string | null;
  group_id: string | null;
  // computed
  status: string;
  other_locations: OtherLocation[];
};

let db: Database.Database | null = null;

function getDb(): Database.Database {
  if (db) return db;
  db = new Database(DB_PATH);
  // Mirrors dedup.py's SCHEMA for the tables this app touches — if the
  // Python pipeline hasn't run yet, `npm run dev` still starts cleanly
  // instead of erroring on a missing table.
  db.exec(`
    CREATE TABLE IF NOT EXISTS job_details (
      url TEXT PRIMARY KEY,
      company TEXT,
      title TEXT,
      location TEXT,
      posted_at TEXT,
      description TEXT,
      passed_filters INTEGER,
      fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
      source TEXT,
      salary_min REAL,
      salary_max REAL,
      salary_currency TEXT
    );
    CREATE TABLE IF NOT EXISTS ai_evaluations (
      url TEXT PRIMARY KEY,
      match_score INTEGER,
      recommendation TEXT,
      genuine_gaps TEXT,
      transferable_strengths TEXT,
      risk_factors TEXT,
      model TEXT,
      evaluated_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS ai_filter (
      url TEXT PRIMARY KEY,
      passed INTEGER,
      rejection_reason TEXT,
      answers TEXT,
      model TEXT,
      evaluated_at TEXT DEFAULT CURRENT_TIMESTAMP,
      group_id TEXT
    );
    CREATE TABLE IF NOT EXISTS user_status (
      url TEXT PRIMARY KEY,
      my_status TEXT,
      notes TEXT,
      updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
  `);
  return db;
}

export function getJobs(): JobRow[] {
  const rows = getDb()
    .prepare(
      `
      SELECT jd.url, jd.company, jd.title, jd.location, jd.posted_at,
             jd.description, jd.passed_filters, jd.source,
             jd.salary_min, jd.salary_max, jd.salary_currency,
             ae.match_score, json_extract(ap.answers, '$.stack_fit.score') AS stack_fit,
             ae.recommendation, ae.genuine_gaps,
             ae.transferable_strengths, ae.risk_factors,
             us.my_status, us.notes, ap.group_id
      FROM job_details jd
      LEFT JOIN ai_evaluations ae ON jd.url = ae.url
      LEFT JOIN user_status us ON jd.url = us.url
      LEFT JOIN ai_filter ap ON jd.url = ap.url
      WHERE jd.passed_filters = 1 AND (ap.passed IS NULL OR ap.passed = 1)
      ORDER BY ae.match_score DESC
      `
    )
    .all() as Omit<JobRow, "status" | "other_locations">[];

  return collapseDuplicateGroups(rows).map((r) => ({
    ...r,
    status: r.recommendation ?? "not_evaluated", // apply | consider | skip | not_evaluated
  }));
}

export function jobExists(url: string): boolean {
  return getDb().prepare("SELECT 1 FROM job_details WHERE url = ?").get(url) !== undefined;
}

export function saveUserStatus(url: string, myStatus: string | null, notes: string | null): void {
  getDb()
    .prepare(
      `
      INSERT INTO user_status (url, my_status, notes, updated_at)
      VALUES (?, ?, ?, CURRENT_TIMESTAMP)
      ON CONFLICT(url) DO UPDATE SET
        my_status = excluded.my_status,
        notes = excluded.notes,
        updated_at = CURRENT_TIMESTAMP
      `
    )
    .run(url, myStatus || null, notes || null);
}
