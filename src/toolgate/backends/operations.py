# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Operations backend MCP server: scheduled field and account jobs.
# Connections: seed data in data.py, tool definitions from toolspec.py.

from __future__ import annotations

from toolgate.backends.base import BackendServer
from toolgate.backends.data import SEED
from toolgate.toolspec import RiskTier, ToolError, ToolSpec, schema, string


def _find(store, job_id):
    for job in store["jobs"]:
        if job["job_id"] == job_id:
            return job
    raise ToolError(f"job not found: {job_id}")


def list_jobs(store, status=""):
    hits = [j for j in store["jobs"] if not status or j["status"] == status]
    return {"jobs": hits, "count": len(hits)}


def get_job(store, job_id):
    return dict(_find(store, job_id))


def schedule_job(store, customer_id, title, scheduled_for):
    job_id = f"JOB-{5000 + len(store['jobs']) + 1}"
    record = {"job_id": job_id, "customer_id": customer_id, "title": title,
              "status": "scheduled", "scheduled_for": scheduled_for}
    store["jobs"].append(record)
    return dict(record)


def cancel_job(store, job_id):
    job = _find(store, job_id)
    if job["status"] == "completed":
        raise ToolError("a completed job cannot be cancelled")
    job["status"] = "cancelled"
    return dict(job)


class OperationsServer(BackendServer):
    server_id = "operations"
    name = "Operations"
    description = "Scheduled jobs, surveys, reviews and training sessions."

    def __init__(self):
        super().__init__({"jobs": SEED["jobs"]})

    def register_tools(self):
        self.add(ToolSpec("operations", "list_jobs", "List scheduled jobs, optionally filtered by status.",
                          schema({"status": string("Job status filter")}), RiskTier.READ, list_jobs))
        self.add(ToolSpec("operations", "get_job", "Get one job by job_id.",
                          schema({"job_id": string("Job identifier, for example JOB-5001")}, ["job_id"]),
                          RiskTier.READ, get_job))
        self.add(ToolSpec("operations", "schedule_job", "Schedule a job for a customer on a date.",
                          schema({"customer_id": string("Customer identifier"), "title": string("Job title"),
                                  "scheduled_for": string("Date, YYYY-MM-DD")},
                                 ["customer_id", "title", "scheduled_for"]),
                          RiskTier.WRITE, schedule_job))
        self.add(ToolSpec("operations", "cancel_job", "Cancel a scheduled job.",
                          schema({"job_id": string("Job identifier")}, ["job_id"]),
                          RiskTier.WRITE, cancel_job))
