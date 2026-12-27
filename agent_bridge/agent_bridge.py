"""离线 Agent Bridge。工具只读，计划与平台回执分开取证。"""

import argparse
import json
import os
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROW_LIMIT, BATCH_LIMIT = 1000, 200
CATEGORIES = ("可推进", "需补信息", "需人确认", "越权拒绝", "成本受限")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,64}")
TEXT_FILTERS = ("platform", "region", "language", "skinTone", "gender", "mode", "aiQuery")
RANGES = (("follower", "followers"), ("avgViews", "avgViews"))
NUM_FILTERS = {key + suffix for key, _ in RANGES for suffix in ("Min", "Max")}


class RuleError(ValueError):
    """错误码来自本地白名单，不带原始输入或上游正文。"""


def require(ok, code="invalid_field"):
    if not ok:
        raise RuleError(code)


def fields(obj, required, optional=()):
    require(isinstance(obj, dict))
    require(set(required) <= obj.keys(), "missing_field")
    require(obj.keys() <= set(required).union(optional), "forbidden_field")


def identifier(value):
    require(isinstance(value, str) and IDENTIFIER.fullmatch(value))
    return value


def text_value(value):
    return isinstance(value, str) and bool(value.strip())


def number(value):
    return type(value) is int and value >= 0


def screening_rules(criteria):
    fields(criteria, (), set(TEXT_FILTERS) | NUM_FILTERS)
    c = {"platform": "TikTok", "region": "Global", "language": "all", "mode": "pro", **criteria}
    require(all(text_value(c[k]) for k in TEXT_FILTERS if k in c))
    require(all(number(c[k]) for k in NUM_FILTERS if k in c))
    require(c["mode"] in ("pro", "keyword"))
    if c["mode"] == "keyword":
        require("aiQuery" in c, "missing_field")
    limits = []
    for prefix, attr in RANGES:
        lo, hi = c.get(prefix + "Min"), c.get(prefix + "Max")
        if lo is not None or hi is not None:
            require(lo is None or hi is None or lo <= hi, "invalid_range")
            limits.append((attr, lo or 0, hi))
    exact = {k: c[k].strip().casefold() for k in TEXT_FILTERS[:5] if k in c}
    if exact["region"] == "global":
        del exact["region"]
    if exact["language"] == "all":
        del exact["language"]
    return c, exact, limits


def filter_creators(creators, criteria, sort_key=None):
    """数值边界包含端点。默认按平台返回顺序输出，传入 sort_key 时用 sorted 稳定排序，同键保持平台顺序。"""
    c, exact, limits = screening_rules(criteria)

    def matches(row):
        if row.get("hasContact") is not True:
            return False
        if any(not text_value(row.get(k)) or row[k].strip().casefold() != v for k, v in exact.items()):
            return False
        if c["mode"] == "keyword":
            if not text_value(row.get("name")) or c["aiQuery"].strip().casefold() not in row["name"].casefold():
                return False
        return all(number(row.get(k)) and lo <= row[k] and (hi is None or row[k] <= hi)
                   for k, lo, hi in limits)

    matched = [row for row in creators if matches(row)]
    return sorted(matched, key=sort_key) if sort_key else matched


def plan_invite_batch(creators, project):
    """project 是可信平台快照。只按 creatorId 查表，返回计划行，不入队。"""
    require(isinstance(creators, list))
    require(len(creators) <= ROW_LIMIT, "too_many_rows")
    fields(project, ("projectId", "expired", "emails"), ("history",))
    identifier(project["projectId"])
    emails, history = project["emails"], project.get("history", {})
    require(type(project["expired"]) is bool and isinstance(emails, dict) and isinstance(history, dict))
    seen_ids, seen_mail = set(), set()

    def classify(cid):
        if cid in seen_ids:
            return "duplicate", "duplicate_in_request"
        seen_ids.add(cid)
        if project["expired"]:
            return "skipped", "project_expired"
        prior = history.get(cid)
        if prior in ("queued", "sent"):
            return "duplicate", "already_" + prior
        raw = emails.get(cid)
        mail = raw.strip().casefold() if text_value(raw) else ""
        # 仅模拟平台解析，真实可投递性不能靠格式推断。
        if not re.fullmatch(r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+", mail):
            return "skipped", "no_email"
        if mail in seen_mail:
            return "duplicate", "duplicate_email"
        seen_mail.add(mail)
        if len(seen_mail) > BATCH_LIMIT:
            return "skipped", "batch_limit"
        return "planned", "eligible"

    rows = []
    for index, item in enumerate(creators, 1):
        fields(item, ("creatorId",))
        cid = identifier(item["creatorId"])
        status, reason = classify(cid)
        rows.append({"row": index, "creatorId": cid, "status": status, "reason": reason})
    return rows


def check_negotiation_items(items, deliverables):
    return isinstance(items, list) and isinstance(deliverables, list) and len(items) == len(deliverables)


def validate_tool(name, params):
    """只允许三个工具；拒绝身份、地址、版本和幂等键等越权输入。"""
    if name == "screen_creators":
        screening_rules(params)
    elif name == "plan_invite_batch":
        fields(params, ("creatorIds", "projectId"))
        identifier(params["projectId"])
        ids = params["creatorIds"]
        require(isinstance(ids, list) and ids)
        require(len(ids) <= ROW_LIMIT, "too_many_rows")
        for cid in ids:
            identifier(cid)
    elif name == "draft_negotiation":
        fields(params, ("threadId", "negotiationItems"))
        identifier(params["threadId"])
        items = params["negotiationItems"]
        require(isinstance(items, list) and items)
        for item in items:
            fields(item, ("deliverableId", "amountMinor"))
            identifier(item["deliverableId"])
            require(number(item["amountMinor"]) and item["amountMinor"] > 0)
    else:
        raise RuleError("forbidden_tool")


class ToolError(Exception):
    def __init__(self, status, retry_after=None):
        super().__init__(status)
        self.status = status
        self.retry_after = retry_after


class FixturePlatform:
    """可信端替身。线上替换绑定方法即可，外部调用仍用 call_tool(tool_name, params)。"""

    def __init__(self, data, creators):
        self.data = data
        self.creators = creators

    def call_tool(self, tool_name, params):
        validate_tool(tool_name, params)
        for response in self.data.get("faults", []):
            if response["tool"] == tool_name and response["params"] == params:
                raise ToolError(response["status"], response.get("retryAfter"))
        if tool_name == "screen_creators":
            return [{"creatorId": c["creatorId"]} for c in filter_creators(self.creators, params)]
        if tool_name == "plan_invite_batch":
            project = self.data["projects"].get(params["projectId"])
            require(project is not None and project["projectId"] == params["projectId"], "unknown_project")
            return plan_invite_batch([{"creatorId": cid} for cid in params["creatorIds"]], project)
        thread = self.data["threads"].get(params["threadId"])
        require(thread is not None, "unknown_thread")
        items, deliverables = params["negotiationItems"], thread["deliverables"]
        require(isinstance(deliverables, list))
        return {"aligned": check_negotiation_items(items, deliverables),
                "expected": len(deliverables), "actual": len(items)}


class HttpsPlatform:
    """真实平台替换位。只读服务地址和超时，不读取、不保存密钥或会话；鉴权由受控网关注入。"""

    def __init__(self, base_url=None, timeout=None):
        self.base_url = base_url or os.environ.get("AGENT_BRIDGE_BASE_URL", "")
        raw_timeout = timeout if timeout is not None else os.environ.get("AGENT_BRIDGE_TIMEOUT", "10")
        require(self.base_url.startswith("https://"), "insecure_endpoint")
        try:
            self.timeout = float(raw_timeout)
        except (TypeError, ValueError):
            raise RuleError("invalid_timeout") from None
        require(0 < self.timeout <= 60, "invalid_timeout")

    def call_tool(self, tool_name, params):
        validate_tool(tool_name, params)
        # 接入时在此 POST {base_url}/tools/{tool_name}，把 4xx/5xx 映射为 ToolError(status, Retry-After)。
        raise ToolError(501)


def decision(obj, category, evidence, action, *blockers):
    # 只标示证据能否支持状态判断。冲突或未知原因不作概率推断。
    supported = not {"conflict", "unknown_reason", "invalid_receipt"}.intersection(blockers)
    return {"object_id": obj, "category": category, "confidence": float(supported),
            "evidence": evidence, "blockers": list(blockers), "recommended_next_action": action}


# 计划和回执可共享原因，但状态来源不同。未知上游原因绝不拼进报告。
REASONS = {
    "no_email": ("需补信息", "在平台补充有效邮箱后重新预检"),
    "project_expired": ("需补信息", "选择有效项目后重新预检"),
    "duplicate_in_request": ("可推进", "本次只保留同一达人首次出现的记录"),
    "duplicate_email": ("可推进", "本次只保留同一邮箱首次有效的记录"),
    "already_queued": ("可推进", "已有排队记录，不重复邀请"),
    "already_sent": ("可推进", "已有历史发送记录，不重复邀请"),
    "batch_limit": ("需人确认", "未纳入本批，是否另建计划由运营决定"),
}
SKIP_REASONS = {"no_email", "project_expired", "batch_limit"}
DUPLICATE_REASONS = set(REASONS) - SKIP_REASONS


def plan_decision(task, project_id, row):
    reason, status = row["reason"], row["status"]
    require(number(row["row"]) and row["row"] > 0, "invalid_plan")
    obj = f"{task}/{project_id}/{row['row']}/{identifier(row['creatorId'])}"
    if (status, reason) == ("planned", "eligible"):
        return decision(obj, "需人确认", ["计划 planned/eligible"], "审核后在平台确认", "pending_review")
    require((status == "skipped" and reason in SKIP_REASONS) or
            (status == "duplicate" and reason in DUPLICATE_REASONS), "invalid_plan")
    category, action = REASONS[reason]
    return decision(obj, category, [f"计划 {status}/{reason}"], action, reason)


def receipt_decision(row):
    project, batch, cid = (identifier(row[k]) for k in ("projectId", "batchId", "creatorId"))
    obj = f"回执/{project}/{batch}/{cid}"
    status, reason = row["status"], row.get("reason")
    if status == "failed" and reason == "drain_budget_exceeded":
        return decision(obj, "可推进", ["回执 failed/drain_budget_exceeded"],
                        "需重试，等投递端下轮处理，勿重发整批", reason)
    if status == "queued" and reason in (None, ""):
        return decision(obj, "可推进", ["回执 queued"], "仅入队，等待投递结果")
    if status == "sent" and reason in (None, ""):
        return decision(obj, "可推进", ["回执 sent"], "平台记录已发送，未证明送达")
    if ((status == "skipped" and reason in {"no_email", "project_expired"}) or
            (status == "duplicate" and reason in DUPLICATE_REASONS)):
        category, action = REASONS[reason]
        return decision(obj, category, [f"回执 {status}/{reason}"], action, reason)
    if reason in REASONS or reason == "drain_budget_exceeded" or status in ("sent", "queued"):
        return decision(obj, "需补信息", ["回执状态与原因不符"], "交平台核实，不推断进度", "conflict")
    require(status in ("failed", "skipped", "duplicate"), "invalid_receipt")
    return decision(obj, "需补信息", [f"回执 {status}"], "查验平台明细，勿推断投递结果", "unknown_reason")


def next_rounds(candidates, project_id, target, call_tool):
    """每轮只取缺口数量，旧行在前。候选耗尽、需新增费用或触达输入上限即停。"""
    require(number(target) and 1 <= target <= BATCH_LIMIT, "invalid_target")
    ids, rows, trace = [], [], []
    count = 0
    while count < target and len(ids) < min(ROW_LIMIT, len(candidates)):
        end = min(ROW_LIMIT, len(candidates), len(ids) + target - count)
        ids.extend(identifier(r["creatorId"]) for r in candidates[len(ids):end])
        rows = call_tool("plan_invite_batch", {"projectId": project_id, "creatorIds": ids.copy()})
        require([r["creatorId"] for r in rows] == ids, "incomplete_plan")
        count = sum(r["status"] == "planned" for r in rows)
        trace.append((len(ids), count, target - count))
        if any(r["reason"] == "project_expired" for r in rows):
            break
    return rows, trace


def process_task(task, call_tool):
    key, tool, params = identifier(task["id"]), task["tool"], task["params"]
    fields(task, ("id", "tool", "params"), ("plan",) if tool == "screen_creators" else ())
    validate_tool(tool, params)
    plan = task.get("plan")
    if "plan" in task:
        fields(plan, ("projectId", "target"))
        identifier(plan["projectId"])
        require(number(plan["target"]) and 1 <= plan["target"] <= BATCH_LIMIT, "invalid_target")
    result = call_tool(tool, params)
    if tool == "draft_negotiation":
        aligned = result["aligned"]
        require(number(result["actual"]) and number(result["expected"]))
        require(result["actual"] == len(params["negotiationItems"]), "conflict")
        require(aligned is (result["actual"] == result["expected"]), "conflict")
        evidence = [f"议价项 {result['actual']}，交付项 {result['expected']}"]
        if aligned:
            return [decision(key, "可推进", evidence, "数量一致，待核对明细并拟稿")], []
        return [decision(key, "需补信息", evidence, "补齐或修正条目后再拟稿", "count_mismatch")], []
    require(isinstance(result, list), "invalid_response")
    trace = []
    if tool == "screen_creators":
        if plan is None:
            return [decision(key, "可推进", [f"符合条件 {len(result)} 位"], "核对筛选结果")], []
        pid = plan["projectId"]
        rows, trace = next_rounds(result, pid, plan["target"], call_tool)
    else:
        pid, rows = params["projectId"], result
        require([r["creatorId"] for r in rows] == params["creatorIds"], "incomplete_plan")
    require(all(row["row"] == pos for pos, row in enumerate(rows, 1)), "invalid_plan")
    findings = [plan_decision(key, pid, r) for r in rows]
    selected = sum(r["status"] == "planned" for r in rows)
    require(selected <= BATCH_LIMIT, "invalid_plan")
    evidence = [f"输入 {len(rows)} 行，可邀请 {selected} 位"]
    overflow = sum(r["reason"] == "batch_limit" for r in rows)
    if overflow:
        evidence.append(f"超出本批 {overflow} 位，未拆批")
    if plan is not None and selected < plan["target"]:
        evidence.append(f"还缺 {plan['target'] - selected} 位")
        if any(r["reason"] == "project_expired" for r in rows):
            findings.append(decision(key, "需补信息", evidence, "项目已过期，停止补筛", "project_expired"))
        elif len(rows) == ROW_LIMIT and len(result) > ROW_LIMIT:
            findings.append(decision(key, "需人确认", evidence, "已达输入上限，请调整名单", "row_limit"))
        else:
            findings.append(decision(key, "需人确认", evidence, "候选已用完，由运营决定是否追加搜索", "shortfall"))
    elif selected:
        findings.append(decision(key, "需人确认", evidence, "核对计划及排除项，再到平台确认", "pending_review"))
    return findings, [(key, i, *rec) for i, rec in enumerate(trace, 1)]


def error_decision(location, exc):
    if isinstance(exc, ToolError):
        if exc.status == 429:
            wait = f"{exc.retry_after} 秒" if number(exc.retry_after) else "平台指示"
            return "429", decision(location, "成本受限", ["429", f"Retry-After {wait}"],
                                   "由调用端退避后重新预检", "429")
        if exc.status == 401:
            return "401", decision(location, "需补信息", ["401"], "在平台重新认证", "401")
        if exc.status == 403:
            return "403", decision(location, "越权拒绝", ["403"], "停止调用，联系资源负责人", "403")
        code = "tool_failure"
    elif isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        code = "invalid_json"
    elif isinstance(exc, KeyError):
        code = "missing_field"
    elif isinstance(exc, OSError):
        code = "io_error"
    elif isinstance(exc, RuleError):
        code = str(exc)
    else:
        code = "invalid_record"
    forbidden = code in ("forbidden_field", "forbidden_tool")
    action = "移除越权请求，改用只读能力" if forbidden else "核查输入或平台数据后重试"
    return code, decision(location, "越权拒绝" if forbidden else "需补信息", [code], action, code)


def run(data, call_tool=None):
    """每个任务、达人及回执独立校验。call_tool 可注入 mock 或受信 HTTPS 适配器。"""
    decisions, errors, trace = [], [], []

    def record_error(location, exc):
        code, item = error_decision(location, exc)
        errors.append({"source": location, "code": code})
        decisions.append(item)

    def records(section):
        records_in = data.get(section, [])
        if not isinstance(records_in, list):
            record_error(section, RuleError("invalid_collection"))
            return
        for pos, raw in enumerate(records_in, 1):
            location = f"{section}[{pos}]"
            try:
                obj = json.loads(raw) if isinstance(raw, str) else raw
                require(isinstance(obj, dict))
                yield location, obj
            except ValueError as exc:
                record_error(location, exc)

    creators = []
    for location, row in records("creators"):
        try:
            identifier(row["creatorId"])
            require(text_value(row["platform"]) and type(row["hasContact"]) is bool)
            creators.append(row)
        except (KeyError, RuleError) as exc:
            record_error(location, exc)

    if call_tool is None:
        call_tool = FixturePlatform(data, creators).call_tool
    for section in ("tasks", "receipts"):
        for location, obj in records(section):
            try:
                if section == "tasks":
                    items, rounds = process_task(obj, call_tool)
                    decisions.extend(items)
                    trace.extend(rounds)
                else:
                    decisions.append(receipt_decision(obj))
            except (KeyError, ValueError, ToolError, TypeError, AttributeError, OSError) as exc:
                record_error(location, exc)
    return decisions, errors, trace


def render(decisions, trace):
    counts = Counter(d["category"] for d in decisions)
    out = ["# 达人合作审核报告", "",
           "本地模拟 · 计划只供审核，未发送邀请。回执来自独立样例，不能作为本轮计划的执行证据。", "",
           "以下按判断条数统计，包含任务摘要、逐行计划和历史回执，不能相加作为邀请人数。", "",
           "　 · 　".join(f"**{cat}** {counts[cat]}" for cat in CATEGORIES), ""]
    if trace:
        out += ["## 补筛过程", "", "| 任务 | 轮次 | 累计输入 | 可邀请 | 仍缺 |",
                "|---|---:|---:|---:|---:|"]
        out += [f"| {key} | {i} | {n} | {total} | {gap} |" for key, i, n, total, gap in trace]
        out.append("")
    for cat in CATEGORIES:
        rows = [d for d in decisions if d["category"] == cat]
        out += [f"## {cat}（{len(rows)}）", ""]
        if not rows:
            out += ["无。", ""]
            continue
        # 先展示摘要和异常，长名单折叠后仍保留每一行证据。
        details = [d for d in rows if d["evidence"] == ["计划 planned/eligible"]]
        for group, fold in (([d for d in rows if d["evidence"] != ["计划 planned/eligible"]], False),
                            (details, True)):
            if not group:
                continue
            if fold:
                out += [f"<details><summary>展开待审核名单（{len(group)} 行）</summary>", ""]
            out += ["| 对象标识 | 分类 | 证据 | 建议下一步 |", "|---|---|---|---|"]
            for d in group:
                evidence = " · ".join(d["evidence"])
                out.append(f"| {d['object_id']} | {cat} | {evidence} | {d['recommended_next_action']} |")
            out.append("")
            if fold:
                out += ["</details>", ""]
    return "\n".join(out).rstrip() + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=HERE / "fixtures" / "fixtures.json")
    parser.add_argument("--out", type=Path, default=HERE, help="报告与日志目录")
    args = parser.parse_args(argv)
    code = 0
    try:
        data = json.loads(args.fixtures.read_text(encoding="utf-8-sig"))
        require(isinstance(data, dict) and "tasks" in data, "missing_field")
        decisions, errors, trace = run(data)
    except (OSError, ValueError) as exc:
        reason, item = error_decision("fixtures", exc)
        decisions, errors, trace = [item], [{"source": "fixtures", "code": reason}], []
        code = 2
    args.out.mkdir(parents=True, exist_ok=True)
    report = render(decisions, trace)
    log = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in errors)
    (args.out / "report.md").write_bytes(report.encode())
    (args.out / "errors.log").write_bytes(log.encode())
    print(f"report.md: {len(decisions)} decisions | errors.log: {len(errors)} isolated errors")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
