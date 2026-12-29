import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import quwork_daily as q


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.trust_env = True

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if not self.responses:
            raise AssertionError("unexpected request: %s %s" % (method, url))
        return self.responses.pop(0)


def status_payload(claimed=False, can_claim=True, points=100, streak=3, reset_at=None):
    return {
        "success": True,
        "data": {
            "claimed": claimed,
            "can_claim": can_claim,
            "points": points,
            "consecutive_days": streak,
            "next_refresh_at": reset_at or 4_000_000_000_000,
        },
    }


def claim_payload(granted=True, points=20):
    return {"success": True, "data": {"granted": granted, "points": points}}


def account(token="token-a"):
    return {"_key": "quwork:1", "name": "账号1", "accessToken": token}


class QuWorkDailyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.state_path = Path(self.temp.name) / ".quwork_state.json"
        self.patch = mock.patch.object(q, "STATE_PATH", self.state_path)
        self.patch.start()
        self.state = {"version": 1, "accounts": {}, "claims": {}}

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_parse_accounts_accepts_full_session(self):
        raw = json.dumps({"session": {"accessToken": "abc", "llmToken": "def"}, "uid": "42"})
        rows = q.parse_accounts(raw)
        self.assertEqual("abc", rows[0]["accessToken"])
        self.assertEqual("quwork:42", rows[0]["_key"])

    def test_claimed_status_is_done_without_post(self):
        session = FakeSession([FakeResponse(200, status_payload(claimed=True))])
        result = q.QuWorkClient(account(), self.state, session=session).checkin()
        self.assertEqual("done", result["outcome"])
        self.assertEqual(["GET"], [row[0] for row in session.calls])

    def test_wechat_required_is_ineligible_without_post(self):
        payload = status_payload(False, True)
        payload["data"]["wechat_required"] = True
        session = FakeSession([FakeResponse(200, payload)])
        result = q.QuWorkClient(account(), self.state, session=session).checkin()
        self.assertEqual("ineligible", result["outcome"])
        self.assertTrue(result["status"]["wechat_required"])
        self.assertIn("绑定微信", result["message"])
        self.assertEqual(["GET"], [row[0] for row in session.calls])
        self.assertNotIn("quwork:1", self.state["claims"])

    def test_claim_is_confirmed_by_status_readback(self):
        session = FakeSession([
            FakeResponse(200, status_payload(False, True, points=100)),
            FakeResponse(200, claim_payload(True, 20)),
            FakeResponse(200, status_payload(True, False, points=120)),
        ])
        result = q.QuWorkClient(account(), self.state, session=session).checkin()
        self.assertEqual("claimed", result["outcome"])
        self.assertEqual(20, result["credit"])
        self.assertEqual(["GET", "POST", "GET"], [row[0] for row in session.calls])

    def test_granted_without_readback_stays_pending_and_is_not_resubmitted(self):
        first = FakeSession([
            FakeResponse(200, status_payload(False, True)),
            FakeResponse(200, claim_payload(True, 20)),
            FakeResponse(200, status_payload(False, False)),
        ])
        result = q.QuWorkClient(account(), self.state, session=first).checkin()
        self.assertEqual("pending", result["outcome"])
        self.assertEqual("confirming", self.state["claims"]["quwork:1"]["state"])

        second = FakeSession([FakeResponse(200, status_payload(False, False))])
        again = q.QuWorkClient(account(), self.state, session=second).checkin()
        self.assertEqual("pending", again["outcome"])
        self.assertEqual(["GET"], [row[0] for row in second.calls])

    def test_401_refreshes_once_and_persists_new_token(self):
        session = FakeSession([
            FakeResponse(401, {"success": False, "message": "未登录"}),
            FakeResponse(200, {"success": True, "data": {"token": "token-b", "expire": 4_000_000_000}}),
            FakeResponse(200, status_payload(claimed=True)),
        ])
        row = account("token-a")
        result = q.QuWorkClient(row, self.state, session=session).checkin()
        self.assertEqual("done", result["outcome"])
        self.assertEqual("token-b", row["accessToken"])
        self.assertEqual("token-b", self.state["accounts"]["quwork:1"]["accessToken"])
        self.assertEqual(["GET", "GET", "GET"], [call[0] for call in session.calls])

    def test_explicit_claim_rejection_is_failed(self):
        session = FakeSession([
            FakeResponse(200, status_payload(False, True)),
            FakeResponse(400, {"success": False, "message": "验证码"}),
            FakeResponse(200, status_payload(False, True)),
        ])
        result = q.QuWorkClient(account(), self.state, session=session).checkin()
        self.assertEqual("failed", result["outcome"])
        self.assertIn("验证码", result["message"])
        self.assertEqual("rejected", self.state["claims"]["quwork:1"]["state"])

    def test_invalid_status_fails_instead_of_faking_success(self):
        bad = {"success": True, "data": {"claimed": "true"}}
        session = FakeSession([FakeResponse(200, bad)])
        with self.assertRaises(q.QuWorkError) as raised:
            q.QuWorkClient(account(), self.state, session=session).checkin()
        self.assertIn("格式异常", str(raised.exception))

    def test_task_center_snapshot_invite_and_monthly_gifts(self):
        session = FakeSession([
            FakeResponse(200, {"success": True, "data": {
                "invite_code": "ABC123", "invited_count": 2, "points": 2000, "quota": 500}}),
            FakeResponse(200, {"success": True, "data": {"list": [{"name": "月月送A"}]}}),
        ])
        client = q.QuWorkClient(account(), self.state, session=session)
        invite = client.invite_summary()
        self.assertEqual("ABC123", invite["invite_code"])
        self.assertEqual(2, invite["invited_count"])
        self.assertEqual(2000.0, invite["points"])
        self.assertEqual(1, len(client.monthly_gifts()))
        self.assertEqual(
            ["/api/user/invite/summary", "/api/user/benefit/monthly-gifts"],
            [call[1].replace(q.BASE, "") for call in session.calls],
        )

    def test_redeem_benefit_requires_int64_order_id_and_activate_invite(self):
        session = FakeSession([
            FakeResponse(200, {"success": True, "data": {"message": "兑换成功"}}),
            FakeResponse(200, {"success": True, "data": {"message": "绑定成功"}}),
        ])
        client = q.QuWorkClient(account(), self.state, session=session)
        self.assertEqual("兑换成功", client.redeem_benefit(12345))
        self.assertEqual("绑定成功", client.activate_invite("INV-1", "dev-1"))
        body = session.calls[0][2]["json"]
        self.assertEqual({"order_id": 12345}, body)
        self.assertEqual(
            {"invite_code": "INV-1", "device_identifier": "dev-1", "device_uuid": ""},
            session.calls[1][2]["json"],
        )

    def test_run_account_collects_task_snapshot_and_env_actions(self):
        session = FakeSession([
            FakeResponse(200, status_payload(claimed=True)),
            FakeResponse(200, {"success": True, "data": {
                "invite_code": "ABC123", "invited_count": 1, "points": 1000, "quota": 0}}),
            FakeResponse(200, {"success": True, "data": {"list": []}}),
            FakeResponse(200, {"success": True, "data": {"message": "兑换成功"}}),
            FakeResponse(200, {"success": True, "data": {"message": "绑定成功"}}),
        ])
        with mock.patch.object(q, "requests", mock.Mock()) as fake_requests:
            fake_requests.Session.return_value = session
            with mock.patch.dict("os.environ", {
                "QUWORK_REDEEM_ORDER_ID": "12345",
                "QUWORK_INVITE_CODE": "INV-9",
            }, clear=False):
                result = q.run_account(account(), self.state)
        self.assertEqual("done", result["outcome"])
        self.assertEqual("ABC123", result["invite"]["invite_code"])
        self.assertEqual(0, result["monthly_gifts"])
        self.assertIn("邀请码 ABC123", result["message"])
        self.assertIn("权益兑换：兑换成功", result["message"])
        self.assertIn("邀请码绑定：绑定成功", result["message"])


if __name__ == "__main__":
    unittest.main()
