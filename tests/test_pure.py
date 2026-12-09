"""Pure readers: the bridge's MR comments parsed back (a person's machine), states from the bridge ledger (team
mode), overlaps, the decision funnel's fallback."""

import json
import re
import time

import pytest

from appkit import BRAINKIT, mod
from brainfix import needs_brainkit

mrinfo, deliveries, bk = mod("mrinfo"), mod("deliveries"), mod("bk")
SHA = "a1b2c3d4e5f6" + "0" * 28


def note(i, body, who="brain-bridge", **kw):
    return dict({"id": i, "body": body, "author": {"username": who}, "created_at": "2026-11-08T10:%02d:00Z" % i}, **kw)


@pytest.fixture
def decisions():
    if not bk.load(str(BRAINKIT))["ok"]:
        pytest.skip("brain-kit checkout not found")
    return bk.m("bridge.decisions")


def ask(decisions, did, park, who, kind):
    """The question exactly as brain-kit's bridge posts it (decisions.question_text)."""
    return decisions.question_text(did, "RUN-PAY-3-1", park, who, kind, SHA, "f" * 64)


@needs_brainkit
def test_the_bridges_mr_comments_are_read_back(decisions):
    clarify = {"question": "要不要人工审核？", "options": [{"id": "A", "text": "要"}, {"id": "B", "text": "不要"}],
               "recommend": "A", "refs": ["D01#S003"]}
    notes = [
        note(1, "AI 接手被拒（abc）：\n- label 'ai-handoff' was added by bob, not by the branch owner alice\n\n改好后重新推送"),
        note(2, "AI 已接手：RUN-PAY-3-1，凭证 V-0123456789，从 abc 继续。"),
        note(3, ask(decisions, "D-1", clarify, ["alice", "carol"], "clarify")),
        note(4, "answer D-1 B", "alice"),
        note(5, "D-1 已收到 @alice 的回答：B，已送回 RUN-PAY-3-1（凭证 V-abcdef0123）。"),
        note(6, ask(decisions, "D-2", {"question": "验收 AC-1..3", "lean_request": "RELEASE 1a2b3c4d"}, ["carol"],
                    "acceptance")),
        note(7, ask(decisions, "D-3", {"question": "要拆服务吗？", "options": [{"id": "A", "text": "拆"}]}, ["dave"],
                    "design")),
        note(8, "D-3 作废：问题发出后分支又有了新推送。run 需要时会重新提问。"),
        note(9, ask(decisions, "D-4", clarify, ["alice"], "clarify")),
        note(10, "D-4 作废（note 9 is not the question the bridge posts for park.json at a1b2c3d4e5f6 (edited?)），"
                 "对它的回答都不算。run 重新推送后会重新提问。"),
        note(11, ask(decisions, "D-5", clarify, ["alice"], "clarify")),
        note(12, "D-5 的回答没有送回 run：签名服务不签（MR 上没有可以回答 D-5 的人的有效回答）。请负责人看一下签名服务的记录。"),
        note(13, "**D-6 · 澄清 · RUN-PAY-3-1** 需要 @alice 回答\n\n```text\n老格式的问题\n```"),   # an older bridge's
        note(14, ask(decisions, "D-7", clarify, ["alice"], "clarify"), system=True),
        # brain-kit 9935b11: the question note deleted (void), an answer the bridge could not sign yet, GitLab
        # usernames with _ and capitals (the bridge writes them lower case)
        note(15, ask(decisions, "D-8", clarify, ["alice"], "clarify")),
        note(16, "D-8 作废（the question note 15 is not on the MR (deleted?)），对它的回答都不算。run 重新推送后会重新提问。"),
        note(17, ask(decisions, "D-9", clarify, ["alice_w", "carol"], "clarify")),
        note(18, "answer D-9 A", "alice_w"),
        note(19, "D-9 收到了回答，但桥这一轮没能签名，回答还没有送回 run。桥修好后会自动送出，不用重新回答。"),
        note(20, ask(decisions, "D-10", clarify, ["alice_w"], "clarify")),
        note(21, "D-10 已收到 @alice_w 的回答：A，已送回 RUN-PAY-3-1（凭证 V-0123456789）。"),
    ]
    got = mrinfo.parse_notes(notes, bridge_user="brain-bridge")
    qs = {q["id"]: q for q in got["questions"]}
    assert got["rejected_reason"] is None  # taken over after the refusal
    assert qs["D-1"]["state"] == "delivered" and qs["D-1"]["answer"] == "B" and qs["D-1"]["voucher_id"] == "V-abcdef0123"
    assert qs["D-1"]["options"] == [{"id": "A", "text": "要"}, {"id": "B", "text": "不要"}] and qs["D-1"]["refs"] == ["D01#S003"]
    assert qs["D-1"]["question"] == "要不要人工审核？" and qs["D-1"]["kind"] == "clarify" and qs["D-1"]["recommend"] == "A"
    assert qs["D-2"]["kind"] == "acceptance" and qs["D-2"]["lean_request"] == "RELEASE 1a2b3c4d" and qs["D-2"]["state"] == "open"
    assert qs["D-3"]["state"] == "stale" and qs["D-4"]["state"] == "void" and qs["D-5"]["state"] == "refused"
    assert "D-6" not in qs and "D-7" not in qs  # an unbound question of an older bridge, and a system note, count for nothing
    assert qs["D-8"]["state"] == "void" and qs["D-9"]["state"] == "answered"     # answered: nobody answers it again
    assert (qs["D-10"]["state"], qs["D-10"]["answerer"], qs["D-10"]["voucher_id"]) == ("delivered", "alice_w", "V-0123456789")
    only = mrinfo.parse_notes(notes[:1])
    assert only["rejected_reason"] == "标签是 bob 打的，不是负责人 alice"          # the bridge's reason in short Chinese ...
    assert only["rejected_raw"] == "label 'ai-handoff' was added by bob, not by the branch owner alice"   # ... and as it wrote it
    assert only["rejected_todo"] == "让 alice 自己交接（交接时会打标签）"                 # ... and what to do: the rule's own
    fake = mrinfo.parse_notes([note(1, ask(decisions, "D-9", clarify, ["mallory"], "clarify"), "mallory")],
                              bridge_user="brain-bridge")
    assert fake["questions"] == []  # with the bridge's account known, nobody else's comment reads as a question
    anyone = mrinfo.parse_notes([note(1, ask(decisions, "D-9", clarify, ["m"], "clarify"), "mallory")])
    assert [q["id"] for q in anyone["questions"]] == ["D-9"]  # kit.json names no bridge_user: every note is read


@needs_brainkit
def test_the_bridges_q_questions_are_read_back_as_its_d_ones_were(decisions):
    """brain-kit 81380eb: the bridge asks Q-<n> (on an MR a D-<n> is a row of the run's decisions.md), and a question an
    older bridge asked as D-<n> keeps its id. Every note the bridge writes about a question is read for Q-<n> as for
    D-<n>."""
    clarify = {"question": "要不要人工审核？", "options": [{"id": "A", "text": "要"}, {"id": "B", "text": "不要"}]}
    acceptance = {"question": "验收 AC-1..3", "lean_request": "RELEASE 1a2b3c4d",
                  "review_items": [{"id": "D-7", "text": "退款按自然日算"}, {"id": "A-3", "text": "单笔上限一万"}]}
    notes = [
        note(1, ask(decisions, "D-1", clarify, ["alice"], "clarify")),             # asked before the upgrade
        note(2, "answer D-1 A", "alice"),
        note(3, "D-1 已收到 @alice 的回答：A，已送回 RUN-PAY-3-1（凭证 V-abcdef0123）。"),
        note(4, ask(decisions, "Q-2", clarify, ["alice"], "clarify")),
        note(5, "answer D-2 B", "alice"),                                           # the old habit answers Q-2
        note(6, "Q-2 已收到 @alice 的回答：B，已送回 RUN-PAY-3-1（凭证 V-0123456789）。"),
        note(7, ask(decisions, "Q-3", clarify, ["alice"], "clarify")),
        note(8, "Q-3 作废：问题发出后分支又有了新推送。run 需要时会重新提问。"),
        note(9, ask(decisions, "Q-4", clarify, ["alice"], "clarify")),
        note(10, "Q-4 作废（note 9 is not the question the bridge posts for park.json at a1b2c3d4e5f6 (edited?)），"
                 "对它的回答都不算。run 重新推送后会重新提问。"),
        note(11, ask(decisions, "Q-5", clarify, ["alice"], "clarify")),
        note(12, "Q-5 的回答没有送回 run：签名服务不签（MR 上没有可以回答 Q-5 的人的有效回答）。请负责人看一下签名服务的记录。"),
        note(13, ask(decisions, "Q-6", clarify, ["alice"], "clarify")),
        note(14, "Q-6 收到了回答，但桥这一轮没能签名，回答还没有送回 run。桥修好后会自动送出，不用重新回答。"),
        note(15, ask(decisions, "Q-8", acceptance, ["carol"], "acceptance")),
        note(16, "Q-8：GitLab 现在查不到回复有没有被别人改过，回答先等着（不算，也不会丢）。GitLab 恢复后桥会自动核对，"
                 "没被改过的回答照常送出，不用重新回复。"),
        note(17, ask(decisions, "Q-9", clarify, ["alice"], "clarify")),
        note(18, "Q-9 的回答（凭证 V-1111111111）不知道送到 run 没有：KiroCrew 出错。不用重新回答：桥每轮看一下 KiroCrew 会话 "
                 "run-pay-3-1，确认没送到就用同一个凭证再送一次，送到了就在这里说「已收到」。"),
        note(19, "Q-10 无法发出（RUN-PAY-3-1）：\n- park.json: options must be a list"),
        note(20, ask(decisions, "Q-11", acceptance, ["carol"], "acceptance")),
    ]
    qs = {q["id"]: q for q in mrinfo.parse_notes(notes, bridge_user="brain-bridge")["questions"]}
    assert {k: q["state"] for k, q in qs.items()} == {
        "D-1": "delivered", "Q-2": "delivered", "Q-3": "stale", "Q-4": "void", "Q-5": "refused", "Q-6": "answered",
        "Q-8": "held", "Q-9": "delivery_unknown", "Q-10": "invalid", "Q-11": "open"}
    assert (qs["Q-2"]["answer"], qs["Q-2"]["answerer"], qs["Q-2"]["voucher_id"]) == ("B", "alice", "V-0123456789")
    assert qs["Q-9"]["voucher_id"] == "V-1111111111"
    assert (qs["Q-11"]["kind"], qs["Q-11"]["lean_request"], qs["Q-11"]["who"]) == ("acceptance", "RELEASE 1a2b3c4d",
                                                                                  ["carol"])


@needs_brainkit
def test_the_apps_question_ids_are_brain_kits(decisions):
    """The app reads the bridge's notes and checks a question id by constants.QUESTION_ID, brain-kit's decisions.DID,
    and which question a reply names by mrinfo.same_question, brain-kit's decisions.same_question."""
    assert mod("constants").QUESTION_ID == decisions.DID
    pairs = [("Q-12", "Q-12"), ("D-12", "Q-12"), ("d-12", "Q-12"), ("q-12", "D-12"), ("Q-12", "D-12"), ("Q-1", "Q-12"),
             ("D-2", "Q-12"), ("D-120", "Q-12")]
    assert [mrinfo.same_question(a, b) for a, b in pairs] == [decisions.same_question(a, b) for a, b in pairs]


def test_team_states_from_the_ledger():
    def row():
        return {"state": "", "state_label": "", "waits": {}, "open_questions": []}

    waiting = {"status": "waiting", "kind": "clarify"}
    cases = [({"state": "spooled"}, [], None, "handed_over", "runner"), ({"state": "dispatched"}, [], None, "running", "runner"),
             # brain-kit 9935b11: the run id reserved while the signer signs the contract
             ({"state": "signing", "run_id": "RUN-PAY-1-1"}, [], None, "handed_over", "bridge"),
             ({"state": "dispatched"}, [{"id": "D-2", "state": "open", "kind": "clarify"}], None, "parked", "people"),
             ({"state": "dispatched"}, [{"id": "D-3", "state": "open", "kind": "acceptance"}], None, "acceptance", "product"),
             ({"state": "dispatched"}, [{"id": "D-4", "state": "posting", "kind": "clarify"}], None, "parked", "bridge"),
             # an answer the signer refused, a void question, one that could not be asked: the run waits for a person
             ({"state": "dispatched"}, [{"id": "D-5", "state": "refused", "kind": "clarify"}], None, "parked", "people"),
             ({"state": "dispatched"}, [{"id": "D-5", "state": "void", "kind": "clarify"}], waiting, "parked", "people"),
             ({"state": "dispatched"}, [{"id": "D-5", "state": "invalid", "kind": "clarify"}], None, "parked", "people"),
             # ... unless the run went on: no question waiting, or a newer head than that question's
             ({"state": "dispatched"}, [{"id": "D-5", "state": "refused", "kind": "clarify"}], {"status": "answered"},
              "running", "runner"),
             ({"state": "dispatched", "last_sha": "b" * 40}, [{"id": "D-5", "state": "void", "sha": "a" * 40}], waiting,
              "parked", "bridge"),
             ({"state": "dispatched"}, [{"id": "D-5", "state": "delivered", "kind": "clarify"}], None, "running", "runner"),
             ({"state": "dispatched"}, [], waiting, "parked", "bridge"),
             ({"state": "send_unknown", "slot": "run-pay-1-1"}, [], None, "running", "people"),
             ({"state": "failed"}, [], None, "rejected", "people"), ({"state": "closed"}, [], None, "closed", "nobody"),
             ({"state": "merged"}, [{"id": "D-2", "state": "delivered", "kind": "acceptance"}], None, "merged", "nobody")]
    for run_row, decs, park, want, who in cases:
        r = row()
        deliveries.team_classify(r, run_row, decs, park)
        assert (r["state"], r["waits"]["who"]) == (want, who), (run_row, decs, park, r)
    r = row()
    deliveries.team_classify(r, {"state": "dispatched"}, [{"id": "D-2", "state": "open", "kind": "design"}], None)
    assert r["open_questions"] == ["D-2"] and "MR" in r["waits"]["text"] and r["waits"]["line"] is None
    r = row()
    deliveries.team_classify(r, {"state": "dispatched"}, [{"id": "D-5", "state": "refused"}], None)
    assert "签名服务不签" in r["waits"]["text"] and "D-5" in r["waits"]["text"]
    r = row()
    deliveries.team_classify(r, {"state": "merged"}, [], None)
    assert (r["state_label"], r["waits"]["text"]) == ("已合并", "MR 已合并，运行结束")    # not 「运行机在跑」
    r = row()
    deliveries.team_classify(r, {"state": "signing", "run_id": "RUN-PAY-1-1"}, [], None)
    assert "签接手合同" in r["waits"]["text"] and "RUN-" not in r["waits"]["text"]
    # who answers a question on the runner: park.json's ask, as a person's row of it says (the owner by name)
    for ask, who, text in (("product", "product", "等产品在 MR 上回答 D-2（设计）"), ("owner", "people", "等 carol 在 MR 上回答 D-2（设计）"),
                           ("security", "people", "等人在 MR 上回答 D-2（设计）")):
        r = dict(row(), owner="carol")
        deliveries.team_classify(r, {"state": "dispatched"}, [{"id": "D-2", "state": "open", "kind": "design"}],
                                 {"status": "waiting", "kind": "design", "ask": ask})
        assert (r["waits"]["who"], r["waits"]["text"]) == (who, text), r["waits"]
    for st in ("send_unknown", "void", "invalid"):
        r = row()
        deliveries.team_classify(r, {"state": st if st == "send_unknown" else "dispatched", "slot": "run-pay-1-1"},
                                 [] if st == "send_unknown" else [{"id": "D-5", "state": st}], {"status": "waiting"})
        assert not re.search(r"park\.json|\brun\b|slot|run-pay", r["waits"]["text"]), r["waits"]["text"]


def test_overlaps_and_the_funnel_fallback():
    def r(key, paths, state="local", repo="r1"):
        return {"repo": repo, "key": key, "state": state, "expected_paths": paths, "overlap": []}

    rows = [r("PAY-1", ["src/pay/"]), r("PAY-2", ["src/pay/refund", "docs"]), r("PAY-3", ["src/pay"], state="merged"),
            r("PAY-4", ["src/payments"]), r("OMS-1", ["src/pay"], repo="r2")]
    assert deliveries.overlaps(rows) == [{"keys": ["PAY-1", "PAY-2"], "paths": ["src/pay"]}]  # the first one's paths, as the bridge reports
    assert rows[3]["overlap"] == [] and rows[4]["overlap"] == []  # a prefix is not a folder; other repos never clash
    f = deliveries.funnel_app([{"by": "person", "cites": []}, {"by": "agent", "cites": ["T-PAY-1-1"]},
                               {"by": "agent", "cites": []}, {"by": None, "cites": []}, {"by": "check", "cites": []},
                               {"by": "brain", "cites": []},
                               {"by": "unclassified", "cites": [], "key": "PAY-2", "id": "D-4", "src": "decisions.md:9"}],
                              {"asked": 2, "answered": 1, "delivered": 1})
    assert {x["id"]: x["count"] for x in f["rows"]} == {"person": 1, "check": 1, "brain": 2, "agent": 1, "unknown": 1,
                                                        "unclassified": 1}
    assert f["total"] == 7 and f["source"] == "app" and f["questions"]["delivered"] == 1
    assert f["unclassified"] == [{"key": "PAY-2", "id": "D-4", "src": "decisions.md:9"}]
    assert {x["id"]: x["label"] for x in f["rows"]}["unclassified"] == "没归类"         # vocab.ts DECIDED_BY


def test_a_row_counts_the_verify_runs_failed_in_a_row_since_the_last_pass():
    runs = lambda *oks: [{"event": "VERIFY", "data": {"ok": ok}} for ok in oks]      # Lean's ledger, oldest first
    lv = mod("lean_view")
    assert lv.verify_fails(runs(False, True, False, False, False)) == 3
    assert lv.verify_fails(runs(False, False, True)) == 0
    assert lv.verify_fails([]) == 0
    assert lv.verify_fails(runs(False) + [{"event": "STAGE_STARTED", "data": {"stage": "build-and-test"}}] + runs(False)) == 2
    assert deliveries.base_row("r1", {"key": "PAY-1", "events": runs(True, False, False)})["verify_fails"] == 2
    assert deliveries.base_row("r1", {"key": "PAY-2"})["verify_fails"] == 0


def test_the_lean_stage_of_a_row():
    """The overview row's current stage (the same stages the detail view lists) and its progress said the one way the
    app says it (vocab.leanProgress): stages done, stages skipped, the next one to do. A stage not started is never
    「11/11」 (UI问题清单 #8: 4 done and 6 skipped read as 10/11 done)."""
    lv = mod("lean_view")

    def ev(event, stage, unit=None, ts="2026-11-09T00:00:00Z"):
        return {"event": event, "data": {"stage": stage, "unit": unit}, "ts": ts, "_at": None}

    def at(evs):
        lean = lv.summary(lv.stages(evs))
        nxt = (lean["next"] or {}).get("id")
        return lean["stage"], lean["stage_state"], lean["done_n"], lean["skipped_n"], nxt, lv.stage_text(lean)

    assert at([]) == (None, None, 0, 0, "reverse-engineering", None)
    # a stage Lean went past without a word (here a greenfield intent's reverse engineering) is skipped, said once
    assert at([ev("STAGE_STARTED", "requirements")]) == ("requirements", "started", 0, 1, "requirements",
                                                         "做完 0 · 跳过 1 · 在做：需求分析")
    done = [ev("STAGE_COMPLETED", s) for s in ("reverse-engineering", "requirements")] + \
        [ev("STAGE_SKIPPED", s) for s in ("user-stories", "application-design", "units")] + \
        [ev("STAGE_SKIPPED", s, "app") for s in ("functional-design", "nfr-design", "infrastructure-design")] + \
        [ev("STAGE_COMPLETED", "code-generation", "app"), ev("STAGE_COMPLETED", "build-and-test")]
    assert at(done) == ("release", "todo", 4, 6, "release", "做完 4 · 跳过 6 · 下一步：发布")
    # a stage already started is 在做, never 下一步 (the 会话记录 said 「下一步：发布」 next to 「在做：发布」)
    assert at(done + [ev("STAGE_STARTED", "release")]) == ("release", "started", 4, 6, "release",
                                                           "做完 4 · 跳过 6 · 在做：发布")
    assert at(done + [ev("STAGE_COMPLETED", "release")]) == ("release", "done", 5, 6, None, "全部做完（跳过 6）")
    # a merged run that never recorded its unit's design stages: the cells and the count say the same (skipped)
    unsaid = [e for e in done if e["data"]["stage"] not in ("functional-design", "nfr-design", "infrastructure-design")]
    rows = lv.stages(unsaid + [ev("STAGE_COMPLETED", "release")])
    unit_designs = ("functional-design", "nfr-design", "infrastructure-design")
    assert [r["state"] for r in rows if r["id"] in unit_designs] == ["skipped"] * 3
    assert at(unsaid + [ev("STAGE_COMPLETED", "release")])[2:4] == (5, 6)
    assert at([ev("STAGE_SKIPPED", "reverse-engineering")]) == ("requirements", "todo", 0, 1, "requirements",
                                                                "做完 0 · 跳过 1 · 下一步：需求分析")


def test_lean_0_3_stages_are_counted_and_a_phase_skipped_whole_is_said_once():
    """Lean 0.3.1 has 26 stages: Ideation (which `brain start` skips as a whole, one PHASE_SKIPPED), ci-pipeline and
    Operations come in. A stage Lean never asks for counts once it is recorded, so a recorded ci-pipeline or
    deployment pipeline is not dropped; a phase skipped as a whole leaves the count and is said once."""
    lv = mod("lean_view")
    ideation = ["intent-capture", "market-research", "feasibility", "scope-definition", "team-formation",
                "rough-mockups", "approval-handoff"]
    operations = ["deployment-pipeline", "environment-provisioning", "deployment-execution", "observability-setup",
                  "incident-response", "performance-validation", "feedback-optimization"]

    def ev(event, stage=None, unit=None, **data):
        return {"event": event, "data": dict(data, **({"stage": stage} if stage else {}), **({"unit": unit} if unit else {})),
                "ts": "2026-11-09T00:00:00Z", "_at": 1.0}

    def said(evs):
        rows = lv.stages(evs)
        lean = lv.summary(rows)
        return lean["total"], lv.stage_text(lean), {p["key"]: p["state"] for p in lv.phases(rows)}

    new = [ev("PHASE_SKIPPED", phase="ideation", stages=ideation, reason="not requested (lean new without --ideation)")]
    built = new + [ev("STAGE_SKIPPED", "reverse-engineering"), ev("STAGE_COMPLETED", "requirements"),
                   ev("STAGE_SKIPPED", "user-stories"), ev("STAGE_COMPLETED", "application-design"),
                   ev("STAGE_COMPLETED", "units")] + \
        [ev("STAGE_SKIPPED", s, u) for u in ("api", "web") for s in ("functional-design", "nfr-design", "infrastructure-design")] + \
        [ev("STAGE_COMPLETED", "code-generation", u) for u in ("api", "web")] + \
        [ev("STAGE_COMPLETED", "build-and-test"), ev("STAGE_SKIPPED", "ci-pipeline")]
    ops_skipped = ev("PHASE_SKIPPED", phase="operations", stages=operations, reason="platform team deploys")
    assert len(lv.stages([])) == 26
    assert said(new) == (11, None, {"ideation": "skipped", "inception": "used", "construction": "used", "release": "used",
                                    "operations": "optional"})
    # the typical run of the design: 5 done, 6 skipped (ci-pipeline among them), 构思 and 运维 said once
    assert said(built + [ops_skipped, ev("STAGE_STARTED", "release")])[:2] == (
        12, "做完 5 · 跳过 6 · 在做：发布 · 构思、运维两段整段不需要")
    # released: the Operations stages nobody recorded do not hold it open (Lean: optional after RELEASE)
    assert said(built + [ev("STAGE_COMPLETED", "release")])[:2] == (12, "全部做完（跳过 6） · 构思整段不需要")
    # an Operations page written before the release counts, and does not make the release look passed over
    early = built + [ev("STAGE_COMPLETED", "deployment-pipeline"), ev("STAGE_STARTED", "release")]
    assert said(early)[:2] == (13, "做完 6 · 跳过 6 · 在做：发布 · 构思整段不需要")
    states = {r["id"]: r["state"] for r in lv.stages(early)}
    assert (states["deployment-pipeline"], states["environment-provisioning"], states["ci-pipeline"]) == \
        ("done", "optional", "skipped")
    # the reason is Lean's own line, in words, and every stage of the phase carries it
    assert {p["key"]: p["note"] for p in lv.phases(lv.stages(new))}["ideation"] == "这次没要构思这一段"
    # a phase Lean went past without a word is counted as skipped, never said as not needed: nothing recorded that
    unrecorded = said(new + [ev("STAGE_COMPLETED", "code-generation", "app")])
    assert unrecorded[2]["inception"] == "used" and unrecorded[1] == "做完 1 · 跳过 8 · 下一步：构建测试 · 构思整段不需要"
    # Ideation opened again (a start after its phase skip): the skip no longer counts, its stages are on the way
    reopened = lv.stages(new + [ev("STAGE_STARTED", "intent-capture")])
    assert [r["state"] for r in reopened if r["phase"] == "ideation"] == ["started"] + ["todo"] * 6
    assert lv.summary(reopened)["next"]["id"] == "intent-capture"


def test_lean_progress_over_time_ends_on_the_progress_now():
    """回放 reads Lean's progress at a moment from lean_view.steps: one summary per stage record that changed it, the
    first before any record, the last the progress the live views say."""
    lv = mod("lean_view")
    ideation = [s.id for s in mod("stages").LEAN if s.phase == "ideation"]
    evs = [{"event": "PHASE_SKIPPED", "_at": 10.0, "ts": "2026-11-09T00:00:10Z",
            "data": {"phase": "ideation", "stages": ideation, "reason": "not requested (lean new without --ideation)"}},
           {"event": "HUMAN_TURN", "_at": 15.0, "ts": "2026-11-09T00:00:15Z", "data": {}},
           {"event": "STAGE_STARTED", "_at": 20.0, "ts": "2026-11-09T00:00:20Z", "data": {"stage": "requirements"}},
           {"event": "STAGE_STARTED", "_at": 21.0, "ts": "2026-11-09T00:00:21Z", "data": {"stage": "requirements"}},
           {"event": "STAGE_COMPLETED", "_at": 30.0, "ts": "2026-11-09T00:00:30Z", "data": {"stage": "requirements"}}]
    steps = lv.steps(evs)
    assert [s["at"] for s in steps] == [0, 10.0, 20.0, 30.0]    # a turn, and a start said again, change nothing
    assert steps[0]["lean"]["next"]["id"] == "reverse-engineering" and steps[0]["lean"]["done_n"] == 0
    assert steps[1]["lean"]["skipped_phases"] == ["构思"] and steps[1]["lean"]["total"] == 11
    assert steps[-1]["lean"] == lv.summary(lv.stages(evs))


def test_build_and_test_is_done_only_once_the_code_is_and_its_last_verify_passed_on_it():
    """UI-10 (the e2e OMS-4 ledger): Lean records Build and Test done on each verify PASS while it is still writing
    code; the app said 构建测试 做完 then. As Lean's build_status: a PASS on part of the code leaves it not reached,
    a failed verify or code changed since the PASS leaves it in progress, the release approval closes it. 回放 agrees."""
    lv = mod("lean_view")
    t = iter(range(10, 1000))

    def ev(event, **data):
        at = float(next(t))
        return {"event": event, "data": data, "ts": "2026-11-14T07:%02d:%02dZ" % divmod(int(at), 60), "_at": at}

    def verify(fp, ok=True):
        done = [ev("STAGE_COMPLETED", stage="build-and-test", fingerprint=fp,
                   note="verify PASS: 1 check on code fingerprint %s" % fp)] if ok else []
        return [ev("VERIFY", ok=ok, fingerprint=fp)] + done

    def said(evs):
        rows = {r["id"]: r for r in lv.stages(evs)}
        assert lv.steps(evs)[-1]["lean"] == lv.summary(lv.stages(evs))
        return rows["build-and-test"]["state"], rows["build-and-test"]["note"], lv.stage_text(lv.summary(lv.stages(evs)))

    evs = [ev("STAGE_SKIPPED", stage="reverse-engineering"), ev("STAGE_COMPLETED", stage="requirements"),
           ev("STAGE_SKIPPED", stage="user-stories"), ev("STAGE_COMPLETED", stage="application-design"),
           ev("STAGE_SKIPPED", stage="units")] + \
        [ev("STAGE_SKIPPED", stage=s, unit="app") for s in ("functional-design", "nfr-design", "infrastructure-design")] + \
        [ev("STAGE_STARTED", stage="code-generation", unit="app")] + verify("278289d6") + verify("c8cce304")
    assert said(evs) == ("todo", None, "做完 2 · 跳过 6 · 在做：代码生成")
    evs += [ev("STAGE_COMPLETED", stage="code-generation", unit="app", fingerprint="768e9bd7")]
    assert said(evs) == ("started", "检查以后代码又改过：要再跑一次自动检查", "做完 3 · 跳过 6 · 在做：构建测试")
    evs += verify("768e9bd7")
    assert said(evs) == ("done", "自动检查通过（1 项）", "做完 4 · 跳过 6 · 下一步：发布")
    evs += verify("9f00aa11", ok=False)
    assert said(evs) == ("started", "最近一次自动检查没过", "做完 3 · 跳过 6 · 在做：构建测试")
    evs += [ev("STAGE_STARTED", stage="release"), ev("APPROVED", kind="RELEASE"),
            ev("STAGE_COMPLETED", stage="release", note="RELEASE approved (sha 0c9a7e21)")]
    assert said(evs) == ("done", "自动检查通过（1 项）", "全部做完（跳过 6）")


def test_an_idle_session_says_what_to_tell_it_from_lean():
    """「轮到你回话」 says what to say (UI问题清单 #4): the stage it stopped in, the next one, or, before the release,
    the review in a new session (the session that wrote the code cannot review it), as Lean's release skill asks."""
    lv = mod("lean_view")

    def ev(event, stage, unit=None, at=100.0):
        return {"event": event, "data": {"stage": stage, "unit": unit}, "ts": "2026-11-09T00:00:00Z", "_at": at}

    built = [ev("STAGE_COMPLETED", s) for s in ("reverse-engineering", "requirements")] + \
        [ev("STAGE_SKIPPED", s) for s in ("user-stories", "application-design", "units", "functional-design",
                                          "nfr-design", "infrastructure-design")] + \
        [ev("STAGE_COMPLETED", "code-generation"), ev("STAGE_COMPLETED", "build-and-test"),
         {"event": "VERIFY", "data": {"ok": True}, "_at": 200.0}]

    def step(evs, review_ok=False):
        return lv.idle_step(lv.stages(evs), review_ok=review_ok, default_branch="main")

    assert step(built) == "构建测试做完了，下一步是发布：先开一个新会话做审查（这个会话写了代码，不能自己审）"
    assert lv.review_current(150.0, True, built) is False and lv.review_current(250.0, True, built) is True
    assert lv.review_current(None, True, built) is True and lv.review_current(None, False, built) is False
    assert step(built, review_ok=True) == "审查写好了，下一步是发布：回会话让它接着发布（它会请你批准发布）"
    assert step(built[:1] + [ev("STAGE_STARTED", "requirements")]) == "「需求分析」做到一半，会话停下了：看它最后问了什么，回它"
    assert step(built[:2]) == "需求分析做完了，下一步是用户故事：在会话里让它接着做"
    assert step(built + [ev("STAGE_COMPLETED", "release")]) == "Lean 的阶段都做完了：可以把分支合并进 main 了"
    assert step([]) == "会话停下了，Lean 还没记下阶段：看它最后说了什么，回它"


def test_the_lean_audit_files_are_shown_by_label_not_by_host():
    """brain-kit 9935b11 pseudonymises Lean's audit file names (<host>-<6 hex>.jsonl -> L-<6 hex>.jsonl); the app's
    own timeline (no brainkit.trace) does the same."""
    lv = mod("lean_view")
    path = "aidlc-docs/audit/alices-macbook-1a2b3c.jsonl"
    items = lv.stage_events([{"event": "STAGE_STARTED", "data": {"stage": "requirements"}, "ts": "2026-11-09T00:00:00Z",
                              "_file": path, "seq": 3}])
    assert items[0]["src"].startswith("aidlc-docs/audit/L-") and items[0]["src"].endswith(".jsonl#3")
    assert "macbook" not in items[0]["src"]
    import hashlib
    assert lv.audit_labels([path])[path] == "aidlc-docs/audit/L-%s.jsonl" % hashlib.sha256(path.encode()).hexdigest().upper()[:6]


@needs_brainkit
def test_the_who_vocabulary(decisions):
    """decisions.md Who in brain-kit's fixed vocabulary; anything else is unclassified and not shown."""
    detail = mod("detail")
    text = ("| ID | Date | Stage | Decision | Why | Who |\n| --- | --- | --- | --- | --- | --- |\n"
            "| D-1 | 2026-11-08 | requirements | 退款按自然日 | 规则 | agent (A-2) |\n"
            "| D-2 | 2026-11-08 | requirements | 用 T-PAY-1-2 | Brain | brain T-PAY-1-2, P-PAY-1-1 |\n"
            "| D-3 | 2026-11-08 | requirements | 上限一万 | 产品回答 | P-1A2B V-0123456789 |\n"
            "| D-4 | 2026-11-08 | requirements | 加索引 | 本地会话里问的 | owner |\n"
            "| D-5 | 2026-11-08 | build | 测试全过 | verify | check |\n"
            "| D-6 | 2026-11-08 | requirements | 先不做导出 | 产品说的 | product |\n"
            "| D-7 | 2026-11-08 | requirements | 用 Redis | 张三定的 | 张三 |\n"
            "| D-8 | 2026-11-08 | requirements | 跑批 | runner | brain-bot |\n")
    for with_trace in (True, False):
        mods = bk._state["mods"]
        saved = mods.pop("trace", None) if not with_trace else None
        try:
            rows = {d["id"]: (d["by"], d["who"]) for d in detail.decisions(text, "decisions.md", ["brain-bot"])}
        finally:
            if saved is not None:
                mods["trace"] = saved
        assert rows == {"D-1": ("agent", "agent"), "D-2": ("brain", "T-PAY-1-2, P-PAY-1-1"), "D-3": ("person", "P-1A2B"),
                        "D-4": ("person", "owner"), "D-5": ("check", "check"), "D-6": ("unclassified", None),
                        "D-7": ("unclassified", None), "D-8": ("agent", "brain-bot")}, (with_trace, rows)


@needs_brainkit
def test_the_bridges_change_description_note_is_none_of_its_status_notes(decisions):
    """brain-kit 48b6b97: the bridge posts runs/<KEY>/MR.md as a 「变更说明」 comment before an acceptance question. It is
    no question, answer or status note, whatever the run wrote in MR.md (here: a question's first line, a delivery)."""
    clarify = {"question": "要不要人工审核？", "options": [{"id": "A", "text": "要"}]}
    head = ask(decisions, "D-1", clarify, ["alice"], "clarify")
    md = "## PAY-3 · 退款\n%s\nD-1 已收到 @alice 的回答：A，已送回 RUN-PAY-3-1（凭证 V-0123456789）。\n" % head.split("\n")[0]
    desc = decisions.description_note("PAY-3", "runs", SHA, md.encode()) if hasattr(decisions, "description_note") \
        else "**变更说明**（`runs/PAY-3/MR.md`）\n\n" + md
    notes = [note(1, head), note(2, desc), note(3, "**变更说明**：run 没有写 `runs/PAY-3/MR.md`（提交 a1b2c3d4e5f6）。")]
    got = mrinfo.parse_notes(notes, bridge_user="brain-bridge")
    assert [(q["id"], q["state"], q["answer"]) for q in got["questions"]] == [("D-1", "open", None)]
    assert got["rejected_reason"] is None


def test_a_runner_run_accepted_and_done_waits_for_its_owner_to_merge():
    """MR !6: after the RELEASE approval and the session's last push the pages said 运行机在跑. On the team runner the
    ledger's notice that the MR heard it can be merged (team/runwatch.py) makes the row 等合并, on its owner by name;
    on a person's machine and in 全队交付 the MR's label ai-ready-to-merge does, on them (你) or on the owner; the
    merge ends it as before."""
    relay = mod("team.relay")
    r = {"state": "", "state_label": "", "waits": {}, "open_questions": [], "owner": "alice"}
    told = deliveries.team_note({"key": "ready:RUN-PAY-1-1", "state": "told", "updated": "2026-11-23T08:30:00Z"})
    accepted = [{"id": "D-9", "state": "delivered", "kind": "acceptance", "answer": "approve"}]
    deliveries.team_classify(r, {"state": "dispatched", "run_id": "RUN-PAY-1-1"}, accepted, {"status": "answered"},
                             notes=[told])
    w = r["waits"]
    assert (r["state"], r["state_label"], w["who"], w["do"], w["where"]) == ("to_merge", "等合并", "people", "merge", "mr")
    assert w["text"] == "验收通过了：等 alice 在 GitLab 上合并" and w["since"] is not None
    assert relay.on_names(r, None, {}) == ["alice"] and deliveries.flow_stage(dict(r, lean={}, mr=None)) == "发布 · 验收"
    r = {"state": "", "state_label": "", "waits": {}, "open_questions": [], "owner": "alice"}
    deliveries.team_classify(r, {"state": "dispatched", "run_id": "RUN-PAY-1-1"}, accepted, {"status": "answered"})
    assert r["state"] == "running"          # accepted, its session still recording it: not said before the MR is
    cfg = {"handoff_label": "ai-handoff", "running_label": "ai-running", "rejected_label": "ai-handoff-rejected"}
    f = {"run": {"handoff": {"local_head": "a" * 40}}, "tip": "b" * 40, "park": {"status": "answered"}, "approvals": [],
         "claim": None, "owner": "alice"}
    for me, who, text in (("alice", "you", "验收通过了：等你在 GitLab 上合并"), ("bob", "people", w["text"]),
                          (None, "people", w["text"])):
        row = {"state": "", "state_label": "", "waits": {}}
        mr = {"state": "opened", "labels": ["ai-ready-to-merge"], "sha": "b" * 40, "questions": []}
        deliveries.classify(row, f, mr=mr, slot=None, cfg=cfg, me=me, bot_commits=3)
        assert (row["state"], row["waits"]["who"], row["waits"]["do"], row["waits"]["text"]) == (
            "to_merge", who, "merge", text), (me, row)
    row = {"state": "", "state_label": "", "waits": {}}
    deliveries.classify(row, f, mr={"state": "merged", "labels": ["ai-ready-to-merge"], "sha": "b" * 40, "questions": []},
                        slot=None, cfg=cfg, me="alice", bot_commits=3)
    assert row["state"] == "merged"


@pytest.mark.parametrize("label", ["", "merge-me"], ids=["no-label", "renamed"])
def test_a_runner_run_accepted_and_done_waits_to_merge_whatever_kit_json_calls_its_label(decisions, label):
    """kit.json accepted_label renames the label the bridge puts on a run it finished, or ("") asks for none: then
    only running_label comes off. On a person's machine and in 全队交付 the MR says 等合并 by kit.json's label, or by
    the bridge's note that it can be merged (also when GitLab did not let it change the labels), where it said
    运行机在跑 by the bot's commits."""
    ready = getattr(decisions, "READY", mod("team.runwatch").READY) % (
        "RUN-PAY-1-1", "a" * 12, "Q-1", "V-0123456789", "b" * 12, "@alice")
    cfg = {"handoff_label": "ai-handoff", "running_label": "ai-running", "rejected_label": "ai-handoff-rejected",
           "accepted_label": label}
    f = {"run": {"handoff": {"local_head": "a" * 40}}, "tip": "b" * 40, "park": {"status": "answered"}, "approvals": [],
         "claim": None, "owner": "alice"}
    told = mrinfo.parse_notes([note(1, "AI 已接手 RUN-PAY-1-1"), note(2, ready)], bridge_user="brain-bridge")["runner"]
    cases = [([], told)] + ([([label], None)] if label else [])
    for labels, runner in cases:
        row = {"state": "", "state_label": "", "waits": {}}
        mr = {"state": "opened", "labels": labels, "sha": "b" * 40, "questions": [], "runner": runner}
        deliveries.classify(row, f, mr=mr, slot=None, cfg=cfg, me="alice", bot_commits=3)
        assert (row["state"], row["waits"]["who"], row["waits"]["do"], row["waits"]["text"]) == (
            "to_merge", "you", "merge", "验收通过了：等你在 GitLab 上合并"), (labels, runner, row["waits"])


def test_a_session_that_ended_or_stopped_without_a_push_waits_on_people_until_the_next_push(decisions):
    """brain-kit 769efc7's watchdog tells the MR once when a run's session ended its turn without pushing (ENDED,
    ledger ended:<run>:<head12>), or stopped after it was told twice to go on (STOPPED, stopped:<run>:<head12>). The
    runner's row reads the ledger's notice while that head is the run's last one; a person's row and 全队交付's read
    the bridge's note on the MR while nothing was pushed after it. Each waits on people, in the bridge's words, not
    运行机在跑; a push ends it."""
    if not hasattr(decisions, "ENDED"):
        pytest.skip("brain-kit before 769efc7")
    head = "a" * 40
    run = {"run_id": "RUN-PAY-1-1", "state": "dispatched", "last_sha": head, "owner": "alice"}
    texts = {}
    for kind in ("ended", "stopped"):
        notices = [{"key": "%s:RUN-PAY-1-1:%s" % (kind, head[:12]), "run_id": "RUN-PAY-1-1", "state": "told",
                    "created": "2026-11-25T00:00:00Z", "updated": "2026-11-25T00:00:00Z"}]
        notes = deliveries.notices_by_run(notices, [], [run]).get("RUN-PAY-1-1", [])
        assert [n["kind"] for n in notes] == [kind], (kind, notes)
        r = {"key": "PAY-1", "owner": "alice"}
        deliveries.team_classify(r, run, [], None, notes=notes, now=0, stall_s=900)
        assert (r["state"], r["waits"]["who"], r["waits"]["text"]) == ("running", "people", notes[0]["text"]), r
        assert "KiroCrew" in notes[0]["text"] and "推送" in notes[0]["text"], notes[0]["text"]
        texts[kind] = notes[0]["text"]
        pushed = dict(run, last_sha="b" * 40)
        assert deliveries.notices_by_run(notices, [], [pushed]) == {}, kind
    assert texts["ended"] != texts["stopped"]
    on_mr = {"ended": decisions.ENDED % ("RUN-PAY-1-1", head[:12], "run-pay-1-1", "2026-11-25 08:00",
                                         "，它最后说 没看懂需求，不继续"),
             "stopped": decisions.STOPPED % ("RUN-PAY-1-1", "run-pay-1-1", "2026-11-25 08:00", head[:12], 2)}
    cfg = {"handoff_label": "ai-handoff", "running_label": "ai-running", "rejected_label": "ai-handoff-rejected"}
    for kind, body in on_mr.items():
        runner = mrinfo.parse_notes([note(1, "AI 已接手 RUN-PAY-1-1"), note(2, body)], bridge_user="brain-bridge")["runner"]
        f = {"run": {"handoff": {"local_head": "c" * 40}}, "tip": head, "park": None, "approvals": [], "claim": None,
             "owner": "alice", "tip_at": mod("lean_view").epoch("2026-11-08T10:00:00Z")}
        row = {"state": "", "state_label": "", "waits": {}}
        mr = {"state": "opened", "labels": ["ai-running"], "sha": head, "questions": [], "runner": runner}
        deliveries.classify(row, f, mr=mr, slot=None, cfg=cfg, me="alice")
        assert (row["state"], row["waits"]["who"], row["waits"]["text"]) == ("running", "people", texts[kind]), (
            kind, runner, row["waits"])
        row = {"state": "", "state_label": "", "waits": {}}
        deliveries.classify(row, dict(f, tip_at=mod("lean_view").epoch("2026-11-08T11:00:00Z")), mr=mr, slot=None, cfg=cfg,
                            me="alice")
        assert (row["state"], row["waits"]["text"]) == ("running", "运行机在跑"), (kind, row["waits"])


def test_asking_is_a_question_not_on_the_mr_yet():
    """brain-kit 72b278e: 'asking' (one bridge process posting the question right now) is like 'posting'."""
    r = {"state": "", "state_label": "", "waits": {}, "open_questions": []}
    deliveries.team_classify(r, {"state": "dispatched"}, [{"id": "D-4", "state": "asking", "kind": "clarify"}], None)
    assert (r["state"], r["waits"]["who"], r["open_questions"]) == ("parked", "bridge", [])
    assert "asking" in deliveries.NOT_POSTED and "posting" in deliveries.NOT_POSTED


def test_a_hand_over_without_its_label_is_said_to_be_nothing_handed_over():
    """Person mode: run.json has the hand-over, the branch tip is the hand-over commit, the MR (at that tip) carries no
    hand-over, running or rejected label: nothing was handed over (`brain handoff` exits 1 then, 72b278e)."""
    cfg = {"handoff_label": "ai-handoff", "running_label": "ai-running", "rejected_label": "ai-handoff-rejected"}
    f = {"run": {"handoff": {"local_head": "a" * 40}}, "tip": "b" * 40, "park": None, "approvals": [], "claim": None}

    def state(labels, sha="b" * 40, at_handover=True, mr_state="opened"):
        row = {"state": "", "state_label": "", "waits": {}}
        mr = {"state": mr_state, "labels": labels, "sha": sha, "questions": []}
        deliveries.classify(row, f, mr=mr, slot=None, cfg=cfg, at_handover=at_handover)
        return row["state"], row["waits"]["who"], row["waits"]["text"], row["waits"]["raw"]

    st, who, text, raw = state([])
    assert (st, who) == ("handed_over", "you") and "没有交接标签" in text and "什么也没交出去" in text
    # the command to hand over again is under 细节, never in the sentence (REST-29)
    assert "brain handoff" not in text and "brain handoff" in raw and "ai-handoff" in raw
    assert state(["ai-handoff"])[:2] == ("handed_over", "bridge")            # labelled: the bridge looks at it
    assert state(["ai-running"])[:2] == ("running", "runner")
    assert state([], at_handover=False)[:2] == ("handed_over", "bridge")     # the runner's work on top: not said
    assert state([], sha="c" * 40)[:2] == ("handed_over", "bridge")          # an MR read before the push: not said
    assert state([], mr_state="merged")[0] == "merged"


def test_commit_dates_and_how_a_run_was_merged_in_the_timeline():
    """brain-kit 72b278e: a commit's "at" is its author date, committed_at the committer date (shown when they differ);
    merged_at.how in words (an unknown one as it is)."""
    detail = mod("detail")
    t = {"actions": {"commits": [
        {"sha": "1" * 40, "at": "2026-11-09T01:00:00Z", "committed_at": "2026-11-09T01:00:00Z", "by": "person"},
        {"sha": "2" * 40, "at": "2026-11-09T01:05:00Z", "committed_at": "2026-11-09T02:30:10Z", "by": "bot"}]},
        "outcome": {"merged_at": {"value": "2026-11-09T03:00:00Z", "commit": "3" * 40,
                                  "how": "squash merge (the branch is still here)"}}}
    items = {i["detail"].split(" ")[0]: i for i in detail.trace_timeline(t) if i["kind"] in ("commit", "merge")}
    assert items["1" * 12]["detail"] == "1" * 12
    assert items["2" * 12]["detail"] == "%s · 提交于 2026-11-09 02:30Z" % ("2" * 12) and items["2" * 12]["label"] == "运行机提交"
    assert items["3" * 12]["detail"] == "%s （压缩成一个提交合并（分支还在））" % ("3" * 12)
    t["outcome"]["merged_at"]["how"] = "a new way"
    assert any(i["detail"] == "%s （a new way）" % ("3" * 12) for i in detail.trace_timeline(t))


def test_the_timeline_signs_the_owners_own_acts_as_the_owner():
    """DETAIL-20: what was done on the owner's side before the hand-over (an approval line typed in their own session,
    the run branch's commits) is the owner's, as 运行过程 says 「你批准了需求」: signed owner (the page says 你 to them),
    and so is any later act of the same pseudonym; someone answering on the MR, or a push after the hand-over by another
    pseudonym, stays as brain-kit names them."""
    detail = mod("detail")
    me, other = "G-A29056", "G-77B0C1"
    t = {"owner": "alice",
         "humans": [{"at": "2026-11-09T01:00:00Z", "kind": "approval", "what": "REQUIREMENTS", "who": me,
                     "channel": "local", "after_handover": False},
                    {"at": "2026-11-09T03:00:00Z", "kind": "answer", "what": "clarify", "who": "P-7C1D", "channel": "bridge",
                     "after_handover": True},
                    {"at": "2026-11-09T03:10:00Z", "kind": "push_after_handover", "what": "code", "who": other,
                     "channel": "git", "after_handover": True},
                    {"at": "2026-11-09T03:20:00Z", "kind": "push_after_handover", "what": "records", "who": me,
                     "channel": "git", "after_handover": True}],
         "actions": {"commits": [{"sha": "1" * 40, "at": "2026-11-09T02:00:00Z", "by": "person", "who": me, "after_handover": False},
                                 {"sha": "2" * 40, "at": "2026-11-09T02:30:00Z", "by": "bot", "who": None, "after_handover": True}],
                     "handovers": [{"at": "2026-11-09T02:10:00Z", "kind": "requested", "by": "alice", "commit": "1" * 40}]}}
    who = [(i["label"], i["who"]) for i in detail.trace_timeline(t)]
    assert who == [("批准需求", detail.OWNER), ("提交", detail.OWNER), ("交接", detail.OWNER), ("运行机提交", None),
                   ("回答了澄清问题", "P-7C1D"), ("交接后有人推了代码", other), ("交接后有人改了记录", detail.OWNER)]
    # an older brain-kit without the hand-over facts names nobody the owner
    assert all(i["who"] != detail.OWNER for i in detail.trace_timeline({"humans": [{"kind": "approval", "who": me}]}))


def test_the_timeline_says_what_happened_in_words_never_the_record_codes():
    """REST-29: no 「verify 通过」, 「park：clarify（waiting）」, 「Lean 拦下（inception）」, 「D-1 delivered」 or 「桥：bridge
    accepted」 on 需求现状's timeline; the board's words for the same records."""
    detail, lv = mod("detail"), mod("lean_view")
    t = {"checks": {"verify": [{"at": "2026-11-09T01:00:00Z", "ok": False}]},
         "stages": [{"id": "functional-design/refund-api", "state": "done", "at": "2026-11-09T00:05:00Z"}],
         "actions": {"blocked": [{"at": "2026-11-09T00:10:00Z", "gate": "inception", "path": "src/pay/api.py"}],
                     "questions": [{"at": "2026-11-09T00:20:00Z", "kind": "clarify", "status": "waiting"},
                                   {"at": "2026-11-09T00:30:00Z", "kind": "clarify", "status": "answered"}],
                     "handovers": [{"at": "2026-11-09T02:00:00Z", "kind": "bridge accepted", "run_id": "RUN-PAY-1-1"}]},
         "decisions": [{"source": "bridge", "id": "D-1", "state": "delivered", "at": "2026-11-09T03:00:00Z", "choice": "A"}]}
    labels = [i["label"] for i in detail.trace_timeline(t)]
    assert labels == ["功能设计：完成（refund-api）", "Lean 拦下了一个不该做的改动：需求和设计还没批", "停下问人：澄清", "澄清的问题回答了，接着做", "自动检查没过",
                      "桥接手了", "D-1 回答了，桥签好送回运行机"]
    ledger = [{"event": "BLOCKED", "data": {"gate": "records", "path": "aidlc-docs/x/audit.md"}, "ts": "2026-11-09T00:00:00Z"},
              {"event": "APPROVED", "data": {"kind": "REQUIREMENTS"}, "ts": "2026-11-09T00:01:00Z"},
              {"event": "VERIFY", "data": {"ok": True}, "ts": "2026-11-09T00:02:00Z"}]
    assert [i["label"] for i in lv.stage_events(ledger)] == ["Lean 拦下了一个不该做的改动：记录文件只能由 Lean 自己写", "批准需求",
                                                             "自动检查通过"]


def test_evaluate_notes_say_which_runs_wait_for_their_merge():
    """brain-kit 72b278e: an unmerged run whose acceptance was rejected is autonomy's "wrong_open" (it waits for its
    merge and 14 days); one already in delivery's wrong_open is not listed twice."""
    data = {"autonomy": {"value": [1, 2], "rule": "", "runs": [
        {"key": "PAY-3", "correct": "wrong_open", "status": "pending"},
        {"key": "PAY-4", "correct": "wrong_open", "status": "pending"},
        {"key": "PAY-5", "correct": "correct", "status": "counted"}]},
        "delivery": {"value": [1, 1], "rule": "", "wrong_open": ["PAY-4"]},
        "cost": {"note": "--credits 只有一条记录，却有 6 个需求：不知道是谁的，没有算给任何一个（请按 run 号或需求号给）"},
        "review_queue": [{"key": "PAY-9", "reasons": [
            {"rule": "verify_fail_rounds", "text": "verify 失败 3 次（≥2）"},
            {"rule": "state_unknown", "text": "桥不知道派单成没成（send_unknown）：去 KiroCrew 看 slot"},
            {"rule": "stuck", "text": "30 小时没有进展（最后一次 2026-11-08T01:00:00Z，≥24 小时算停住）：run 没接着做（park.json "
                                      "还在等：去 KiroCrew 看 slot）"},
            {"rule": "question_problem", "text": "桥上的问题没走通：D-2 作废（void）"},
            {"rule": "outside_judgment", "text": "判断点之外有人介入 2 次（push_after_handover）"},
            {"rule": "acceptance_rejected", "text": "验收被驳回 1 次"}]}],
        "skipped": [{"key": "PAY-1", "why": "runs/PAY-1/run.json is not valid JSON"}]}
    mods = bk._state["mods"]
    saved = mods.get("evaluate")
    mods["evaluate"] = type("FakeEvaluate", (), {"collect": staticmethod(lambda *a, **k: data)})
    try:
        view, _ = deliveries.evaluate("/nowhere", {}, None, None)
    finally:
        if saved is None:
            mods.pop("evaluate", None)
        else:
            mods["evaluate"] = saved
    assert view["available"] is True
    assert "已知有问题、14 天还没满（满了再算进交付正确率）：PAY-4" in view["notes"]
    assert "已知有问题、还没合并（验收被退回过；合并满 14 天才算进自主度）：PAY-3" in view["notes"]
    # OVERVIEW-20: every note says what to do, brain-kit's own words under 细节
    assert view["notes"] == [x["text"] for x in view["note_rows"]] and all(x["todo"] for x in view["note_rows"])
    assert view["note_rows"][0]["text"] == "花费只有一个总数，却有 6 个需求：分不出是谁的，没有算给任何一个"
    assert view["note_rows"][0]["raw"].startswith("--credits 只有一条记录")
    # REST-29: the review queue's reasons and the skipped run in words
    assert view["queue"][0]["reasons"] == [
        "自动检查没过 3 次（2 次就要人看一眼）", "不知道运行机收没收到这次派单",
        "30 小时没有进展（最后一次 %s，≥24 小时算停住）：运行机没接着做（它的问题还在等：去 KiroCrew 看一下它的会话）" % time.strftime(
            "%m-%d %H:%M", time.localtime(1794099600)),
        "桥上的问题没走通：D-2 作废", "判断点之外有人介入 2 次（交接后推代码）", "验收被退回 1 次"]
    # OVERVIEW-20: a run to look at again says what to do too, each rule's once (real DEMO-1/3: 29 小时没有进展)
    todo = view["queue"][0]["todo"]
    assert todo.startswith(deliveries.QUEUE_TODO["verify_fail_rounds"] + "；" + deliveries.QUEUE_TODO["state_unknown"])
    assert deliveries.QUEUE_TODO["stuck"] in todo and todo.count(deliveries.QUEUE_TODO["stuck"]) == 1
    assert not re.search(r"[A-Za-z_]{5,}", view["queue"][0]["todo"].replace("KiroCrew", "").replace("Brain", ""))
    assert set(deliveries.QUEUE_TODO) >= {"stuck", "closed_unmerged", "runner_failed", "state_unknown", "merge_not_here",
                                         "question_problem", "not_readable", "acceptance_rejected", "reverted_or_hotfixed",
                                         "verify_fail_rounds", "repeat_corrections", "stale_citations",
                                         "outside_judgment", "cost_outlier"}     # brain-kit evaluate.py's rules
    assert view["skipped"] == [{"key": "PAY-1", "why": "它的开工记录读不了", "raw": "runs/PAY-1/run.json is not valid JSON"}]


def test_review_findings_are_listed_per_file():
    intake = mod("intake")
    part = "请你确认 2 处（可能是人名或密码，也可能只是普通的词，没打码；是人名或密码就改原文再交）：「对接人：张三李四」、「密码是 …」"
    findings = ["- **D01 需求.md**：个人信息（已打码） phone×1；%s；隐藏内容 1 处（移到 extras/hidden.md）" % part,
                "- **D02 b.md**：无", "- **D03 c.md**：%s" % part.replace("2 处", "1 处").split("、")[0]]
    assert intake.review_items(findings) == ["D01 需求.md：" + part,
                                             "D03 c.md：" + part.replace("2 处", "1 处").split("、")[0]]


def test_every_row_says_whose_turn_the_step_where_and_since_when():
    """One judgment of whose turn it is (UI问题清单 #1), read by 待办, the badges, the overview's lanes and the board:
    each state carries who, the step, where it is taken and since when (the claim, the moment the session went idle,
    the question on the MR), never "now"."""
    lv = mod("lean_view")
    cfg = {"default_branch": "main", "rejected_label": "ai-handoff-rejected", "running_label": "ai-running",
           "handoff_label": "ai-handoff"}
    claim = {"owner": "alice", "title": "退款", "created_at": "2026-11-09T00:51:25Z"}

    def row_of(f, me="alice", **kw):
        f = dict({"key": "PAY-1", "owner": "alice", "claim": claim, "approvals": [], "park": None,
                  "stages": lv.stages(f.get("events") or [])}, **f)
        row = deliveries.base_row("r1", f)
        deliveries.classify(row, f, cfg=cfg, me=me, now=1794186500.0, **dict({"mr": None, "slot": None}, **kw))
        return row["state"], row["waits"]

    st, w = row_of({})
    assert (st, w["who"], w["do"], w["where"], w["text"]) == ("claimed", "you", "start", "app", "已认领，还没开工")
    assert w["since"] == lv.epoch("2026-11-09T00:51:25Z")
    _, w = row_of({}, me="bob")
    assert (w["who"], w["do"], w["text"]) == ("people", "start", "等 alice 开工")
    _, w = row_of({"owner": None, "claim": dict(claim, owner=None)})     # filed for others: not yours until you start it
    assert (w["who"], w["do"], w["text"]) == ("people", "start", "待认领：谁开工就归谁")

    run = {"intent": "261109-pay-1-refund", "branch": "ai/alice/PAY-1-refund"}
    ev = [{"event": "STAGE_COMPLETED", "data": {"stage": "requirements"}, "ts": "2026-11-09T01:00:00Z", "_at": 1.0}]
    idle = {"busy": False, "awaiting": False, "last_activity": 1794186428.5}
    st, w = row_of({"run": run, "events": ev, "worktree": "/w"}, slot=idle)
    assert (st, w["who"], w["do"], w["where"], w["since"]) == ("local", "you", "reply", "session", 1794186428.5)
    assert w["text"] == "需求分析做完了，下一步是用户故事：在会话里让它接着做"
    _, w = row_of({"run": run, "events": ev, "worktree": "/w"}, slot=dict(idle, busy=True))
    assert (w["who"], w["do"], w["where"]) == ("agent", "none", None) and w["text"] == "AI 在做「用户故事」"
    approval = {"kind": "REQUIREMENTS", "state": "pending", "line": "approve REQUIREMENTS 1a2b3c4d", "at": 1794186000.0}
    # a session whose last message KiroCrew has not reported yet went quiet no earlier than its last recorded step,
    # as the board says it
    late = [dict(ev[0], _at=1794186450.0)]
    _, w = row_of({"run": run, "events": late, "worktree": "/w", "tip_at": 1794186440.0}, slot=idle)
    assert (w["do"], w["since"]) == ("reply", 1794186450.0)
    _, w = row_of({"run": run, "approvals": [approval]}, slot=idle)
    assert (w["do"], w["where"], w["line"], w["since"]) == ("approve", "session", approval["line"], 1794186000.0)

    handed = dict(run, handoff={"local_head": "a" * 40})
    acc = {"state": "opened", "labels": ["ai-running"], "questions": [
        {"id": "D-3", "kind": "acceptance", "state": "open", "lean_request": "RELEASE 0c9a7e21", "at": "2026-11-09T02:00:00Z"}]}
    st, w = row_of({"run": handed}, mr=acc)
    assert (st, w["who"], w["do"], w["where"]) == ("acceptance", "product", "accept", "mr")
    assert w["text"] == "等产品在 MR 上验收 D-3（approve / reject）" and w["since"] == lv.epoch("2026-11-09T02:00:00Z")
    plan = {"state": "opened", "labels": [], "questions": [
        {"id": "D-4", "kind": "plan", "state": "open", "lean_request": "PLAN 5d1e7a90"}]}
    _, w = row_of({"run": handed, "park": {"status": "waiting", "kind": "plan", "ask": "owner"}}, mr=plan)
    assert (w["who"], w["do"], w["where"], w["text"]) == ("you", "answer", "mr", "等你在 MR 上回答 D-4（approve / reject）")

    merged = {"run": run, "merged": True, "merged_at": 1794186000.0,
              "decisions_text": "```brain-proposal\nfile: TECH\n---\n对账按自然日。\n```\n"}
    st, w = row_of(merged)
    assert (st, w["who"], w["do"], w["where"]) == ("merged", "you", "write_back", "app")
    assert w["text"] == "已合并，有 1 条新知识等你回写 Brain"
    _, w = row_of(merged, reflected=True)
    assert (w["who"], w["do"], w["since"]) == ("nobody", "watch", 1794186000.0) and "观察合并后的 14 天" in w["text"]
    _, w = row_of(merged, me="bob")          # someone else's merge: its write-back is theirs
    assert (w["who"], w["do"], w["text"]) == ("people", "write_back", "已合并，有 1 条新知识等 alice 回写 Brain")

    # built and verified, no review yet: the reply is the review in a new session (开审查会话), said by a flag too
    built = [{"event": e, "data": {"stage": st}, "ts": "2026-11-09T01:00:00Z", "_at": 1.0} for e, st in (
        ("STAGE_COMPLETED", "requirements"), ("STAGE_COMPLETED", "code-generation"), ("STAGE_COMPLETED", "build-and-test"))]
    _, w = row_of({"run": run, "events": built, "worktree": "/w"}, slot=idle)
    assert (w["do"], w["review"]) == ("reply", True) and "先开一个新会话做审查" in w["text"]
    _, w = row_of({"run": run, "events": built, "worktree": "/w", "review": {"at": None}}, slot=idle)
    assert (w["do"], w["review"]) == ("reply", False) and "回会话让它接着发布" in w["text"]
    _, w = row_of({"run": run, "events": ev, "worktree": "/w"}, slot=idle)
    assert w["review"] is False


def test_todo_lists_what_waits_for_you_the_way_the_rows_say_it():
    """待办 is every row waiting for you (REST-1): an idle session (open it), a claim not started (开工); a question
    for the product is not yours. The badge counts the same items."""
    todo = mod("todo")

    def entry(key, who, do, state="local", text="t", session=None, since=None):
        row = {"repo": "r1", "key": key, "title": key, "state": state, "mr": None, "updated_at": 5.0,
               "waits": deliveries.waits(who, do, text, since=since)}
        return {"row": row, "facts": {}, "own": True, "has_session": bool(session), "can_post": False, "mr": None,
                "session": session}

    sess = {"slot": "s1", "title": "PAY-1", "url": "/chat?sid=s1"}
    got = todo.build([entry("PAY-1", "you", "reply", text="下一步是发布", session=sess, since=9.0),
                      entry("PAY-2", "you", "start", state="claimed", text="已认领，还没开工"),
                      entry("PAY-3", "product", "accept", state="acceptance"),
                      entry("PAY-4", "agent", "none"), entry("PAY-5", "people", "start", state="claimed")],
                     team=False, crew_rows=[])
    assert [(i["kind"], i["key"], i["text"]) for i in got["items"]] == [("reply", "PAY-1", "下一步是发布"),
                                                                      ("start", "PAY-2", "已认领，还没开工")]
    assert got["items"][0]["session"] == sess and got["items"][0]["since"] == 9.0 and got["items"][1]["since"] == 5.0


def test_a_refused_hand_over_in_todo_says_the_reasons_own_todo_and_keeps_the_bridges_words():
    """REST-12: a 接手被拒 card says each reason's own 做什么 (problems.REASON_RULES), not only a generic line, and the
    bridge's words (with the 做法) are on the item for its 细节, as the board has them."""
    todo = mod("todo")
    raws = ["label 'ai-handoff' was added by bob, not by the branch owner alice", "brain_commit 0123456789ab does not exist"]
    why, raw = mod("problems").reasons_text(raws)
    mr = {"state": "opened", "labels": ["ai-handoff-rejected"], "questions": [], "rejected_reason": why, "rejected_raw": raw,
          "rejected_todo": mod("problems").reasons_todo(raws), "rejected_at": "2026-11-09T02:00:00Z"}
    f = {"key": "PAY-7", "owner": "alice", "claim": {"owner": "alice", "title": "t"}, "approvals": [], "park": None,
         "run": {"intent": "i", "branch": "ai/alice/PAY-7-x", "handoff": {"local_head": "a" * 40}}, "stages": []}
    row = deliveries.base_row("r1", f)
    deliveries.classify(row, f, cfg={"rejected_label": "ai-handoff-rejected"}, me="alice", now=1794186500.0, mr=mr, slot=None)
    assert row["state"] == "rejected" and row["waits"]["todo"] == "让 alice 自己交接（交接时会打标签）；让这个分支跟上默认分支的最新版，再交接一次"
    (item,) = todo.build([{"row": row, "facts": f, "own": True, "has_session": False, "can_post": False, "mr": mr,
                           "session": None}], team=False, crew_rows=[])["items"]
    assert item["kind"] == "handoff_rejected" and item["todo"] == row["waits"]["todo"]
    assert item["raw"].startswith("label 'ai-handoff' was added by bob") and "做法：git rebase <默认分支>" in item["raw"]
    assert not re.search(r"label|brain_commit|rebase|ai-handoff|git ", item["text"] + item["todo"]), item


def test_a_hand_over_whose_push_failed_is_in_todo_with_its_words():
    """The hand-over commit is on this machine only (its push failed): 待办 lists it (交接没推上去), says what
    happened and how to do it in a terminal, as the row does; its button is on 需求现状."""
    todo = mod("todo")
    f = {"key": "PAY-8", "owner": "alice", "claim": {"owner": "alice", "title": "t"}, "approvals": [], "park": None,
         "run": {"intent": "i", "branch": "ai/alice/PAY-8-x", "handoff": {"local_head": "a" * 40}}, "stages": [],
         "tip_at": 7.0}
    row = deliveries.base_row("r1", f)
    deliveries.classify(row, f, cfg={}, me="alice", now=1794186500.0, mr=None, slot=None, pushed=False)
    assert (row["state"], row["waits"]["do"]) == ("local", "push_handoff"), row["waits"]
    (item,) = todo.build([{"row": row, "facts": f, "own": True, "has_session": False, "can_post": False, "mr": None,
                           "session": None}], team=False, crew_rows=[])["items"]
    assert item["kind"] == "handoff_unpushed" and item["key"] == "PAY-8" and item["since"] == 7.0, item
    assert item["text"] == deliveries.NOT_PUSHED and item["raw"] == deliveries.NOT_PUSHED_RAW, item


def test_team_todo_says_a_runner_question_as_the_detail_does_its_kind_in_words():
    """Team 待办's question cards said 「design」 / 「acceptance」: the ledger has no kind_label. They are the ones
    需求现状 shows for the same decisions (detail.ledger_questions)."""
    todo, detail = mod("todo"), mod("detail")
    url = "https://gl.example/grp/repo/-/merge_requests/5"
    decs = [{"id": "D-2", "kind": "design", "state": "open", "created": "2026-11-09T01:00:00Z", "run_id": "RUN-PAY-4-1"},
            {"id": "D-3", "kind": "acceptance", "state": "open", "lean_request": "RELEASE 0c9a7e21", "run_id": "RUN-PAY-4-1"}]
    row = {"repo": "runner", "key": "PAY-4", "title": "对账单按商户拆分", "state": "parked", "mr": {"url": url},
           "updated_at": 5.0, "waits": deliveries.waits("people", "answer", "等人在 MR 上回答 D-2（设计）")}
    got = todo.build([{"row": row, "decisions": decs, "mr_url": url}], team=True, crew_rows=[])["items"]
    assert [(i["kind"], i["title"], i["question"]["kind_label"]) for i in got] == [
        ("question", "对账单按商户拆分", "设计"), ("acceptance", "对账单按商户拆分", "验收")]
    assert [i["question"] for i in got] == detail.ledger_questions(decs, url)


def test_the_eval_queue_says_what_people_did_in_words():
    """brain-kit's reasons name an act by its code name in brackets: a person sees the act (OVERVIEW-19)."""
    assert deliveries.acts_in_words("判断点之外有人介入 2 次（push_after_handover）") == "判断点之外有人介入 2 次（交接后推代码）"
    assert deliveries.acts_in_words("判断点之外有人介入 2 次（allow_test_change、platform_merge）") == \
        "判断点之外有人介入 2 次（允许改验收测试、平台上的手动操作）"
    assert deliveries.acts_in_words("验收被驳回 1 次（RELEASE）") == "验收被驳回 1 次（RELEASE）"


def test_what_an_older_app_wrote_is_read_in_words(tmp_path):
    """The app's own record is said in words (REST-29): an older app wrote the command it ran and the session's slot
    name; they are read back the way it writes them now."""
    st = mod("store").Store(tmp_path)
    (tmp_path / "r1-DEMO-1.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in (
        {"at": "2026-11-09T00:29:34Z", "kind": "app", "label": "开了 brain-dev 会话", "detail": "brain-r1-demo-1-1-4115，信任这个会话"},
        {"at": "2026-11-09T00:51:05Z", "kind": "app", "label": "brain reflect --apply：成功", "detail": "brain/DEMO-1-reflect-1"},
        {"at": "2026-11-09T00:52:05Z", "kind": "app", "label": "brain reflect --apply --push：失败", "detail": None})) + "\n", encoding="utf-8")
    st.append("r1-DEMO-1", "app", "开了审查会话", None)
    assert [(e["label"], e["detail"]) for e in st.events("r1-DEMO-1")] == [
        ("开了本机会话", "工具调用不用逐个批准"), ("回写 Brain：成功", "brain/DEMO-1-reflect-1"), ("回写 Brain 并推送：失败", None),
        ("开了审查会话", None)]


@needs_brainkit
def test_a_decision_says_which_question_asked_in_the_session_it_answers():
    """DETAIL-16 (real DEMO-1, DEMO-3): the AI asked Q1…Q3 straight in the session; decisions.md records the answers,
    in the decision (「（Q1 选 A）」) or in its why (「Q2 答"按推荐"」). Each row says which."""
    if not bk.load(str(BRAINKIT))["ok"]:
        pytest.skip("brain-kit checkout not found")
    detail = mod("detail")
    text = ("| ID | Date | Stage | Decision | Why | Who |\n|---|---|---|---|---|---|\n"
            "| D-1 | 2026-11-09 | requirements | 用乘号（Q1 选 A） | 用户要的 | owner |\n"
            "| D-2 | 2026-11-09 | requirements | 小数照常算 | Q2 答\"按推荐\" | owner |\n"
            "| D-3 | 2026-11-09 | code-generation | 一行 return a * b | 跟 add 一样，不是 Q10x | agent |\n")
    rows = detail.decisions(text, "decisions.md", [])
    assert {d["id"]: d["asked"] for d in rows} == {"D-1": ["Q1"], "D-2": ["Q2"], "D-3": []}


def test_lean_s_own_stage_lines_are_said_in_words_and_the_agent_s_stay():
    """DETAIL-20 (real DEMO-3: 「构建测试：完成 · verify PASS: 1 check on code fingerprint 66bad1cf」): the notes Lean writes
    itself are said in Chinese, in the stages and in the timeline; what the agent wrote is its own and stays."""
    lean_view = mod("lean_view")
    agent = "Inputs: calc.py. Key finding: str * int does not raise"
    evs = [{"event": "STAGE_COMPLETED", "ts": "2026-11-09T01:%02d:00Z" % i, "_at": i, "seq": i, "data": d}
           for i, d in enumerate([{"stage": "reverse-engineering", "note": agent},
                                  {"stage": "build-and-test", "note": "verify PASS: 1 check on code fingerprint 66bad1cf"},
                                  {"stage": "release", "note": "RELEASE approved (sha 0c9a7e21)"}], 1)]
    notes = {s["id"]: s["note"] for s in lean_view.stages(evs) if s["state"] == "done"}
    assert notes == {"reverse-engineering": agent, "build-and-test": "自动检查通过（1 项）", "release": "发布审批通过了"}
    assert [i["detail"] for i in lean_view.stage_events(evs)] == [agent, "自动检查通过（1 项）", "发布审批通过了"]
    assert lean_view.say_note("verify PASS: 3 checks on code fingerprint 0123abcd") == "自动检查通过（3 项）"


def test_the_timeline_says_who_did_what_and_why_without_record_codes(tmp_path):
    """REST-29 on 需求现状's timeline, in the board's words: an answer without its D-n or choice is not 「回答 ：」;
    approve / reject in words; a refused approval line says why (Lean's check), not the check's code; a tool call by
    its kind; the bridge's refusal, a Lean request asked on the MR and a squash merge's note in words; no brain-kit
    module named when brain-kit cannot read the run."""
    detail, lv = mod("detail"), mod("lean_view")
    t = {"humans": [{"at": "2026-11-09T01:00:00Z", "kind": "answer", "what": "clarify", "who": "P-7C1D"},
                    {"at": "2026-11-09T01:01:00Z", "kind": "answer", "what": "acceptance", "decision": "D-2",
                     "choice": "approve", "voucher_id": "V-0123456789"},
                    {"at": "2026-11-09T01:02:00Z", "kind": "approval_refused", "what": "REQUIREMENTS", "check": "hash"},
                    {"at": "2026-11-09T01:03:00Z", "kind": "rejection", "what": "DESIGN"},
                    {"at": "2026-11-09T01:04:00Z", "kind": "platform_restart"}],
         "actions": {"blocked": [{"at": "2026-11-09T00:10:00Z", "gate": "plan", "tool": "execute_bash"}],
                     "questions": [{"at": "2026-11-09T00:20:00Z", "kind": "design", "status": "waiting",
                                    "lean_request": "DESIGN " + "a" * 8}],
                     "handovers": [{"at": "2026-11-09T02:00:00Z", "kind": "bridge rejected", "reason": "MR comes from a fork"}]},
         "decisions": [{"source": "bridge", "id": "D-3", "state": "answered", "at": "2026-11-09T03:00:00Z", "choice": "reject"}],
         "outcome": {"merged_at": {"value": "2026-11-09T04:00:00Z", "commit": "c" * 40, "how": "squash merge (the branch is still here)",
                                   "note": "the squash commit carries exactly the branch's changes"}}}
    said = [(i["label"], i["detail"]) for i in detail.trace_timeline(t)]
    assert said == [("Lean 拦下了一个不该做的改动：代码生成计划还没批", "跑命令"), ("停下问人：设计审批", None),
                    ("回答了澄清问题", None), ("回答 D-2：通过", "凭证 V-0123456789"),
                    ("批准的那一行没被接受（需求）", "那一行的编号和请求对不上（文件改过了，或者没带编号）"), ("退回设计", None),
                    ("在 KiroCrew 上手动操作了一次", None), ("桥拒绝接手", "MR 是从复制出去的仓库开的"), ("D-3 回答了", "退回"),
                    ("合并进默认分支", "%s （压缩成一个提交合并（分支还在）） 压缩出来的提交正好是分支的全部改动" % ("c" * 12))]
    ledger = [{"event": e, "data": dict(d, kind="REQUIREMENTS", sha256="b" * 64), "ts": "2026-11-09T00:0%dZ" % i}
              for i, (e, d) in enumerate((("APPROVAL_REQUESTED", {}), ("APPROVAL_REFUSED", {"check": "approvers"}),
                                          ("REJECTED", {})))]
    assert [(i["label"], i["detail"]) for i in lv.stage_events(ledger)] == [
        ("请求批准需求", None), ("批准的那一行没被接受（需求）", "批的人不在批准人名单里"), ("退回需求", None)]
    mods = bk._state["mods"]
    saved = mods.pop("trace", None)
    try:
        err = detail.timeline(str(tmp_path), {}, "PAY-1", ref=None, events=[])["error"]
    finally:
        if saved is not None:
            mods["trace"] = saved
    assert err.endswith("在设置里换新一点的 brain-kit") and not re.search(r"[A-Za-z]{4,}", re.sub(r"brain-kit|Lean", "", err))
    assert detail.NO_TOKENS == "KiroCrew 只报 credits，没有别的用量数"


def test_a_name_in_a_sentence_has_a_space_on_each_side():
    """「读的是demo 的 main 分支」 (OVERVIEW real data): a Latin name meets Chinese with a space, as the app writes it."""
    assert deliveries.spaced("等", "alice", "批准", "代码生成计划") == "等 alice 批准代码生成计划"
    assert deliveries.spaced("等", "你", "批准") == "等你批准"
    assert deliveries.approve_text({"kind": "PLAN", "unit": "refund-api"}, "alice").startswith("等 alice 批准 refund-api 的")
    assert deliveries.mr_ask("people", "设计", "D-2", approval=False, owner="carol") == "等 carol 在 MR 上回答 D-2（设计）"
    assert deliveries.branch_words([("demo", "main"), ("oms-brain", "master")]) == "demo 的 main 分支、oms-brain 的 master 分支"
