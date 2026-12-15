"""凭据导出/导入、桌面端切号与无注销本地退出的单元测试。"""

import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import signin


UID_A = "aaaa1111-1111-4111-8111-111111111111"
UID_B = "bbbb2222-2222-4222-8222-222222222222"


def make_session(uid=UID_A, token="secret-token-a", edition="cn"):
    if edition == "ai":
        auth = {"accessToken": token, "domain": "www.workbuddy.ai"}
    else:
        auth = {"accessToken": token, "endpoint": "https://copilot.tencent.com"}
    return {"auth": auth, "account": {"uid": uid, "enterpriseId": ""}}


def make_envelope():
    envelope = {
        "suite": 1,
        "keyId": "0123456789abcdef",
        "nonce": base64.b64encode(b"\x00" * 12).decode(),
        "authTag": base64.b64encode(b"\x01" * 16).decode(),
        "ciphertext": base64.b64encode(b"payload").decode(),
    }
    return {
        "$wbEncrypted": 1,
        "envelope": base64.b64encode(json.dumps(envelope).encode()).decode(),
    }


class SwitchAndExportTests(unittest.TestCase):
    def setUp(self):
        signin._start_budget()
        signin._sensitive_values.clear()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client_file = self.root / "workbuddy-desktop.info"
        self.accounts_root = self.root / "accounts"
        self.env = patch.dict(os.environ, {
            "WORKBUDDY_ACCOUNTS_DIR": str(self.accounts_root),
            "WORKBUDDY_AUTH_FILE": str(self.client_file),
            "WORKBUDDY_SIGNIN_LOG": str(self.root / "signin.log"),
            "WORKBUDDY_NO_PROCESS_CONTROL": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client_file.write_text(json.dumps(make_session(UID_A, "token-a")), encoding="utf-8")

    def test_export_raw_and_import_roundtrip(self):
        signin.bind_account("work")
        exported = self.root / "work-out.info"
        res = signin.export_account("work", output=str(exported), plaintext=False)
        self.assertEqual(res["account"], "work")
        self.assertEqual(res["format"], "plaintext")
        self.assertEqual(exported.read_bytes(), self.client_file.read_bytes())
        self.assertNotIn("token-a", json.dumps(res))

        # 导入到另一个账号名（--force 允许同 UID）
        imp = signin.import_account("work-copy", str(exported), force=True)
        self.assertEqual(imp["account"], "work-copy")
        self.assertEqual(signin.find_account("work-copy")["uid"], UID_A)

    def test_export_plaintext_decrypts_envelope_without_leaking_token_in_result(self):
        self.client_file.write_text(json.dumps(make_session(UID_A, make_envelope())), encoding="utf-8")
        signin.bind_account("enc")
        exported = self.root / "enc-plain.json"
        fake_resolved = make_session(UID_A, "decrypted-secret-xyz")
        with patch.object(signin, "resolve_session", return_value=fake_resolved):
            res = signin.export_account("enc", output=str(exported), plaintext=True)
        self.assertEqual(res["format"], "plaintext")
        self.assertNotIn("decrypted-secret-xyz", json.dumps(res))
        written = json.loads(exported.read_text(encoding="utf-8"))
        self.assertEqual(written["auth"]["accessToken"], "decrypted-secret-xyz")

    def test_export_current_client_session(self):
        exported = self.root / "cur.info"
        res = signin.export_account("current", output=str(exported))
        self.assertEqual(res["account"], "current")
        self.assertEqual(exported.read_bytes(), self.client_file.read_bytes())

    def test_switch_client_account_backs_up_overwrites_and_updates_active(self):
        signin.bind_account("accA")
        self.client_file.write_text(json.dumps(make_session(UID_B, "token-b")), encoding="utf-8")
        signin.bind_account("accB")

        with patch.object(signin, "_stop_workbuddy_client", return_value=True) as stop_mock, \
                patch.object(signin, "_launch_workbuddy_client", return_value=(True, "WorkBuddy.exe")) as launch_mock:
            res = signin.switch_client_account("accA", restart=True, backup=True)

        stop_mock.assert_called_once_with("cn")
        launch_mock.assert_called_once_with("cn")
        self.assertTrue(res["client_stopped"])
        self.assertTrue(res["client_launched"])
        self.assertEqual(signin.load_registry()["active"], "accA")

        # 客户端文件已被覆盖为 accA
        current = json.loads(self.client_file.read_text(encoding="utf-8"))
        self.assertEqual(current["account"]["uid"], UID_A)
        self.assertEqual(current["auth"]["accessToken"], "token-a")

        # 切换前的 accB 已自动备份
        backup = Path(res["backup_file"])
        self.assertTrue(backup.is_file())
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8"))["account"]["uid"], UID_B)

    def test_prepare_new_login_removes_local_auth_and_keeps_backup(self):
        signin.bind_account("accA")
        with patch.object(signin, "_stop_workbuddy_client", return_value=True), \
                patch.object(signin, "_launch_workbuddy_client", return_value=(True, "WorkBuddy.exe")):
            res = signin.prepare_new_login(restart=True, backup=True)
        self.assertTrue(res["credential_removed"])
        self.assertFalse(self.client_file.exists())
        backup = Path(res["backup_file"])
        self.assertTrue(backup.is_file())
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8"))["account"]["uid"], UID_A)

    def test_current_client_status_matches_bound_name(self):
        signin.bind_account("main")
        status = signin.current_client_status()
        self.assertTrue(status["logged_in"])
        self.assertEqual(status["bound_name"], "main")
        self.assertEqual(status["edition"], "cn")

    def test_auto_import_local_credentials_imports_once_and_skips_duplicates(self):
        imported = signin.auto_import_local_credentials()
        self.assertEqual(imported, ["WorkBuddy"])
        self.assertEqual(signin.find_account("WorkBuddy")["uid"], UID_A)
        # 重复调用不重复导入同一 UID
        self.assertEqual(signin.auto_import_local_credentials(), [])

        # 客户端换成新账号（AI 版）后再次自动导入
        self.client_file.write_text(json.dumps(make_session(UID_B, "token-b", edition="ai")), encoding="utf-8")
        imported2 = signin.auto_import_local_credentials()
        self.assertEqual(imported2, ["WorkBuddy-AI"])
        self.assertEqual(signin.find_account("WorkBuddy-AI")["uid"], UID_B)

    def test_batch_export_and_import_bundle_and_multi_files(self):
        signin.bind_account("accA")
        self.client_file.write_text(json.dumps(make_session(UID_B, "token-b")), encoding="utf-8")
        signin.bind_account("accB")

        bundle_path = self.root / "all-accounts.json"
        exp = signin.export_accounts_bundle(output=str(bundle_path), plaintext=False, edition="cn")
        self.assertEqual(exp["count"], 2)
        self.assertTrue(bundle_path.is_file())
        self.assertNotIn("token-a", json.dumps(exp))

        # 清空绑定后从 bundle 一键批量导回
        signin.unbind_account("accA")
        signin.unbind_account("accB")
        self.assertEqual(signin.list_accounts()["count"], 0)

        imp = signin.import_accounts_from_files([str(bundle_path)], force=False)
        self.assertEqual(sorted(imp["imported"]), ["accA", "accB"])
        self.assertEqual(signin.list_accounts()["count"], 2)

        # 多文件批量导入（已存在时跳过，--force 覆盖）
        f1 = self.root / "extra1.info"
        f1.write_text(json.dumps(make_session("cccc3333-3333-4333-8333-333333333333", "token-c")), encoding="utf-8")
        imp2 = signin.import_accounts_from_files([str(bundle_path), str(f1)], force=False)
        self.assertEqual(imp2["imported"], ["extra1"])
        self.assertEqual(sorted(imp2["skipped"]), ["accA", "accB"])

    def test_credits_summary_and_manual_reorder(self):
        now_ms = int(signin.time.time() * 1000)
        s_a = make_session(UID_A, "token-a", edition="cn")
        s_a["auth"]["expiresAt"] = now_ms + 30 * 86400 * 1000
        self.client_file.write_text(json.dumps(s_a), encoding="utf-8")
        signin.bind_account("acc_a")

        s_b = make_session(UID_B, "token-b", edition="cn")
        s_b["auth"]["expiresAt"] = now_ms + 5 * 86400 * 1000
        self.client_file.write_text(json.dumps(s_b), encoding="utf-8")
        signin.bind_account("acc_b")

        def fake_post(url, headers, payload=None, retry=False):
            if "checkin-activity-status" in url:
                return 200, {"code": 0, "data": {"today_checked_in": True}}
            token = headers["Authorization"].rsplit(" ", 1)[-1]
            if token == "token-a":
                return 200, {"code": 0, "data": {"TotalCredits": 1000}}
            return 200, {"code": 0, "data": {"TotalCredits": 2500}}

        def fake_get(url, headers):
            if "streak" in url:
                return 200, {"code": 0, "data": {"streak": {"days": 11}}}
            return 200, {"code": 0, "data": {"today": {"is_active": False, "score": 0}}}

        with patch.object(signin, "post", side_effect=fake_post), \
                patch.object(signin, "get", side_effect=fake_get):
            res = signin.refresh_all_credits(edition="cn")
        self.assertEqual(res["updated"], 2)
        self.assertEqual(res["total_credits"], 3500)

        summary = signin.list_accounts_summary(edition="cn")
        self.assertEqual(summary["total_credits"], 3500)
        self.assertEqual([a["name"] for a in summary["accounts"]], ["acc_a", "acc_b"])

        # 手动拖拽重排后持久化顺序
        signin.reorder_accounts(["acc_b", "acc_a"])
        summary2 = signin.list_accounts_summary(edition="cn")
        self.assertEqual([a["name"] for a in summary2["accounts"]], ["acc_b", "acc_a"])

    def test_rename_account_preserves_order_and_migrates_credits_and_today_gained(self):
        signin.bind_account("old_name")
        entry = signin.find_account("old_name")
        signin._record_account_run("old_name", {"result": "CLAIMED", "remaining_credits": 1500, "credits_gained": 100}, 0, entry)
        summary = signin.list_accounts_summary(edition="cn")
        self.assertEqual(summary["accounts"][0]["credits"], 1500)
        self.assertEqual(summary["accounts"][0]["today_gained"], 100)

        res = signin.rename_account("old_name", "new_name")
        self.assertEqual(res["new_name"], "new_name")
        self.assertEqual(signin.load_registry()["active"], "new_name")

        summary2 = signin.list_accounts_summary(edition="cn")
        self.assertEqual([a["name"] for a in summary2["accounts"]], ["new_name"])
        self.assertEqual(summary2["accounts"][0]["credits"], 1500)
        self.assertEqual(summary2["accounts"][0]["today_gained"], 100)

    def test_keepalive_skips_when_active_and_activates_when_inactive(self):
        headers = {"Authorization": "Bearer tok", "X-User-Id": UID_A}
        # 1. 今日已活跃 -> 跳过，不发对话请求
        with patch.object(signin, "get", return_value=(200, {"code": 0, "data": {"today": {"is_active": True, "score": 10}}})), \
                patch.object(signin, "_post_stream_chat") as chat_mock:
            code, out = signin.run_keepalive(headers, "https://copilot.tencent.com")
        self.assertEqual(code, 0)
        self.assertEqual(out["result"], "ALREADY_ACTIVE")
        chat_mock.assert_not_called()

        # 2. 今日未活跃 -> 发送带 growthEvent 的流式对话并点亮
        get_responses = [
            (200, {"code": 0, "data": {"today": {"is_active": False, "score": 0}}}),
            (200, {"code": 0, "data": {"today": {"is_active": True, "score": 2}}}),
            (200, {"code": 0, "data": {"streak": {"days": 13}}}),
        ]
        with patch.object(signin, "get", side_effect=get_responses), \
                patch.object(signin, "_post_stream_chat", return_value=(200, "data: [DONE]\n")) as chat_mock, \
                patch.object(signin.time, "sleep"):
            code, out = signin.run_keepalive(headers, "https://copilot.tencent.com")
        self.assertEqual(code, 0)
        self.assertEqual(out["result"], "ACTIVATED")
        self.assertTrue(out["is_active"])
        self.assertEqual(out["active_streak_days"], 13)
        sent_payload = chat_mock.call_args.args[2]
        self.assertEqual(sent_payload["model"], "deepseek-v4.1-flash")
        self.assertTrue(sent_payload["stream"])
        self.assertIn("chat_request_send", sent_payload["extra_vars"]["growthEvent"])

    def test_checkin_streak_days_does_not_overwrite_monthly_active_streak(self):
        signin.bind_account("acc1")
        entry = signin.find_account("acc1")
        signin._save_credits_cache_entry("acc1", streak_days=12)
        # 签到结果里带有跨月连续签到天数 streak_days=75，不应覆盖当月连续活跃天数 12
        signin._record_account_run("acc1", {"result": "ALREADY", "streak_days": 75}, 0, entry)
        summary = signin.list_accounts_summary(edition="cn")
        self.assertEqual(summary["accounts"][0]["streak_days"], 12)
        # 只有明确的 active_streak_days 才会更新当月连续活跃天数
        signin._record_account_run("acc1", {"result": "ALREADY", "streak_days": 75, "active_streak_days": 13}, 0, entry)
        summary2 = signin.list_accounts_summary(edition="cn")
        self.assertEqual(summary2["accounts"][0]["streak_days"], 13)

    def test_summary_counts_unchecked_and_inactive_accounts(self):
        signin.bind_account("acc1")
        self.client_file.write_text(json.dumps(make_session(UID_B, "token-b")), encoding="utf-8")
        signin.bind_account("acc2")

        today = signin.date.today().isoformat()
        signin._save_credits_cache_entry("acc1", credits=1000, checked_in=True, is_active=False, status_date=today)
        signin._save_credits_cache_entry("acc2", credits=500, checked_in=False, is_active=False, status_date=today)

        summary = signin.list_accounts_summary(edition="cn")
        self.assertEqual(summary["total_credits"], 1500)
        self.assertEqual(summary["unchecked_count"], 1)
        self.assertEqual(summary["inactive_count"], 2)

    def test_cli_export_import_switch_and_logout_local(self):
        signin.bind_account("work")
        out_file = self.root / "cli-export.info"
        with patch.object(signin, "emit") as emit:
            self.assertEqual(signin.main(["export", "work", "--output", str(out_file)]), 0)
            self.assertEqual(emit.call_args.args[0]["result"], "EXPORTED")
        self.assertTrue(out_file.is_file())

        with patch.object(signin, "emit") as emit:
            self.assertEqual(signin.main(["import", "work2", str(out_file), "--force"]), 0)
            self.assertEqual(emit.call_args.args[0]["result"], "IMPORTED")

        with patch.object(signin, "emit") as emit:
            self.assertEqual(signin.main(["switch", "work", "--no-restart"]), 0)
            self.assertEqual(emit.call_args.args[0]["result"], "SWITCHED")

        with patch.object(signin, "emit") as emit:
            self.assertEqual(signin.main(["logout-local", "--no-restart"]), 0)
            self.assertEqual(emit.call_args.args[0]["result"], "LOGGED_OUT_LOCAL")
        self.assertFalse(self.client_file.exists())

    def test_cli_rejects_misplaced_new_flags(self):
        for argv in (
            ["auto", "--plaintext"],
            ["auto", "--output", "x.info"],
            ["auto", "--no-restart"],
            ["switch", "work", "--edition", "cn"],
            ["logout-local", "--edition", "invalid"],
        ):
            with self.subTest(argv=argv), self.assertRaises(ValueError):
                signin._parse_argv_full(argv)

    def test_migrated_home_auth_path_takes_priority_for_discovery_switch_and_logout(self):
        fake_home = self.root / "home"
        fake_local = fake_home / "AppData" / "Local"
        new_auth = fake_home / ".workbuddy" / "auth" / "workbuddy-desktop.info"
        legacy_auth = fake_local / signin.AUTH_BASENAME
        new_auth.parent.mkdir(parents=True)
        legacy_auth.parent.mkdir(parents=True)

        # 模拟 5.13.1 迁移后：新路径是当前账号 B，旧路径残留着旧账号 A
        new_auth.write_text(json.dumps(make_session(UID_B, "token-b")), encoding="utf-8")
        legacy_auth.write_text(json.dumps(make_session(UID_A, "token-a")), encoding="utf-8")
        (fake_home / ".workbuddy" / "auth" / "workbuddy-desktop.info.migrated").write_text(
            '{"version":1,"result":"copied","appVersion":"5.13.1"}', encoding="utf-8"
        )

        # 先把两个账号都绑定好
        signin.bind_account("accA", source=str(legacy_auth))
        signin.bind_account("accB", source=str(new_auth))

        def fake_expanduser(p):
            return str(fake_home) + p[1:] if p.startswith("~") else p

        with patch.dict(os.environ, {"WORKBUDDY_AUTH_FILE": "", "LOCALAPPDATA": str(fake_local)}), \
                patch("os.path.expanduser", side_effect=fake_expanduser):
            # 1. find_auth_file / _client_auth_target / current_client_status 均优先命中新路径
            self.assertEqual(signin.find_auth_file()[0], str(new_auth))
            self.assertEqual(signin._client_auth_target(signin.EDITION_CN), str(new_auth))
            st = signin.current_client_status(signin.EDITION_CN)
            self.assertEqual(st["uid_full"], UID_B)
            self.assertEqual(st["bound_name"], "accB")

            # 2. switch_client_account 主写入新路径，并同步更新存在的旧路径
            res = signin.switch_client_account("accA", restart=False, backup=True)
            self.assertEqual(res["auth_file"], str(new_auth))
            self.assertEqual(json.loads(new_auth.read_text(encoding="utf-8"))["account"]["uid"], UID_A)
            self.assertEqual(json.loads(legacy_auth.read_text(encoding="utf-8"))["account"]["uid"], UID_A)

            # 3. prepare_new_login 同时清除新旧路径，但保留 .migrated 后 _client_auth_target 仍指向新路径
            out = signin.prepare_new_login(edition=signin.EDITION_CN, restart=False, backup=True)
            self.assertTrue(out["credential_removed"])
            self.assertFalse(new_auth.exists())
            self.assertFalse(legacy_auth.exists())
            self.assertEqual(signin._client_auth_target(signin.EDITION_CN), str(new_auth))

    def test_legacy_auth_target_preserved_when_not_migrated(self):
        fake_home = self.root / "legacy_home"
        fake_local = fake_home / "AppData" / "Local"
        legacy_auth = fake_local / signin.AUTH_BASENAME
        legacy_auth.parent.mkdir(parents=True)
        legacy_auth.write_text(json.dumps(make_session(UID_A, "token-a")), encoding="utf-8")

        with patch.dict(os.environ, {"WORKBUDDY_AUTH_FILE": "", "LOCALAPPDATA": str(fake_local)}), \
                patch("os.path.expanduser", return_value=str(fake_home)), \
                patch.object(signin.sys, "platform", "win32"):
            self.assertEqual(signin._client_auth_target(signin.EDITION_CN), str(legacy_auth))
            self.assertEqual(signin.find_auth_file()[0], str(legacy_auth))

    def test_keepalive_corrects_lagging_streak_from_heatmap_cells(self):
        headers = {"Authorization": "Bearer tok", "X-User-Id": UID_A}
        # 12/01~12/15 连续活跃，外加 11/30（上月，不应计入当月连活）
        cells_full = [{"date": "2026-11-30", "score": 10}] + [
            {"date": f"2026-12-{d:02d}", "score": 2} for d in range(1, 16)
        ]
        # 模拟刚点亮今日活跃：heatmap 已更新，但 streak 接口滞后仍返回昨日 14 天
        get_responses = [
            (200, {"code": 0, "data": {"today": {"date": "2026-12-15", "is_active": False, "score": 0}, "cells": cells_full[:-1]}}),
            (200, {"code": 0, "data": {"today": {"date": "2026-12-15", "is_active": True, "score": 2}, "cells": cells_full}}),
            (200, {"code": 0, "data": {"streak": {"days": 14}}}),
        ]
        with patch.object(signin, "get", side_effect=get_responses), \
                patch.object(signin, "_post_stream_chat", return_value=(200, "data: [DONE]\n")), \
                patch.object(signin.time, "sleep"):
            code, out = signin.run_keepalive(headers, "https://copilot.tencent.com")
        self.assertEqual(code, 0)
        self.assertEqual(out["result"], "ACTIVATED")
        self.assertEqual(out["active_streak_days"], 15)

        # 12/11 断过一天（score=0），12/12~12/15 连续 4 天；ALREADY_ACTIVE 也会返回准确天数
        cells_gap = [
            {"date": "2026-12-10", "score": 10},
            {"date": "2026-12-11", "score": 0},
            {"date": "2026-12-12", "score": 2},
            {"date": "2026-12-13", "score": 2},
            {"date": "2026-12-14", "score": 2},
            {"date": "2026-12-15", "score": 2},
        ]
        with patch.object(signin, "get", return_value=(200, {"code": 0, "data": {
            "today": {"date": "2026-12-15", "is_active": True, "score": 2},
            "cells": cells_gap,
        }})), patch.object(signin, "_post_stream_chat") as chat_mock:
            code2, out2 = signin.run_keepalive(headers, "https://copilot.tencent.com")
        self.assertEqual(code2, 0)
        self.assertEqual(out2["result"], "ALREADY_ACTIVE")
        self.assertEqual(out2["active_streak_days"], 4)
        chat_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
