"""筛选、邀请计划与议价校验的离线回归测试。"""

import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import agent_bridge as bridge
from agent_bridge import check_negotiation_items, filter_creators, plan_invite_batch


def creator(cid, **overrides):
    return {
        "creatorId": cid, "name": "Sunny Beauty", "platform": "TikTok",
        "region": "US", "language": "en", "skinTone": "medium", "gender": "female",
        "followers": 100, "avgViews": 50, "hasContact": True, **overrides,
    }


def invitation_data(emails):
    """请求只包含达人标识，邮箱映射只放在模拟平台的可信数据中。"""
    mapping = {f"c{i}": email for i, email in enumerate(emails, start=1)}
    rows = [{"creatorId": cid} for cid in mapping]
    project = {"projectId": "p1", "expired": False, "emails": mapping, "history": {}}
    return rows, project


class ScreeningTests(unittest.TestCase):
    def test_defaults_preserve_order_and_require_boolean_true(self):
        rows = [creator("z"), creator("a", region="FR", language="fr"),
                creator("b", platform="YouTube")]
        rows.extend(creator(f"x{i}", hasContact=value)
                    for i, value in enumerate([False, None, 1, "true"]))
        original = deepcopy(rows)
        self.assertEqual(filter_creators(rows, {}), original[:2])
        self.assertEqual(rows, original)

    def test_numeric_bounds_are_inclusive_and_combined(self):
        rows = [creator("low"), creator("high", followers=200, avgViews=80),
                creator("a", followers=99), creator("b", followers=201),
                creator("c", avgViews=49), creator("d", avgViews=81)]
        criteria = {"followerMin": 100, "followerMax": 200,
                    "avgViewsMin": 50, "avgViewsMax": 80}
        self.assertEqual(filter_creators(rows, criteria), rows[:2])

    def test_keyword_matches_name_and_respects_other_filters(self):
        rows = [creator("a"), creator("b", name="Sunny Travel"), creator("c", region="UK"),
                creator("d", language="fr"), creator("e", skinTone="light"),
                creator("f", gender="male")]
        criteria = {"mode": "keyword", "aiQuery": "BEAUTY", "region": "US",
                    "language": "en", "skinTone": "medium", "gender": "female"}
        self.assertEqual(filter_creators(rows, criteria), rows[:1])

    def test_reject_invalid_criteria(self):
        for criteria in ({"followerMin": 2, "followerMax": 1}, {"mode": "keyword"},
                         {"avgViewsMin": -1}, {"balance": 999}):
            with self.subTest(criteria=criteria), self.assertRaises(ValueError):
                filter_creators([creator("a")], criteria)

    def test_optional_sort_is_stable(self):
        rows = [creator("a", followers=300), creator("b", followers=500),
                creator("c", followers=300), creator("d", followers=500)]
        result = filter_creators(rows, {}, sort_key=lambda r: -r["followers"])
        self.assertEqual([r["creatorId"] for r in result], ["b", "d", "a", "c"])
        self.assertEqual(filter_creators(rows, {}), rows)


class InvitationTests(unittest.TestCase):
    def test_id_and_email_duplicates_are_distinct_and_private(self):
        rows, project = invitation_data(["a@example.com", " A@EXAMPLE.COM ", "", "b@example.com"])
        rows.insert(1, rows[0].copy())
        original = deepcopy((rows, project))
        result = plan_invite_batch(rows, project)
        self.assertEqual((rows, project), original)
        self.assertEqual([r["creatorId"] for r in result], ["c1", "c1", "c2", "c3", "c4"])
        self.assertEqual([(r["status"], r["reason"]) for r in result], [
            ("planned", "eligible"), ("duplicate", "duplicate_in_request"),
            ("duplicate", "duplicate_email"), ("skipped", "no_email"),
            ("planned", "eligible"),
        ])
        self.assertNotIn("@", repr(result))

    def test_untrusted_recipient_rejects_request(self):
        rows, project = invitation_data(["a@example.com", "b@example.com"])
        rows[1]["email"] = "override@example.com"
        with self.assertRaises(ValueError):
            plan_invite_batch(rows, project)

    def test_expired_project(self):
        rows, project = invitation_data(["a@example.com"])
        project["expired"] = True
        row, = plan_invite_batch(rows, project)
        self.assertEqual((row["status"], row["reason"]), ("skipped", "project_expired"))

    def test_project_history_prevents_repeated_invitations(self):
        rows, project = invitation_data(["a@example.com", "b@example.com"])
        project["history"] = {"c1": "queued", "c2": "sent"}
        result = plan_invite_batch(rows, project)
        self.assertEqual([(r["status"], r["reason"]) for r in result],
                         [("duplicate", "already_queued"), ("duplicate", "already_sent")])

    def test_limit_counts_unique_valid_emails_not_input_rows(self):
        emails = [f"user{i}@example.com" for i in range(201)]
        rows, project = invitation_data([emails[0], *emails])
        result = plan_invite_batch(rows[:201], project)
        self.assertEqual(sum(r["status"] == "planned" for r in result), 200)
        self.assertEqual(result[1]["reason"], "duplicate_email")
        self.assertEqual(result[-1]["status"], "planned")
        expanded = plan_invite_batch(rows, project)
        self.assertEqual(expanded[:-1], result)
        self.assertEqual((expanded[-1]["status"], expanded[-1]["reason"]),
                         ("skipped", "batch_limit"))

    def test_input_limit_checked_before_deduplication(self):
        rows, project = invitation_data([f"user{i % 85}@example.com" for i in range(1001)])
        result = plan_invite_batch(rows[:1000], project)
        self.assertEqual(len(result), 1000)
        self.assertEqual(sum(r["status"] == "planned" for r in result), 85)
        with self.assertRaises(ValueError):
            plan_invite_batch(rows, project)

    def test_three_rounds_recheck_all_prior_addresses(self):
        """每轮使用不同达人 ID，验证跨轮同邮箱不会虚增人数。"""
        unique = [f"user{i}@example.com" for i in range(100)]
        first = unique[:85] + [""] * 8 + unique[:7]
        second = unique[7:10] + unique[85:97]
        rows, project = invitation_data(first + second + unique[97:])
        previous = []
        for size, eligible, duplicates in [(100, 85, 7), (115, 97, 10), (118, 100, 10)]:
            with self.subTest(size=size):
                result = plan_invite_batch(rows[:size], project)
                self.assertEqual(result[:len(previous)], previous)
                self.assertEqual(Counter(r["reason"] for r in result), {
                    "eligible": eligible, "no_email": 8, "duplicate_email": duplicates,
                })
                self.assertEqual(sum(r["status"] == "planned" for r in result), eligible)
                previous = result


class NegotiationTests(unittest.TestCase):
    def test_count_check_does_not_change_terms(self):
        items = [{"deliverableId": "v1", "amountMinor": 3000}]
        deliverables = [{"deliverableId": "v1"}]
        original = deepcopy((items, deliverables))
        self.assertIs(check_negotiation_items(items, deliverables), True)
        self.assertIs(check_negotiation_items(items, deliverables * 2), False)
        self.assertIs(check_negotiation_items(items * 2, deliverables), False)
        self.assertEqual((items, deliverables), original)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((bridge.HERE / "fixtures" / "fixtures.json").read_text(encoding="utf-8"))

    def test_fixture_rounds(self):
        findings, _, trace = bridge.run(self.data)
        self.assertEqual(trace, [("pool", 1, 100, 85, 15), ("pool", 2, 115, 97, 3),
                                 ("pool", 3, 118, 100, 0)])
        rows = [x for x in findings if x["object_id"].startswith("pool/P100/")]
        self.assertEqual(len(rows), 118)
        self.assertEqual(Counter(x["evidence"][0] for x in rows), {
            "计划 planned/eligible": 100, "计划 skipped/no_email": 8,
            "计划 duplicate/duplicate_email": 10,
        })

    def test_bad_rows_do_not_block_later_tasks(self):
        findings, errors, _ = bridge.run(self.data)
        self.assertEqual([x["code"] for x in errors],
                         ["missing_field", "invalid_json", "429", "401", "403", "forbidden_field"])
        by_id = {d["object_id"]: d for d in findings}
        self.assertEqual(by_id["following"]["evidence"], ["符合条件 1 位"])
        self.assertEqual(by_id["tasks[8]"]["category"], "成本受限")
        self.assertIn("Retry-After 12 秒", by_id["tasks[8]"]["evidence"])
        self.assertEqual(by_id["tasks[9]"]["category"], "需补信息")
        self.assertEqual(by_id["tasks[10]"]["category"], "越权拒绝")
        self.assertEqual(set(bridge.CATEGORIES), {d["category"] for d in findings})

    def test_no_dispatch_on_prohibited_parameters(self):
        fake = Mock()
        calls = [
            ("send_invite", {}), ("screen_creators", {"balance": 900}),
            ("plan_invite_batch", {"projectId": "p", "creatorIds": ["c"], "email": "x@example.com"}),
            ("draft_negotiation", {"threadId": "t", "negotiationItems": [], "threadVersion": 3}),
            ("draft_negotiation", {"threadId": "t", "negotiationItems": [], "idempotencyKey": "x"}),
        ]
        for name, params in calls:
            ds, _, _ = bridge.run({"tasks": [{"id": "T", "tool": name, "params": params}]}, fake)
            self.assertEqual(ds[0]["category"], "越权拒绝")
        fake.assert_not_called()

    def test_receipts_do_not_invent_delivery(self):
        findings, _, _ = bridge.run({"receipts": self.data["receipts"]})
        for d in findings[:4]:
            self.assertNotIn("已发送", str(d))
            self.assertNotIn("已送达", str(d))
        self.assertIn("需重试", findings[3]["recommended_next_action"])
        self.assertIn("未证明送达", findings[4]["recommended_next_action"])

    def test_shortfall_never_triggers_another_paid_search(self):
        stub = Mock(side_effect=[[{"creatorId": "c1"}], [
            {"creatorId": "c1", "row": 1, "status": "planned", "reason": "eligible"}]])
        findings, errors, trace = bridge.run({"tasks": self.data["tasks"][:1]}, stub)
        self.assertFalse(errors)
        self.assertEqual(trace, [("pool", 1, 1, 1, 99)])
        self.assertIn("shortfall", findings[-1]["blockers"])
        self.assertEqual([c.args[0] for c in stub.call_args_list], ["screen_creators", "plan_invite_batch"])

    def test_conflict_is_not_evidence_of_sending(self):
        rows = [dict(self.data["receipts"][0], status=status, reason=reason)
                for status, reason in [("sent", "no_email"), ("skipped", "drain_budget_exceeded")]]
        findings, _, _ = bridge.run({"receipts": rows})
        self.assertEqual([d["blockers"] for d in findings], [["conflict"], ["conflict"]])
        self.assertNotIn("已发送", str(findings))

    def test_malformed_response_isolated_between_successes(self):
        decode_error = json.JSONDecodeError("private", "hidden", 0)
        stub = Mock(side_effect=[[], decode_error, []])
        tasks = [{"id": tid, "tool": "screen_creators", "params": {}} for tid in ("a", "b", "c")]
        findings, errors, _ = bridge.run({"tasks": tasks}, stub)
        self.assertEqual([d["object_id"] for d in findings], ["a", "tasks[2]", "c"])
        self.assertEqual(errors, [{"source": "tasks[2]", "code": "invalid_json"}])
        self.assertNotIn("hidden", str(findings))

    def test_expired_project_stops_replenishment(self):
        self.data["projects"]["P100"]["expired"] = True
        self.data["tasks"] = self.data["tasks"][:1]
        findings, _, trace = bridge.run(self.data)
        self.assertEqual(trace, [("pool", 1, 100, 0, 100)])
        self.assertNotIn("追加搜索", str(findings))

    def test_pool_stops_at_row_limit_without_losing_previous_plan(self):
        self.data["receipts"] = []
        self.data["creators"] = [creator(f"c{i}") for i in range(1001)]
        self.data["projects"]["P100"]["emails"] = {"c0": "person@example.com"}
        self.data["tasks"] = [{"id": "limit", "tool": "screen_creators", "params": {},
                               "plan": {"projectId": "P100", "target": 200}}]
        findings, errors, trace = bridge.run(self.data)
        self.assertEqual(trace[-1], ("limit", 6, 1000, 1, 199))
        self.assertFalse(errors)
        self.assertEqual(findings[-1]["blockers"], ["row_limit"])
        self.assertEqual(len(findings), 1001)

    def test_invalid_whole_file_is_reported_without_dumping_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "malformed.json"
            bad.write_text('{"private":', encoding="utf-8")
            process = subprocess.run([sys.executable, "-B", str(bridge.HERE / "agent_bridge.py"),
                                      "--fixtures", str(bad), "--out", tmp], capture_output=True)
            self.assertEqual(process.returncode, 2)
            error = json.loads((Path(tmp) / "errors.log").read_text(encoding="utf-8"))
            self.assertEqual(error, {"source": "fixtures", "code": "invalid_json"})

    def test_230_valid_recipients_from_300_rows(self):
        rows, project = invitation_data([""] * 70 + [f"x{i}@example.com" for i in range(230)])
        results = plan_invite_batch(rows, project)
        self.assertEqual([x["reason"] for x in results],
                         ["no_email"] * 70 + ["eligible"] * 200 + ["batch_limit"] * 30)
        params = {"projectId": "p1", "creatorIds": [row["creatorId"] for row in rows]}
        task = {"id": "bulk", "tool": "plan_invite_batch", "params": params}
        findings, errors, trace = bridge.run({"projects": {"p1": project}, "tasks": [task]})
        self.assertEqual((errors, trace), ([], []))
        self.assertEqual(findings[-1]["evidence"], ["输入 300 行，可邀请 200 位", "超出本批 30 位，未拆批"])
        self.assertEqual(sum("batch_limit" in d["blockers"] for d in findings), 30)

    def test_incomplete_plan_is_not_treated_as_a_verified_list(self):
        stub = Mock(return_value=[])
        findings, errors, _ = bridge.run({"tasks": [self.data["tasks"][1]]}, stub)
        self.assertEqual(errors[0]["code"], "incomplete_plan")
        self.assertEqual(findings[0]["category"], "需补信息")

    def test_malformed_creator_and_receipt_do_not_hide_good_records(self):
        data = {"creators": [{}, creator("good")],
                "tasks": [{"id": "screen", "tool": "screen_creators", "params": {}}],
                "receipts": ["{", self.data["receipts"][0]]}
        findings, errors, _ = bridge.run(data)
        self.assertEqual([e["code"] for e in errors], ["missing_field", "invalid_json"])
        self.assertEqual(findings[1]["evidence"], ["符合条件 1 位"])
        self.assertEqual(findings[-1]["evidence"], ["回执 queued"])

    def test_https_adapter_holds_no_secret_and_isolates_failures(self):
        for url in ("http://gateway.example.com", ""):
            with self.subTest(url=url), self.assertRaises(ValueError):
                bridge.HttpsPlatform(url)
        with self.assertRaises(ValueError):
            bridge.HttpsPlatform("https://gateway.example.com", timeout=0)
        adapter = bridge.HttpsPlatform("https://gateway.example.com", timeout=5)
        self.assertEqual(set(vars(adapter)), {"base_url", "timeout"})
        tasks = [{"id": "bad", "tool": "plan_invite_batch",
                  "params": {"projectId": "p", "creatorIds": ["c"], "email": "x@example.com"}},
                 {"id": "todo", "tool": "screen_creators", "params": {}}]
        findings, errors, _ = bridge.run({"tasks": tasks}, adapter.call_tool)
        self.assertEqual([e["code"] for e in errors], ["forbidden_field", "tool_failure"])
        self.assertEqual([d["category"] for d in findings], ["越权拒绝", "需补信息"])

    def test_cli_repeatable_and_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            def read_outputs():
                subprocess.run([sys.executable, "-B", str(bridge.HERE / "agent_bridge.py"),
                                "--out", tmp], check=True, capture_output=True)
                return (dest / "report.md").read_bytes(), (dest / "errors.log").read_bytes()

            first = read_outputs()
            self.assertEqual(first, read_outputs())
            for raw in first:
                self.assertNotIn(b"@", raw)
                self.assertNotIn(b"SIMULATED_UPSTREAM_BODY", raw)
            self.assertIn("需重试", first[0].decode())
            self.assertEqual(len(first[1].splitlines()), 6)


if __name__ == "__main__":
    unittest.main()
