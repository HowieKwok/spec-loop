"""P2b2 task-tree：tree.json/audit.json 与确定性审计。"""

import hashlib
import math
import shutil
import time
from pathlib import Path

from . import contract, scope, state
from .mode import is_active

MAX_DEPTH = 3
MAX_CHILDREN = 8
MAX_NODES = 20
LEASE_SECONDS = 15 * 60
MAX_ATTEMPTS = 3
STATUSES = ("pending", "running", "done", "failed", "blocked")


class TreeError(ValueError):
    pass


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise TreeError("%s must be a non-empty string" % name)
    return value.strip()


def _node(raw, index):
    if not isinstance(raw, dict):
        raise TreeError("nodes[%d] must be an object" % index)
    node_id = _text(raw.get("id"), "nodes[%d].id" % index)
    parent = raw.get("parent")
    if parent is not None:
        parent = _text(parent, "nodes[%d].parent" % index)
    covers = raw.get("covers", [])
    if not isinstance(covers, list):
        raise TreeError("nodes[%d].covers must be a list" % index)
    covers = [_text(item, "nodes[%d].covers" % index) for item in covers]
    allowed = raw.get("allowed_paths")
    if not isinstance(allowed, list) or not allowed:
        raise TreeError("nodes[%d].allowed_paths must be a non-empty list" % index)
    paths = []
    for i, item in enumerate(allowed):
        try:
            paths.append(contract.check_path(item, "nodes[%d].allowed_paths[%d]" % (index, i)))
        except ValueError as exc:
            raise TreeError(str(exc))
    status_value = raw.get("status", "pending")
    if status_value not in STATUSES:
        raise TreeError("nodes[%d].status is invalid" % index)
    attempts = raw.get("attempts", 0)
    if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 0:
        raise TreeError("nodes[%d].attempts must be a non-negative integer" % index)
    evidence_ids = raw.get("evidence_ids", [])
    if not isinstance(evidence_ids, list):
        raise TreeError("nodes[%d].evidence_ids must be a list" % index)
    return {
        "id": node_id,
        "parent": parent,
        "covers": covers,
        "allowed_paths": paths,
        "status": status_value,
        "attempts": attempts,
        "evidence_ids": [str(item) for item in evidence_ids],
    }


def _edge(raw, index):
    if not isinstance(raw, dict):
        raise TreeError("edges[%d] must be an object" % index)
    return {
        "from": _text(raw.get("from"), "edges[%d].from" % index),
        "to": _text(raw.get("to"), "edges[%d].to" % index),
    }


def normalize_payload(payload, task_id=None):
    if not isinstance(payload, dict):
        raise TreeError("tree payload must be a JSON object")
    raw_nodes = payload.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise TreeError("nodes must be a non-empty list")
    raw_edges = payload.get("edges", [])
    if not isinstance(raw_edges, list):
        raise TreeError("edges must be a list")
    dispatch = payload.get("dispatch_queue", [])
    if not isinstance(dispatch, list):
        raise TreeError("dispatch_queue must be a list")
    baseline = payload.get("batch_baseline", {})
    if not isinstance(baseline, dict):
        raise TreeError("batch_baseline must be an object")
    return {
        "schema_version": 1,
        "task_id": task_id,
        "nodes": [_node(raw, i) for i, raw in enumerate(raw_nodes)],
        "edges": [_edge(raw, i) for i, raw in enumerate(raw_edges)],
        "dispatch_queue": dispatch,
        "batch_baseline": baseline,
        "revision": 1,
        "updated_at": time.time(),
    }


def _check(check_id, status, detail):
    return {"id": check_id, "status": status, "detail": detail}


def _depth_map(nodes):
    by_id = {node["id"]: node for node in nodes}
    depths = {}

    def visit(node_id, seen):
        if node_id in depths:
            return depths[node_id]
        if node_id in seen or node_id not in by_id:
            return None
        parent = by_id[node_id].get("parent")
        if parent is None:
            depths[node_id] = 1
            return 1
        value = visit(parent, seen | {node_id})
        if value is None:
            return None
        depths[node_id] = value + 1
        return depths[node_id]

    for node_id in by_id:
        visit(node_id, set())
    return depths


def _has_edge_cycle(edges):
    graph = {}
    for edge in edges:
        graph.setdefault(edge["from"], []).append(edge["to"])
    visiting = set()
    done = set()

    def visit(node):
        if node in visiting:
            return True
        if node in done:
            return False
        visiting.add(node)
        for target in graph.get(node, ()):
            if visit(target):
                return True
        visiting.remove(node)
        done.add(node)
        return False

    return any(visit(node) for node in list(graph))


def checks(tree, contract_value=None, items=None, include_evidence=True,
           require_contract=True):
    """返回 (checks, findings)。items 为 None 时只检查结构。"""
    result = []
    findings = []

    def add(check_id, ok, detail, skip=False):
        status = "skip" if skip else ("pass" if ok else "fail")
        result.append(_check(check_id, status, detail))
        if status == "fail":
            findings.append("%s: %s" % (check_id, detail))

    if not isinstance(tree, dict):
        add("schema", False, "tree.json is not an object")
        return result, findings
    nodes = tree.get("nodes")
    edges = tree.get("edges")
    schema_ok = (
        type(tree.get("schema_version")) is int
        and tree.get("schema_version") == 1
        and isinstance(nodes, list)
        and bool(nodes)
        and all(
            isinstance(node, dict)
            and isinstance(node.get("id"), str)
            and bool(node.get("id").strip())
            for node in nodes
        )
        and isinstance(edges, list)
        and all(
            isinstance(edge, dict)
            and isinstance(edge.get("from"), str)
            and isinstance(edge.get("to"), str)
            for edge in edges
        )
    )
    add("schema", schema_ok, "schema/task/nodes/edges")
    if not schema_ok:
        return result, findings

    ids = [node.get("id") for node in nodes if isinstance(node, dict)]
    unique_ok = len(ids) == len(nodes) and len(set(ids)) == len(ids) and all(ids)
    add("node_ids", unique_ok, "node ids must be non-empty and unique")

    fields_ok = True
    fields_detail = "node fields valid"
    for node in nodes:
        if node.get("status") not in STATUSES:
            fields_ok = False
            fields_detail = "node %s status is invalid" % node.get("id")
            break
        if not isinstance(node.get("covers"), list) or not node.get("covers"):
            fields_ok = False
            fields_detail = "node %s covers must be a non-empty list" % node.get("id")
            break
        if not isinstance(node.get("evidence_ids"), list):
            fields_ok = False
            fields_detail = "node %s evidence_ids must be a list" % node.get("id")
            break
        if not isinstance(node.get("allowed_paths"), list) or not node.get("allowed_paths"):
            fields_ok = False
            fields_detail = "node %s allowed_paths must be a non-empty list" % node.get("id")
            break
        attempts = node.get("attempts", 0)
        if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 0:
            fields_ok = False
            fields_detail = "node %s attempts is invalid" % node.get("id")
            break
        parent = node.get("parent")
        if parent is not None and not isinstance(parent, str):
            fields_ok = False
            fields_detail = "node %s parent must be a string or null" % node.get("id")
            break
    add("node_fields", fields_ok, fields_detail)

    by_id = {node.get("id"): node for node in nodes if isinstance(node, dict)}
    parent_ok = True
    for node in nodes:
        parent = node.get("parent")
        if parent is not None and not isinstance(parent, str):
            parent_ok = False
            break
        if node.get("id") == parent or (parent is not None and parent not in by_id):
            parent_ok = False
            break
    add("parents", parent_ok, "parent must reference another node")

    if len(nodes) > MAX_NODES:
        # 先看总数，避免超长父子链在深度递归里触发 RecursionError。
        depths = {}
        max_depth = -1
    else:
        depths = _depth_map([node for node in nodes if isinstance(node, dict)])
        max_depth = max(depths.values()) if depths else 0
    children = {}
    for node in nodes:
        parent = node.get("parent")
        if parent is not None:
            children[parent] = children.get(parent, 0) + 1
    limits_ok = (
        parent_ok
        and all(depths.get(node_id) is not None for node_id in ids)
        and max_depth <= MAX_DEPTH
        and all(count <= MAX_CHILDREN for count in children.values())
        and len(nodes) <= MAX_NODES
    )
    add(
        "limits",
        limits_ok,
        "depth<=%d, children<=%d, nodes<=%d (actual depth=%d nodes=%d)"
        % (MAX_DEPTH, MAX_CHILDREN, MAX_NODES, max_depth, len(nodes)),
    )
    if len(nodes) > MAX_NODES:
        # 节点数已超限，跳过 O(n^2) 的兄弟重叠检查。
        return result, findings

    edge_ok = True
    seen_edges = set()
    for edge in edges:
        pair = (edge.get("from"), edge.get("to"))
        if pair[0] not in by_id or pair[1] not in by_id or pair[0] == pair[1] or pair in seen_edges:
            edge_ok = False
            break
        seen_edges.add(pair)
    if edge_ok:
        edge_ok = not _has_edge_cycle(edges)
    add("edges", edge_ok, "edges must reference nodes, be unique and acyclic")

    path_ok = True
    path_detail = "allowed_paths valid"
    for node in nodes:
        allowed = node.get("allowed_paths")
        if not isinstance(allowed, list) or not allowed:
            path_ok = False
            path_detail = "node %s allowed_paths must be a non-empty list" % node.get("id")
            break
        try:
            paths = [
                contract.check_path(item, "node %s" % node.get("id"))
                for item in allowed
            ]
        except (ValueError, TypeError) as exc:
            path_ok = False
            path_detail = str(exc)
            break
        if contract_value:
            contract_allowed = contract_value.get("allowed_paths")
            if not isinstance(contract_allowed, list) or not contract_allowed:
                path_ok = False
                path_detail = "contract allowed_paths missing or empty"
                break
            for item in paths:
                if not any(
                    scope.is_subset(item, allowed)
                    for allowed in contract_allowed
                ):
                    path_ok = False
                    path_detail = (
                        "node %s path not within contract allowed_paths: %s"
                        % (node.get("id"), item)
                    )
                    break
                if any(
                    scope.may_overlap(item, forbidden)
                    for forbidden in contract_value.get("forbidden_paths", [])
                ):
                    path_ok = False
                    path_detail = "node %s path overlaps forbidden: %s" % (
                        node.get("id"),
                        item,
                    )
                    break
        if not path_ok:
            break
    add("paths", path_ok, path_detail)

    disjoint_ok = True
    disjoint_detail = "node paths are pairwise disjoint"
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            left_paths = nodes[i].get("allowed_paths")
            right_paths = nodes[j].get("allowed_paths")
            if not isinstance(left_paths, list) or not isinstance(right_paths, list):
                continue
            for left in left_paths:
                for right in right_paths:
                    if scope.may_overlap(left, right):
                        disjoint_ok = False
                        disjoint_detail = "%s and %s overlap: %s / %s" % (
                            nodes[i].get("id"),
                            nodes[j].get("id"),
                            left,
                            right,
                        )
                        break
                if not disjoint_ok:
                    break
            if not disjoint_ok:
                break
        if not disjoint_ok:
            break
    add("disjoint", disjoint_ok, disjoint_detail)

    if contract_value is None:
        add(
            "coverage",
            False,
            "contract.json missing",
            skip=not require_contract,
        )
    else:
        acceptance = {
            item.get("id")
            for item in contract_value.get("acceptance", [])
            if isinstance(item, dict)
        }
        covered = set()
        coverage_ok = True
        coverage_detail = "all acceptance ids covered"
        for node in nodes:
            covers = node.get("covers")
            if not isinstance(covers, list):
                continue
            for cover in covers:
                if cover not in acceptance:
                    coverage_ok = False
                    coverage_detail = "unknown acceptance id: %s" % cover
                    break
                covered.add(cover)
            if not coverage_ok:
                break
        missing = sorted(acceptance - covered)
        if missing:
            coverage_ok = False
            coverage_detail = "uncovered acceptance ids: %s" % ", ".join(missing)
        add("coverage", coverage_ok, coverage_detail)

    if not include_evidence:
        add("done_evidence", True, "not checked at init", skip=True)
    elif items is None:
        add("done_evidence", False, "evidence not loaded")
    else:
        # audit/gate 阶段要求全部节点终态；init/dry-run 不进入这里。
        pending = [
            node.get("id") for node in nodes if node.get("status") not in ("done",)
        ]
        if pending:
            add(
                "done_evidence",
                False,
                "non-terminal nodes: %s" % ", ".join(str(x) for x in pending),
            )
        else:
            evidence_map = {
                item.get("id"): item for item in items if isinstance(item, dict)
            }
            done_ok = True
            done_detail = "done nodes have passing evidence"
            for node in nodes:
                ids = node.get("evidence_ids")
                if not isinstance(ids, list) or not ids:
                    done_ok = False
                    done_detail = "done node %s has no evidence" % node.get("id")
                    break
                bad = []
                for evidence_id in ids:
                    item = evidence_map.get(evidence_id)
                    if item is None:
                        bad.append("%s missing" % evidence_id)
                    elif item.get("outcome") != "pass":
                        bad.append("%s outcome=%s" % (evidence_id, item.get("outcome")))
                if bad:
                    done_ok = False
                    done_detail = "done node %s evidence invalid: %s" % (
                        node.get("id"),
                        ", ".join(bad),
                    )
                    break
            add("done_evidence", done_ok, done_detail)
    return result, findings


def _result(items):
    return "fail" if any(item["status"] == "fail" for item in items) else "pass"


def _active(root, session_id=None):
    mode = state.read_mode(root)
    if not is_active(
        mode,
        session_id or (mode or {}).get("session_id"),
        project_root=root,
    ):
        raise TreeError("spec-loop is not active in this project")
    return mode


def init(root, payload, dry_run=False, session_id=None):
    tree = normalize_payload(payload, None)
    contract_value = state.read_contract(root)
    items = state.read_evidence(root)
    if dry_run:
        result_checks, findings = checks(
            tree,
            contract_value,
            items,
            include_evidence=False,
            require_contract=False,
        )
        return {
            "dry_run": True,
            "tree": tree,
            "checks": result_checks,
            "result": _result(result_checks),
            "findings": findings,
        }

    mode = _active(root, session_id)
    if mode.get("kind") != "tree":
        raise TreeError("arm --kind tree first")
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise TreeError("state is busy; retry")
        mode = _active(root, session_id)
        if mode.get("kind") != "tree":
            raise TreeError("arm --kind tree first")
        tree["task_id"] = mode.get("task_id")
        contract_value = state.read_contract(root)
        if contract_value and contract_value.get("task_id") != mode.get("task_id"):
            raise TreeError("contract belongs to another task")
        result_checks, findings = checks(
            tree,
            contract_value,
            state.read_evidence(root),
            include_evidence=False,
            require_contract=False,
        )
        if _result(result_checks) != "pass":
            raise TreeError("tree init rejected: %s" % "; ".join(findings))
        state.store(root).write(state.TREE, tree)
        for name in (state.AUDIT, state.AUDIT_BINDING):
            try:
                (Path(state.state_dir(root)) / name).unlink()
            except OSError:
                pass
    return {
        "dry_run": False,
        "tree": tree,
        "checks": result_checks,
        "result": "pass",
        "findings": [],
        "path": state.store(root).path(state.TREE),
    }


def audit(root, session_id=None):
    _active(root, session_id)
    tree = state.read_json(root, state.TREE)
    if not tree:
        raise TreeError("tree.json not found; run tree init first")
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise TreeError("state is busy; retry")
        mode = _active(root, session_id)
        tree = state.read_json(root, state.TREE)
        if not tree:
            raise TreeError("tree.json not found; run tree init first")
        if tree.get("task_id") != mode.get("task_id"):
            raise TreeError("tree belongs to another task")
        contract_value = state.read_contract(root)
        try:
            result_checks, findings = checks(
                tree, contract_value, state.read_evidence(root), include_evidence=True
            )
        except Exception as exc:
            result_checks = [_check("schema", "fail", "tree checks crashed: %s" % exc)]
            findings = ["schema: tree checks crashed: %s" % exc]
        tree_sha = hashlib.sha256(
            state.canonical(tree).encode("utf-8")
        ).hexdigest()
        old_audit = state.read_json(root, state.AUDIT) or {}
        audit_value = {
            "schema_version": 1,
            "task_id": mode.get("task_id"),
            "tree_sha256": tree_sha,
            "checks_tree_sha256": tree_sha,
            "checks": result_checks,
            "result": _result(result_checks),
            "findings": findings,
            "updated_at": time.time(),
            "revision": int(old_audit.get("revision") or 0) + 1,
        }
        semantic = old_audit.get("semantic")
        if isinstance(semantic, dict):
            # 保留语义审计结论；树变了就标 stale，旧结论不得被静默清除。
            preserved = dict(semantic)
            if preserved.get("tree_sha256") != tree_sha:
                preserved["stale"] = True
            audit_value["semantic"] = preserved
        state.store(root).write(state.AUDIT, audit_value)
    return audit_value


def _attempts(node):
    try:
        return int((node or {}).get("attempts") or 0)
    except (TypeError, ValueError):
        return 0


def _finite_number(value):
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def lease_deadline(entry, node):
    """租约截止时间；None 表示无法证明有效，按已过期处理。"""
    entry = entry if isinstance(entry, dict) else {}
    node = node if isinstance(node, dict) else {}
    if "lease_expires_at" in node:
        # 显式租约字段一旦非法即过期，不回退 entry 或 claimed_at。
        return _finite_number(node.get("lease_expires_at"))
    if "lease_expires_at" in entry:
        return _finite_number(entry.get("lease_expires_at"))
    claimed = _finite_number(entry.get("claimed_at"))
    return None if claimed is None else claimed + LEASE_SECONDS


def _lease_expired(entry, node, now):
    deadline = lease_deadline(entry, node)
    return deadline is None or now > deadline


def live_workers(root):
    """返回仍持有有效租约的 running 节点 id；只读。"""
    value = state.read_json(root, state.TREE)
    if not isinstance(value, dict):
        return []
    nodes = {
        node.get("id"): node
        for node in value.get("nodes") or []
        if isinstance(node, dict) and node.get("id")
    }
    now = time.time()
    live = []
    for entry in value.get("dispatch_queue") or []:
        if not isinstance(entry, dict) or entry.get("status") != "running":
            continue
        node = nodes.get(entry.get("node_id"))
        if not node or node.get("status") != "running":
            continue
        deadline = lease_deadline(entry, node)
        if deadline is not None and now <= deadline:
            live.append(str(node.get("id")))
    return sorted(set(live))


def _purge_ownership(root, agents, nodes=None):
    if not agents and not nodes:
        return
    ownership = state.read_json(root, "ownership.json")
    if not isinstance(ownership, dict):
        return
    changed = False
    for agent in agents or []:
        if agent in ownership:
            del ownership[agent]
            changed = True
    for node_id in nodes or []:
        key = "node:%s" % node_id
        if key in ownership:
            del ownership[key]
            changed = True
    if changed:
        state.store(root).write("ownership.json", ownership)


def _reclaim_expired(tree, now):
    reclaimed = []
    nodes = {
        node.get("id"): node
        for node in (tree or {}).get("nodes") or []
        if isinstance(node, dict) and node.get("id")
    }
    queue = (tree or {}).get("dispatch_queue")
    if not isinstance(queue, list):
        queue = []
    active = set()
    for entry in queue:
        if not isinstance(entry, dict) or entry.get("status") != "running":
            continue
        node = nodes.get(entry.get("node_id"))
        if not node or node.get("status") != "running":
            continue
        active.add(node.get("id"))
        if not _lease_expired(entry, node, now):
            continue
        agent = entry.get("agent_id")
        reclaimed.append(
            {
                "node_id": node.get("id"),
                "agent_id": str(agent) if agent else None,
            }
        )
        node["status"] = "pending"
        node.pop("lease_expires_at", None)
        node["reclaims"] = int(node.get("reclaims") or 0) + 1
        if _attempts(node) >= MAX_ATTEMPTS:
            node["status"] = "blocked"
            node["blocked_reason"] = "attempts exhausted"
        entry["status"] = "pending"
        for key in ("agent_id", "claimed_at", "lease_expires_at", "finished_at"):
            entry.pop(key, None)
    # 损坏状态兜底：running 节点没有对应的 running entry。
    for node_id, node in nodes.items():
        if node.get("status") != "running" or node_id in active:
            continue
        if not _lease_expired(None, node, now):
            continue
        reclaimed.append({"node_id": node_id, "agent_id": None})
        node["status"] = "pending"
        node.pop("lease_expires_at", None)
        node["reclaims"] = int(node.get("reclaims") or 0) + 1
        if _attempts(node) >= MAX_ATTEMPTS:
            node["status"] = "blocked"
            node["blocked_reason"] = "attempts exhausted"
    return reclaimed


def refresh_lease(root, node_id, agent_id):
    """当前绑定的 worker 在租约仍有效时续租；过期租约不得复活。"""
    value = state.read_json(root, state.TREE)
    node = node_by_id(value, node_id)
    if not node or node.get("status") != "running":
        return False
    queue = value.get("dispatch_queue")
    entry = next(
        (
            item
            for item in queue or []
            if isinstance(item, dict)
            and item.get("node_id") == node_id
            and item.get("agent_id") == agent_id
            and item.get("status") == "running"
        ),
        None,
    )
    if not entry:
        return False
    now = time.time()
    # 与 reclaim/status/worker 共用同一判定：显式非法租约不得复活。
    deadline = lease_deadline(entry, node)
    if deadline is None or now > deadline:
        return False
    node["lease_expires_at"] = now + LEASE_SECONDS
    entry["lease_expires_at"] = node["lease_expires_at"]
    value["updated_at"] = now
    value["revision"] = int(value.get("revision") or 0) + 1
    state.store(root).write(state.TREE, value)
    return True


def attach_late_evidence(root, node_id, evidence_id, event_time):
    """终态节点在 claim 窗口内的迟到 edit 证据幂等回绑。"""
    if type(event_time) not in (int, float):
        return False
    try:
        if not math.isfinite(float(event_time)):
            return False
    except (OverflowError, ValueError):
        return False
    value = state.read_json(root, state.TREE)
    node = node_by_id(value, node_id)
    if not node or node.get("status") not in ("done", "blocked", "failed"):
        return False
    entry = next(
        (
            item
            for item in value.get("dispatch_queue") or []
            if isinstance(item, dict) and item.get("node_id") == node_id
        ),
        None,
    )
    if not entry:
        return False
    claimed_at = entry.get("claimed_at")
    finished_at = entry.get("finished_at")
    if type(claimed_at) not in (int, float) or type(finished_at) not in (
        int,
        float,
    ):
        return False
    if not (float(claimed_at) <= float(event_time) <= float(finished_at)):
        return False
    ids = node.get("evidence_ids")
    if not isinstance(ids, list):
        ids = []
    if evidence_id in ids:
        return False
    ids.append(str(evidence_id))
    node["evidence_ids"] = sorted(set(ids))
    value["updated_at"] = time.time()
    value["revision"] = int(value.get("revision") or 0) + 1
    state.store(root).write(state.TREE, value)
    return True


def status(root):
    mode = state.read_mode(root) or {}
    tree = state.read_json(root, state.TREE) or {}
    audit = state.read_json(root, state.AUDIT) or {}
    contract = state.read_contract(root) or {}
    nodes = tree.get("nodes") if isinstance(tree.get("nodes"), list) else []
    counts = {}
    for node in nodes:
        if isinstance(node, dict):
            status = node.get("status", "unknown")
            if not isinstance(status, str) or not status:
                status = "unknown"
            counts[status] = counts.get(status, 0) + 1
    tree_hash = None
    if tree:
        tree_hash = hashlib.sha256(state.canonical(tree).encode("utf-8")).hexdigest()
    checks_sha = audit.get("checks_tree_sha256") or audit.get("tree_sha256")
    semantic = audit.get("semantic") if isinstance(audit.get("semantic"), dict) else {}
    semantic_stale = semantic.get("stale") if semantic else None
    if semantic and tree_hash and semantic.get("tree_sha256") != tree_hash:
        semantic_stale = True
    if semantic and semantic.get("contract_hash") != contract.get("hash"):
        semantic_stale = True
    now = time.time()
    lease_expired = []
    attempts_exhausted = []
    for node in nodes:
        if not isinstance(node, dict):
            continue
        if node.get("status") == "running":
            entry = next(
                (
                    item
                    for item in tree.get("dispatch_queue") or []
                    if isinstance(item, dict)
                    and item.get("node_id") == node.get("id")
                ),
                None,
            )
            if _lease_expired(entry, node, now):
                lease_expired.append(node.get("id"))
        if (
            node.get("status") == "blocked"
            and node.get("blocked_reason") == "attempts exhausted"
        ) or (
            node.get("status") == "pending"
            and _attempts(node) >= MAX_ATTEMPTS
        ):
            attempts_exhausted.append(node.get("id"))
    return {
        "active": bool(
            mode
            and is_active(mode, mode.get("session_id"), project_root=root)
        ),
        "kind": mode.get("kind"),
        "task_id": mode.get("task_id"),
        "nodes": len(nodes),
        "status": counts,
        "audit_result": audit.get("result"),
        "audit_stale": bool(tree_hash and audit and checks_sha != tree_hash),
        "semantic_result": semantic.get("result"),
        "semantic_stale": semantic_stale,
        "semantic_tree_sha256": semantic.get("tree_sha256"),
        "semantic_contract_hash": semantic.get("contract_hash"),
        "semantic_required": mode.get("kind") == "tree",
        "blocked": dependency_blockers(tree),
        "lease_expired": sorted(str(item) for item in lease_expired),
        "attempts_exhausted": sorted(str(item) for item in attempts_exhausted),
    }


def node_by_id(tree, node_id):
    if not isinstance(tree, dict):
        return None
    for node in tree.get("nodes") or []:
        if isinstance(node, dict) and node.get("id") == node_id:
            return node
    return None


def binding_node(tree, agent_id):
    if not isinstance(tree, dict):
        return None
    for item in tree.get("dispatch_queue") or []:
        if isinstance(item, dict) and item.get("agent_id") == agent_id:
            return item.get("node_id")
    return None


def _edges(tree):
    """返回 edges 列表；缺键视为空；显式 null 或非列表返回 None（损坏）。"""
    if "edges" not in (tree or {}):
        return []
    value = tree.get("edges")
    if value is None:
        return None
    return value if isinstance(value, list) else None


def _edge_target(edge):
    """规范化边为 (target, source)；损坏时返回 None。"""
    if not isinstance(edge, dict):
        return None
    target = edge.get("to")
    source = edge.get("from")
    if not isinstance(target, str) or not target:
        return None
    if not isinstance(source, str) or not source:
        return None
    return target, source


def _dependencies_done(tree, node_id):
    """入边源节点必须全部 done 才可认领；损坏边 fail-closed。"""
    edges = _edges(tree)
    if edges is None:
        return False
    by_id = {
        item.get("id"): item
        for item in (tree or {}).get("nodes") or []
        if isinstance(item, dict)
    }
    for edge in edges:
        parsed = _edge_target(edge)
        if parsed is None:
            return False
        target, source_id = parsed
        if target not in by_id:
            return False
        source = by_id.get(source_id)
        if not source:
            return False
        if target != node_id:
            continue
        if source.get("status") != "done":
            return False
    return True


def dependency_blockers(tree):
    """列出因依赖未满足而无法认领的 pending 节点及阻塞源。"""
    edges = _edges(tree)
    invalid_edges = edges is None
    edge_list = edges if isinstance(edges, list) else []
    nodes = {
        item.get("id"): item
        for item in (tree or {}).get("nodes") or []
        if isinstance(item, dict)
    }
    blocked = []
    for node in nodes.values():
        if node.get("status") != "pending":
            continue
        waiting = []
        failed = []
        invalid = invalid_edges
        if invalid_edges:
            waiting.append("<invalid edges>")
        for edge in edge_list:
            parsed = _edge_target(edge)
            if parsed is None:
                waiting.append("<invalid edge>")
                invalid = True
                continue
            target, source_id = parsed
            if target not in nodes:
                waiting.append("<invalid edge>")
                invalid = True
                continue
            source = nodes.get(source_id)
            if not source:
                waiting.append("<invalid edge>")
                invalid = True
                continue
            if target != node.get("id"):
                continue
            status = source.get("status")
            if status != "done":
                waiting.append(source_id)
                if status in ("blocked", "failed"):
                    failed.append(source_id)
        if waiting:
            blocked.append(
                {
                    "id": node.get("id"),
                    "waiting_for": waiting,
                    "blocked_sources": failed,
                    "invalid": invalid,
                }
            )
    return sorted(blocked, key=lambda item: item.get("id") or "")


def first_pending(tree, agent_id=None):
    if agent_id:
        bound = binding_node(tree, agent_id)
        if bound:
            node = node_by_id(tree, bound)
            if not node:
                return None
            status = node.get("status")
            if status == "running":
                return node
            if status not in STATUSES:
                return None
            # 已绑定但非 running 时仍需通过依赖检查，避免损坏树绕过。
            if _dependencies_done(tree, node.get("id")):
                return node
            return None
    queue = tree.get("dispatch_queue") if isinstance(tree, dict) else []
    for item in queue or []:
        if (
            isinstance(item, dict)
            and item.get("status") == "pending"
            and item.get("node_id")
            and not item.get("agent_id")
        ):
            node = node_by_id(tree, item["node_id"])
            if (
                node
                and node.get("status") == "pending"
                and _attempts(node) < MAX_ATTEMPTS
                and _dependencies_done(tree, node.get("id"))
            ):
                return node
    for node in (tree or {}).get("nodes") or []:
        if (
            isinstance(node, dict)
            and node.get("status") == "pending"
            and _attempts(node) < MAX_ATTEMPTS
            and _dependencies_done(tree, node.get("id"))
        ):
            return node
    return None


def claim(root, agent_id):
    """SubagentStart 认领节点；调用方需持状态锁。"""
    value = state.read_json(root, state.TREE)
    if not value:
        return None
    now = time.time()
    reclaimed = _reclaim_expired(value, now)
    reclaimed_agents = [
        item["agent_id"] for item in reclaimed if item.get("agent_id")
    ]
    reclaimed_nodes = [
        item["node_id"] for item in reclaimed if item.get("node_id")
    ]
    capped = False
    for node in value.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        if (
            node.get("status") == "pending"
            and _attempts(node) >= MAX_ATTEMPTS
        ):
            node["status"] = "blocked"
            node["blocked_reason"] = "attempts exhausted"
            capped = True
    node = first_pending(value, agent_id)
    if not node:
        if reclaimed or capped:
            value["updated_at"] = now
            value["revision"] = int(value.get("revision") or 0) + 1
            state.store(root).write(state.TREE, value)
            _purge_ownership(root, reclaimed_agents)
        return None
    if (
        node.get("status") != "running"
        and _attempts(node) >= MAX_ATTEMPTS
    ):
        node["status"] = "blocked"
        node["blocked_reason"] = "attempts exhausted"
        value["updated_at"] = now
        value["revision"] = int(value.get("revision") or 0) + 1
        state.store(root).write(state.TREE, value)
        _purge_ownership(root, reclaimed_agents)
        return None
    node["status"] = "running"
    node.pop("blocked_reason", None)
    node["attempts"] = _attempts(node) + 1
    node["lease_expires_at"] = now + LEASE_SECONDS
    queue = value.get("dispatch_queue")
    if not isinstance(queue, list):
        queue = []
        value["dispatch_queue"] = queue
    entry = next(
        (item for item in queue if isinstance(item, dict) and item.get("node_id") == node["id"]),
        None,
    )
    if entry is None:
        entry = {"node_id": node["id"]}
        queue.append(entry)
    for item in queue:
        if isinstance(item, dict) and item.get("node_id") == node["id"]:
            item.pop("finished_at", None)
    entry.update(
        {
            "agent_id": agent_id,
            "status": "running",
            "claimed_at": now,
            "lease_expires_at": node["lease_expires_at"],
        }
    )
    value["updated_at"] = now
    value["revision"] = int(value.get("revision") or 0) + 1
    state.store(root).write(state.TREE, value)
    _purge_ownership(root, reclaimed_agents)
    return node


def finish(root, agent_id, status):
    """SubagentStop 落盘 worker 状态；调用方需持状态锁。"""
    value = state.read_json(root, state.TREE)
    if not value:
        return None
    node_id = binding_node(value, agent_id)
    node = node_by_id(value, node_id)
    if not node:
        return None
    node["status"] = status
    node.pop("lease_expires_at", None)
    # 同步派发队列终态，避免节点 done 后队列仍显示 running。
    queue = value.get("dispatch_queue")
    claimed_at = None
    if isinstance(queue, list):
        for entry in queue:
            if not isinstance(entry, dict) or entry.get("node_id") != node_id:
                continue
            if entry.get("agent_id") and entry.get("agent_id") != agent_id:
                continue
            if entry.get("agent_id") == agent_id and isinstance(
                entry.get("claimed_at"), (int, float)
            ):
                claimed_at = entry["claimed_at"]
            entry["status"] = status
            entry.pop("lease_expires_at", None)
            # 重复 SubagentStop 时保留首次完成时间。
            entry.setdefault("finished_at", time.time())
    # 只绑定本次认领之后的证据，避免返工节点复用旧 pass 证据。
    evidence_ids = []
    for item in state.read_evidence(root):
        if item.get("node_id") != node_id or not item.get("id"):
            continue
        timestamp = item.get("timestamp")
        if (
            claimed_at is not None
            and isinstance(timestamp, (int, float))
            and timestamp < claimed_at
        ):
            continue
        evidence_ids.append(item["id"])
    node["evidence_ids"] = sorted(set(evidence_ids))
    value["updated_at"] = time.time()
    value["revision"] = int(value.get("revision") or 0) + 1
    state.store(root).write(state.TREE, value)
    return node


def reclaim(root, session_id=None):
    """回收租约过期的 running 节点；调用方不需要持锁。"""
    mode = _active(root, session_id)
    if mode.get("kind") != "tree":
        raise TreeError("active task is not a tree task")
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise TreeError("state is busy; retry")
        mode = _active(root, session_id)
        value = state.read_json(root, state.TREE)
        if not value:
            raise TreeError("tree.json not found")
        if value.get("task_id") != mode.get("task_id"):
            raise TreeError("tree belongs to another task")
        now = time.time()
        entries = _reclaim_expired(value, now)
        nodes = sorted(
            {str(item["node_id"]) for item in entries if item.get("node_id")}
        )
        agents = sorted(
            {item["agent_id"] for item in entries if item.get("agent_id")}
        )
        if nodes:
            value["updated_at"] = now
            value["revision"] = int(value.get("revision") or 0) + 1
            state.store(root).write(state.TREE, value)
            _purge_ownership(root, agents, nodes)
        return {"reclaimed": nodes, "agents": agents, "count": len(nodes)}


def merge_audit(root, agent_id, result, message):
    """合并 tree-auditor 的 AUDIT 结果；调用方需持状态锁。"""
    value = state.read_json(root, state.TREE)
    if not value:
        return None
    audit = state.read_json(root, state.AUDIT)
    if not isinstance(audit, dict):
        audit = {}
    current = hashlib.sha256(state.canonical(value).encode("utf-8")).hexdigest()
    binding = state.read_json(root, state.AUDIT_BINDING)
    expected = None
    if (
        isinstance(binding, dict)
        and binding.get("agent_id") == agent_id
        and binding.get("tree_sha256")
    ):
        expected = binding["tree_sha256"]
    elif isinstance(audit.get("checks_tree_sha256"), str) and audit.get(
        "checks_tree_sha256"
    ):
        # 无 binding（如锁超时）时以确定性 checks 的树哈希作为审计基线。
        expected = audit["checks_tree_sha256"]
    elif isinstance(audit.get("tree_sha256"), str) and audit.get("tree_sha256"):
        # 旧状态没有 checks 字段时，用上次记录的哈希作为基线。
        expected = audit["tree_sha256"]
    tree_stale = expected is None or expected != current
    stale = tree_stale
    if tree_stale:
        result = "FAIL"
        message = "[no audit baseline or tree changed during audit] %s" % (
            message or "AUDIT"
        )
    audit["schema_version"] = 1
    audit["task_id"] = value.get("task_id")
    # 保留确定性检查对应的树哈希，语义审计只更新 tree_sha256/semantic。
    if (
        not audit.get("checks_tree_sha256")
        and isinstance(audit.get("tree_sha256"), str)
        and audit["tree_sha256"]
    ):
        audit["checks_tree_sha256"] = audit["tree_sha256"]
    audit["tree_sha256"] = expected
    contract_value = state.read_contract(root)
    current_contract_hash = (
        contract_value.get("hash") if isinstance(contract_value, dict) else None
    )
    binding_contract_hash = None
    if (
        isinstance(binding, dict)
        and binding.get("agent_id") == agent_id
        and binding.get("tree_sha256")
    ):
        binding_contract_hash = binding.get("contract_hash")
    contract_problem = None
    if not isinstance(binding_contract_hash, str) or not binding_contract_hash:
        contract_problem = "no contract baseline"
    elif binding_contract_hash != current_contract_hash:
        contract_problem = "contract changed during audit"
    if contract_problem:
        stale = True
        result = "FAIL"
        if tree_stale:
            message = "%s [%s]" % (message, contract_problem)
        else:
            message = "[%s] %s" % (contract_problem, message or "AUDIT")
    semantic_contract_hash = (
        binding_contract_hash
        if isinstance(binding_contract_hash, str) and binding_contract_hash
        else None
    )
    audit["semantic"] = {
        "agent_id": agent_id,
        "contract_hash": semantic_contract_hash,
        "result": result,
        "message": str(message or "")[:400],
        "tree_sha256": expected,
        "stale": stale,
        "updated_at": time.time(),
    }
    if not isinstance(audit.get("checks"), list):
        audit["checks"] = []
    if not isinstance(audit.get("findings"), list):
        audit["findings"] = []
    deterministic_fail = any(
        item.get("status") == "fail" for item in audit.get("checks") or []
    )

    def add_finding(text):
        if text not in audit["findings"]:
            audit["findings"].append(text)

    if result == "FAIL":
        audit["result"] = "fail"
        add_finding("tree-auditor: %s" % str(message or "AUDIT: FAIL")[:300])
    elif deterministic_fail:
        audit["result"] = "fail"
        add_finding(
            "tree-auditor: deterministic checks failed; semantic PASS is not sufficient"
        )
    else:
        audit["result"] = "pass"
    audit["updated_at"] = time.time()
    audit["revision"] = int(audit.get("revision") or 0) + 1
    state.store(root).write(state.AUDIT, audit)
    return audit


def close(root, session_id=None):
    mode = _active(root, session_id)
    if mode.get("kind") != "tree":
        raise TreeError("active task is not a tree task")
    if not state.read_json(root, state.TREE):
        raise TreeError("tree.json not found")
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise TreeError("state is busy; retry")
        mode = _active(root, session_id)
        if mode.get("kind") != "tree":
            raise TreeError("active task is not a tree task")
        tree = state.read_json(root, state.TREE)
        if not tree:
            raise TreeError("tree.json not found")
        if tree.get("task_id") != mode.get("task_id"):
            raise TreeError("tree belongs to another task")
        # 已持有 state lock，必须走 gate 的 locked 入口，避免重复加锁。
        from . import gate as gate_mod

        try:
            gate_value = gate_mod.run(root, session_id=session_id, locked=True)
        except Exception as exc:
            raise TreeError("tree close blocked by gate: %s" % exc)
        if (
            gate_value.get("kind") != "tree"
            or gate_value.get("task_id") != mode.get("task_id")
            or gate_value.get("result") != "pass"
        ):
            raise TreeError(
                "tree close blocked by gate: %s"
                % (
                    gate_value.get("reason")
                    or gate_value.get("result")
                    or "gate not passed"
                )
            )
        task_id = state.safe_task_id(mode.get("task_id"))
        archive = Path(state.state_dir(root)) / "archive" / task_id / "tree-close"
        if archive.exists():
            archive = archive.with_name("tree-close-%d" % int(time.time()))
        archive.mkdir(parents=True, exist_ok=True)
        # 先复制全部快照，成功后再删除原文件；任一步失败都保持原状态可重试。
        gate_source = Path(state.state_dir(root)) / state.GATE
        if gate_source.is_file():
            shutil.copy2(str(gate_source), str(archive / state.GATE))
        sources = {}
        for name in (state.TREE, state.AUDIT, state.AUDIT_BINDING):
            source = Path(state.state_dir(root)) / name
            if source.exists():
                shutil.copy2(str(source), str(archive / name))
                sources[name] = source
        deleted = []
        try:
            for source in sources.values():
                source.unlink()
                deleted.append(source)
            mode["kind"] = "change"
            state.write_mode(root, mode)
        except OSError as exc:
            # 删除或状态切换失败时从归档副本恢复已删文件，保持原状态可重试。
            restore_errors = []
            for source in deleted:
                try:
                    shutil.copy2(str(archive / source.name), str(source))
                except OSError as restore_exc:
                    restore_errors.append("%s: %s" % (source.name, restore_exc))
            if restore_errors:
                raise OSError(
                    "close failed and restore incomplete (%s); restore from %s"
                    % ("; ".join(restore_errors), archive)
                ) from exc
            raise
    return {
        "closed": True,
        "kind": "change",
        "archived": str(archive),
        "gate_result": "pass",
    }
