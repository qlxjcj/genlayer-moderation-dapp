# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
import json
from dataclasses import dataclass
from genlayer import *


@allow_storage
@dataclass
class Report:
    report_id: str
    reporter: str
    content_url: str
    reason: str
    status: str
    verdict: str
    ai_reasoning: str
    timestamp: str


@allow_storage
@dataclass
class Proposal:
    proposal_id: str
    proposer: str
    description: str
    new_rule_text: str
    category: str
    status: str
    yes_votes: u256
    no_votes: u256
    voters: str


class ModerationDAO(gl.Contract):
    reports: TreeMap[str, str]
    reputation: TreeMap[Address, u256]
    content_blacklist: TreeMap[str, str]
    constitution: str
    report_count: u256
    proposals: TreeMap[str, str]
    proposal_count: u256
    stakes: TreeMap[Address, u256]
    quorum: u256

    def __init__(self):
        self.quorum = 3
        self.constitution = json.dumps({
            "name": "GenLayer Content Moderation DAO",
            "version": "3.0",
            "rules": {
                "prohibited": [
                    "Hate speech or discrimination",
                    "Direct threats of violence",
                    "Non-consensual intimate content",
                    "Malware or phishing links",
                    "Impersonation with intent to defraud"
                ],
                "warning": [
                    "Misleading or false information",
                    "Excessive profanity without context",
                    "Spam or repetitive content"
                ],
                "safe": [
                    "Satire or parody clearly labeled",
                    "Educational or documentary content",
                    "News reporting from verified sources"
                ]
            },
            "reputation": {
                "reward_valid_report": 1,
                "penalty_invalid_report": 2,
                "appeal_window_seconds": 172800,
                "min_reputation_to_propose": 3,
                "stake_required": 5
            }
        })

    def _review_content(self, url: str, reason: str, rules_json: str) -> dict:
        def fetch_and_judge() -> str:
            try:
                content = gl.nondet.web.render(url)
            except Exception:
                content = "[CONTENT_UNAVAILABLE]"

            task = f"""
You are a decentralized content moderation jury. Review this content against community rules.

COMMUNITY RULES:
{rules_json}

REPORTED REASON:
{reason}

CONTENT:
{content[:4000]}

Respond ONLY in this JSON format:
{{
    "verdict": str,
    "violated_rule": str,
    "reasoning": str,
    "confidence": int
}}
"""
            result = gl.nondet.exec_prompt(task).replace("```json", "").replace("```", "")
            return json.dumps(json.loads(result), sort_keys=True)

        principle = "Validators must agree on the core verdict (VIOLATION/WARNING/CLEAR/INCONCLUSIVE) and identify the same violated rule category. Minor wording differences in reasoning are acceptable."
        result_json = json.loads(gl.eq_principle_prompt_comparative(fetch_and_judge, principle))
        return result_json

    def _is_duplicate(self, reporter: Address, url: str) -> bool:
        for v in self.reports.values():
            data = json.loads(v)
            if data["reporter"] == reporter.as_hex and data["content_url"] == url and data["status"] in ("PENDING", "IN_REVIEW"):
                return True
        return False

    def _within_appeal_window(self, report_timestamp: str) -> bool:
        rules = json.loads(self.constitution)
        window = rules["reputation"]["appeal_window_seconds"]
        now = int(str(gl.message.timestamp))
        then = int(report_timestamp)
        return (now - then) <= window

    @gl.public.write
    def submit_report(self, content_url: str, reason: str):
        sender = gl.message.sender_address
        if not content_url or not reason:
            raise Exception("URL and reason required")
        if self._is_duplicate(sender, content_url):
            raise Exception("Duplicate report: this URL already has a pending report from you")

        self.report_count += 1
        report_id = str(self.report_count)

        report = Report(
            report_id=report_id, reporter=sender.as_hex,
            content_url=content_url, reason=reason,
            status="PENDING", verdict="", ai_reasoning="",
            timestamp=str(gl.message.timestamp),
        )
        self.reports[report_id] = json.dumps(report.__dict__)

    @gl.public.write
    def process_report(self, report_id: str):
        report_data = json.loads(self.reports.get(report_id, "{}"))
        if not report_data:
            raise Exception("Report not found")
        if report_data["status"] != "PENDING":
            raise Exception("Report already processed")

        report_data["status"] = "IN_REVIEW"
        self.reports[report_id] = json.dumps(report_data)

        result = self._review_content(report_data["content_url"], report_data["reason"], self.constitution)
        report_data["status"] = "RESOLVED"
        report_data["verdict"] = result["verdict"]
        report_data["ai_reasoning"] = result["reasoning"]
        self.reports[report_id] = json.dumps(report_data)

        reporter = Address(report_data["reporter"])
        if reporter not in self.reputation:
            self.reputation[reporter] = 0

        if result["verdict"] in ("VIOLATION", "WARNING"):
            self.content_blacklist[report_data["content_url"]] = json.dumps(result)
            self.reputation[reporter] += 1
        elif result["verdict"] == "CLEAR":
            self.reputation[reporter] -= min(2, self.reputation[reporter])

    @gl.public.write
    def appeal(self, report_id: str, appeal_reason: str):
        report_data = json.loads(self.reports.get(report_id, "{}"))
        if not report_data or report_data["status"] != "RESOLVED":
            raise Exception("Only resolved reports can be appealed")
        if not self._within_appeal_window(report_data["timestamp"]):
            raise Exception("Appeal window has expired")

        result = self._review_content(report_data["content_url"], appeal_reason, self.constitution)
        report_data["verdict"] = result["verdict"]
        report_data["ai_reasoning"] = result["reasoning"]
        report_data["status"] = "APPEALED"
        self.reports[report_id] = json.dumps(report_data)

        if result["verdict"] == "CLEAR":
            self.content_blacklist.pop(report_data["content_url"], None)

    @gl.public.write
    def propose_rule_change(self, description: str, new_rule_text: str, category: str):
        sender = gl.message.sender_address
        rep = self.reputation.get(sender, 0)
        rules = json.loads(self.constitution)
        if rep < rules["reputation"]["min_reputation_to_propose"]:
            raise Exception("Insufficient reputation to propose changes")
        if self.stakes.get(sender, 0) < rules["reputation"]["stake_required"]:
            raise Exception("Insufficient stake. Deposit reputation first.")

        self.proposal_count += 1
        proposal_id = str(self.proposal_count)
        proposal = Proposal(
            proposal_id=proposal_id, proposer=sender.as_hex,
            description=description, new_rule_text=new_rule_text,
            category=category, status="ACTIVE",
            yes_votes=0, no_votes=0, voters="[]",
        )
        self.proposals[proposal_id] = json.dumps(proposal.__dict__)

    @gl.public.write
    def vote_on_proposal(self, proposal_id: str, support: bool):
        sender = gl.message.sender_address
        rep = self.reputation.get(sender, 0)
        if rep < 1:
            raise Exception("Only reputation holders can vote")

        proposal = json.loads(self.proposals.get(proposal_id, "{}"))
        if not proposal or proposal["status"] != "ACTIVE":
            raise Exception("Proposal not active")

        voters = json.loads(proposal["voters"])
        if sender.as_hex in voters:
            raise Exception("Already voted")
        voters.append(sender.as_hex)

        if support:
            proposal["yes_votes"] += 1
        else:
            proposal["no_votes"] += 1
        proposal["voters"] = json.dumps(voters)

        self.reputation[sender] -= 1

        if proposal["yes_votes"] >= self.quorum:
            proposal["status"] = "PASSED"
            rules = json.loads(self.constitution)
            rules["rules"][proposal["category"]].append(proposal["new_rule_text"])
            self.constitution = json.dumps(rules)
        elif proposal["no_votes"] >= self.quorum:
            proposal["status"] = "REJECTED"

        self.proposals[proposal_id] = json.dumps(proposal)

    @gl.public.write
    def stake_reputation(self, amount: u256):
        sender = gl.message.sender_address
        rep = self.reputation.get(sender, 0)
        if amount > rep:
            raise Exception("Insufficient reputation")
        self.reputation[sender] -= amount
        self.stakes[sender] = self.stakes.get(sender, 0) + amount

    @gl.public.write
    def unstake_reputation(self, amount: u256):
        sender = gl.message.sender_address
        if self.stakes.get(sender, 0) < amount:
            raise Exception("Insufficient stake")
        self.stakes[sender] -= amount
        self.reputation[sender] += amount

    @gl.public.view
    def get_report(self, report_id: str) -> str:
        return self.reports.get(report_id, "{}")

    @gl.public.view
    def get_reputation(self, user: str) -> int:
        return self.reputation.get(Address(user), 0)

    @gl.public.view
    def is_blacklisted(self, url: str) -> str:
        return self.content_blacklist.get(url, "{}")

    @gl.public.view
    def get_constitution(self) -> str:
        return self.constitution

    @gl.public.view
    def get_proposal(self, proposal_id: str) -> str:
        return self.proposals.get(proposal_id, "{}")

    @gl.public.view
    def get_stats(self) -> dict:
        total = 0
        violations = 0
        cleared = 0
        for v in self.reports.values():
            data = json.loads(v)
            if data["status"] == "RESOLVED":
                total += 1
                if data["verdict"] == "VIOLATION":
                    violations += 1
                elif data["verdict"] == "CLEAR":
                    cleared += 1
        return {
            "total_reports": total, "violations": violations,
            "cleared": cleared, "blacklist_size": len(self.content_blacklist),
            "active_proposals": self.proposal_count,
            "quorum": self.quorum,
        }

    @gl.public.view
    def get_top_moderators(self) -> dict:
        leaders = {}
        for k, v in self.reputation.items():
            if v > 0:
                leaders[k.as_hex] = v
        return leaders
