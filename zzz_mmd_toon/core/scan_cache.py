# SPDX-License-Identifier: GPL-3.0-or-later
"""Short-lived cache for mapping plans.

The sidebar "扫描材质" step and "一键配置" both call workflow.scan() on the same
pre-split meshes; recomputing the plan costs seconds. This cache is invalidated by
any caller-visible change (mesh/material/topology/saved-mapping signature) and
expires after a fixed TTL so stale evidence can never outlive one editing session.
"""
from __future__ import annotations

import copy
import time

TTL_SECONDS = 600.0


class ScanCache:
    def __init__(self, ttl=TTL_SECONDS):
        self.ttl = float(ttl)
        self.key = None
        self.plan = None
        self.stamp = 0.0

    def clear(self):
        self.key = None
        self.plan = None
        self.stamp = 0.0

    def get(self, signature, *, now=None):
        """Return an isolated copy of the cached plan, or None when unusable."""
        if signature is None or self.key != signature or self.plan is None:
            return None
        moment = time.monotonic() if now is None else float(now)
        if moment - self.stamp > self.ttl or moment < self.stamp:
            return None
        return copy.deepcopy(self.plan)

    def put(self, signature, plan, *, now=None):
        if signature is None:
            return
        self.key = signature
        self.plan = copy.deepcopy(plan)
        self.stamp = time.monotonic() if now is None else float(now)
