"""Start a run: fix caps and the task record once, then hand off to the researcher."""
from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass
from pathlib import Path
from time import time

from contract import Complete, Model

_RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")

@dataclass(frozen=True)
class DirectorConfig:
    max_micro_usd: int
    max_model_calls: int
    model: Model
    director_model: Model
    token_ceiling: int
    brief_dir: Path
    work_root: Path
    complete: Complete | None = None
    director_briefs: bool = False  # the director's model writes each lane's brief

def task_record(pack, config) -> dict:
    record = {
        "name": pack.name,
        "goal": pack.goal,
        "protected": list(pack.protected),
        "dev_command": pack.check_dev.command if pack.check_dev is not None else None,
        "lanes": [{"name": lane.name, "brief": lane.brief} for lane in pack.lanes],
        "lane_model_calls": pack.caps.model_calls,
        "model": dataclasses.asdict(config.model),
        "director_model": dataclasses.asdict(config.director_model),
        "token_ceiling": config.token_ceiling,
    }
    if config.director_briefs:  # only when on: the record of a run without it stays as it was
        record["director_briefs"] = True
    return record

def compute_caps(pack, config, *, clock=time) -> dict:
    minutes = pack.caps.minutes
    max_launches = len(pack.lanes) + 2
    return {
        "deadline": clock() + minutes * 60,
        "max_micro_usd": config.max_micro_usd,
        "max_model_calls": config.max_model_calls,
        "max_launches": max_launches,
        "max_calls": pack.caps.runner_requests + config.max_model_calls + max_launches,
    }

def start(store, run_id: str, pack, config, *, clock=time) -> tuple[dict, bool]:
    try:
        return store.get(run_id), False
    except KeyError:
        pass

    for field in ("max_micro_usd", "max_model_calls", "token_ceiling"):
        value = getattr(config, field)
        if type(value) is not int or value <= 0:
            raise ValueError(f"{field} must be a positive int, got {value!r}")

    if not isinstance(run_id, str) or _RUN_ID_RE.fullmatch(run_id) is None:
        raise ValueError(f"invalid run_id: {run_id!r}")

    return store.create(run_id, task_record(pack, config), compute_caps(pack, config, clock=clock))