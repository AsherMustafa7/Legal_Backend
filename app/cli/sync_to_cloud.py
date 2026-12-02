"""
HTTPS Bulk Cloud Sync CLI.

Streams the pre-cleaned local SQLite database (`data/legal_cases.db`) in chunks
over standard HTTPS (port 443) to a deployed NyayaGeo backend (e.g. Hugging Face
Space connected to Neon PostgreSQL), authenticated via `X-Admin-Key`.

This completely avoids ISP/firewall blocks on PostgreSQL TCP port 5432 and
preserves all local data cleaning, court disambiguation, and `legal_key` backfills.

Usage:
    $env:ADMIN_API_KEY = "your-admin-key"
    python -m app.cli.sync_to_cloud --target-url https://ashermustafa7-legal-backend.hf.space
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

import httpx


def _load_sqlite_rows(sqlite_path: Path, table: str) -> list[dict[str, Any]]:
    conn = sqlite3.connect(str(sqlite_path))
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(f"SELECT * FROM {table} ORDER BY id ASC")
        return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _filter_clean_runs(runs: list[dict[str, Any]], include_test_runs: bool) -> list[dict[str, Any]]:
    if include_test_runs:
        return runs
    # Keep authoritative precomputed research benchmarks (num_cases >= 500),
    # deduplicated to latest run per (corpus_scope, algorithm).
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for run in runs:
        if int(run.get("num_cases") or 0) < 500:
            continue
        key = (str(run.get("corpus_scope") or ""), str(run.get("algorithm") or ""))
        latest[key] = run
    return list(latest.values())


def _post_with_retry(
    client: httpx.Client,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    max_retries: int = 4,
) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code == 403:
                raise RuntimeError(
                    "403 Forbidden: ADMIN_API_KEY did not match the server's ADMIN_API_KEY secret."
                )
            if resp.status_code >= 500:
                raise RuntimeError(f"Server HTTP {resp.status_code}: {resp.text[:300]}")
            resp.raise_for_status()
            return resp.json()
        except RuntimeError as exc:
            if "403 Forbidden" in str(exc):
                raise
            last_err = exc
        except Exception as exc:  # noqa: BLE001
            last_err = exc

        if attempt < max_retries:
            wait = 2.0 * attempt
            print(f"  [retry {attempt}/{max_retries - 1}] Transient error ({last_err}); waiting {wait:.0f}s...")
            time.sleep(wait)

    raise RuntimeError(f"Failed after {max_retries} attempts: {last_err}")


def sync_sqlite_to_cloud(
    sqlite_path: Path,
    target_url: str,
    admin_key: str,
    chunk_size: int = 1000,
    include_test_runs: bool = False,
) -> dict[str, Any]:
    if not sqlite_path.exists():
        raise FileNotFoundError(f"Local SQLite database not found: {sqlite_path}")
    if not admin_key.strip():
        raise ValueError("Admin key is required. Pass --admin-key or set $env:ADMIN_API_KEY.")

    base = target_url.rstrip("/")
    endpoint = f"{base}/api/ingestion/bulk-sync"
    headers = {"X-Admin-Key": admin_key.strip()}

    print(f"Reading local SQLite corpus from {sqlite_path}...")
    cases = _load_sqlite_rows(sqlite_path, "legal_cases")
    all_runs = _load_sqlite_rows(sqlite_path, "clustering_runs")
    runs = _filter_clean_runs(all_runs, include_test_runs=include_test_runs)
    print(f"Loaded {len(cases):,} cleaned cases and {len(runs)} clustering benchmark runs.")

    total_chunks = max(1, (len(cases) + chunk_size - 1) // chunk_size)
    t0 = time.perf_counter()

    with httpx.Client(timeout=httpx.Timeout(120.0, connect=30.0)) as client:
        # Step 1: Verify server health first
        health_resp = client.get(f"{base}/api/health")
        health_resp.raise_for_status()
        print(f"Connected to {base} (current cloud cases: {health_resp.json().get('total_cases', '?')})")

        # Step 2: Stream case chunks
        last_result: dict[str, Any] = {}
        for idx in range(total_chunks):
            start = idx * chunk_size
            chunk = cases[start : start + chunk_size]
            is_first = idx == 0
            is_last = idx == total_chunks - 1
            payload = {
                "reset_cases": is_first,
                "reset_clustering_runs": is_first,
                "reset_pending_counter": is_last,
                "cases": chunk,
                "clustering_runs": runs if is_first else [],
            }
            last_result = _post_with_retry(client, endpoint, payload, headers)
            elapsed = time.perf_counter() - t0
            print(
                f"  Chunk {idx + 1}/{total_chunks} synced "
                f"({last_result.get('total_cases_in_db', 0):,} / {len(cases):,} cases in cloud DB, "
                f"{elapsed:.1f}s elapsed)"
            )

        # Step 3: Final health check
        final_health = client.get(f"{base}/api/health").json()
        print(
            f"\nSync complete in {time.perf_counter() - t0:.1f}s! "
            f"Cloud DB now has {final_health.get('total_cases', 0):,} cases "
            f"({final_health.get('geocoded_cases', 0):,} geocoded) "
            f"and {last_result.get('total_runs_in_db', 0)} clustering runs."
        )
        return final_health


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync local SQLite Legal_Backend DB to cloud over HTTPS.")
    parser.add_argument(
        "--target-url",
        required=True,
        help="Live backend base URL, e.g. https://ashermustafa7-legal-backend.hf.space",
    )
    parser.add_argument(
        "--admin-key",
        default=os.environ.get("ADMIN_API_KEY", ""),
        help="ADMIN_API_KEY matching the deployed server (or set ADMIN_API_KEY env var).",
    )
    parser.add_argument(
        "--sqlite-path",
        default="data/legal_cases.db",
        help="Path to local cleaned SQLite database (default: data/legal_cases.db).",
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=1000,
        help="Cases per HTTPS POST chunk (default: 1000, max: 2500).",
    )
    parser.add_argument(
        "--include-test-runs",
        action="store_true",
        help="Also sync small (<500 case) test clustering runs.",
    )
    args = parser.parse_args()

    try:
        sync_sqlite_to_cloud(
            sqlite_path=Path(args.sqlite_path),
            target_url=args.target_url,
            admin_key=args.admin_key,
            chunk_size=min(max(args.chunk_size, 50), 2500),
            include_test_runs=args.include_test_runs,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"\nERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
