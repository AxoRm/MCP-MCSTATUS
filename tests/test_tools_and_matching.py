from __future__ import annotations

import unittest
from typing import Any

from mcstatus_mcp.client import MCStatusApiClient, MCStatusApiError
from mcstatus_mcp.tools import CheckNodeStatusTool


class _FakeToolApiClient:
    def check_node_status(self, node_name: str, timeout_ms: int | None = None) -> dict[str, object]:
        return {
            "ok": True,
            "input_node_name": node_name,
            "timeout_ms": timeout_ms,
        }


class _FakeKumaApiClient(MCStatusApiClient):
    def __init__(self) -> None:
        super().__init__(
            base_url="https://example.invalid/api",
            kuma_api_base_url="https://example.invalid/api",
        )
        self._nodes_payload = {
            "publicGroupList": [
                {
                    "monitorList": [
                        {"id": 1, "name": "x21.oinserver.xyz"},
                        {"id": 2, "name": "fra9.joinserver.xyz"},
                        {"id": 3, "name": "MySQL-FRA9"},
                        {"id": 4, "name": "MySQL-RU-R1"},
                        {"id": 5, "name": "HMFRA1-7950"},
                        {"id": 6, "name": "HMFRA1-R9"},
                    ]
                }
            ]
        }
        self._heartbeat_payload = {
            "heartbeatList": {
                "1": [{"status": 0, "time": "2026-03-15 13:21:23", "msg": "", "ping": None}],
                "2": [{"status": 1, "time": "2026-03-15 13:21:24", "msg": "", "ping": 14}],
                "3": [{"status": 2, "time": "2026-03-15 13:21:25", "msg": "warming up", "ping": 31}],
                "4": [{"status": 0, "time": "2026-03-15 13:21:26", "msg": "down", "ping": None}],
                "5": [{"status": 1, "time": "2026-03-15 13:21:27", "msg": "", "ping": 8}],
                "6": [{"status": 0, "time": "2026-03-15 13:21:28", "msg": "legacy", "ping": None}],
            }
        }

    def _request_json_with_base(
        self,
        *,
        base_url: str,
        source_name: str,
        path: str,
        params: dict[str, Any],
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        if path == "status-page/nodes":
            return self._nodes_payload
        if path == "status-page/heartbeat/nodes":
            return self._heartbeat_payload
        raise AssertionError(f"Unexpected path: {path}")


class _FakeStatusApiClient(MCStatusApiClient):
    def __init__(self, response: dict[str, Any] | None = None, error: str | None = None) -> None:
        super().__init__(base_url="https://example.invalid/api")
        self.response = response
        self.error = error
        self.requests = 0

    def _request_json(
        self,
        path: str,
        params: dict[str, Any],
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        del path, params, timeout_ms
        self.requests += 1
        if self.error:
            raise MCStatusApiError(self.error)
        return dict(self.response or {})


class ToolResultCompatibilityTests(unittest.TestCase):
    def test_check_node_status_tool_returns_plain_dict(self) -> None:
        tool = CheckNodeStatusTool(_FakeToolApiClient())  # type: ignore[arg-type]

        result = tool.invoke(node_name="Node-x21", timeout_ms=4000)

        self.assertIsInstance(result, dict)
        self.assertEqual(result["input_node_name"], "Node-x21")
        self.assertEqual(result["timeout_ms"], 4000)


class KumaNodeMatchingTests(unittest.TestCase):
    def test_matches_gpt_style_x21_queries(self) -> None:
        cases = [
            ("x21", "x21.oinserver.xyz", (2, "short_hostname")),
            ("X21", "x21.oinserver.xyz", (2, "short_hostname")),
            ("x 21", "x21.oinserver.xyz", (3, "short_hostname_normalized")),
            ("x-21", "x21.oinserver.xyz", (3, "short_hostname_normalized")),
            ("x_21", "x21.oinserver.xyz", (3, "short_hostname_normalized")),
            ("Node-x21", "x21.oinserver.xyz", (5, "core_fingerprint")),
            ("node x 21", "x21.oinserver.xyz", (5, "core_fingerprint")),
            ("Nodex21", "x21.oinserver.xyz", (5, "core_fingerprint")),
            ("x21 node", "x21.oinserver.xyz", (5, "core_fingerprint")),
            ("Нода-x21", "x21.oinserver.xyz", (5, "core_fingerprint")),
            ("сервер x21", "x21.oinserver.xyz", (5, "core_fingerprint")),
            ("host x21", "x21.oinserver.xyz", (5, "core_fingerprint")),
        ]

        for query, monitor_name, expected in cases:
            with self.subTest(query=query, monitor_name=monitor_name):
                match = MCStatusApiClient._match_kuma_node_name(query, monitor_name)
                self.assertEqual(match, expected)

    def test_matches_gpt_style_mysql_queries(self) -> None:
        cases = [
            ("mysql", "MySQL-FRA9", (6, "core_terms_subset")),
            ("mysql fra9", "MySQL-FRA9", (3, "short_hostname_normalized")),
            ("mysql fra 9", "MySQL-FRA9", (3, "short_hostname_normalized")),
            ("fra9 mysql", "MySQL-FRA9", (6, "core_terms_subset")),
            ("ru r1", "MySQL-RU-R1", (6, "core_terms_subset")),
            ("mysql ru r1", "MySQL-RU-R1", (3, "short_hostname_normalized")),
            ("mysql r1 ru", "MySQL-RU-R1", (6, "core_terms_subset")),
        ]

        for query, monitor_name, expected in cases:
            with self.subTest(query=query, monitor_name=monitor_name):
                match = MCStatusApiClient._match_kuma_node_name(query, monitor_name)
                self.assertEqual(match, expected)

    def test_rejects_non_matching_noisy_queries(self) -> None:
        cases = [
            ("unknown x21", "x21.oinserver.xyz"),
            ("panel x21", "x21.oinserver.xyz"),
            ("x22", "x21.oinserver.xyz"),
            ("mysql ru r2", "MySQL-RU-R1"),
        ]

        for query, monitor_name in cases:
            with self.subTest(query=query, monitor_name=monitor_name):
                match = MCStatusApiClient._match_kuma_node_name(query, monitor_name)
                self.assertIsNone(match)


class CheckNodeStatusBehaviorTests(unittest.TestCase):
    def test_single_match_gpt_style_queries(self) -> None:
        client = _FakeKumaApiClient()
        cases = [
            ("x21", "x21.oinserver.xyz", "short_hostname", "x21"),
            ("x 21", "x21.oinserver.xyz", "short_hostname_normalized", "x21"),
            ("Node-x21", "x21.oinserver.xyz", "core_fingerprint", "x21"),
            ("Нода-x21", "x21.oinserver.xyz", "core_fingerprint", "x21"),
            ("mysql fra 9", "MySQL-FRA9", "short_hostname_normalized", "mysqlfra9"),
            ("ru r1", "MySQL-RU-R1", "core_terms_subset", "rur1"),
            ("fra9", "fra9.joinserver.xyz", "short_hostname", "fra9"),
        ]

        for query, expected_name, expected_mode, expected_fingerprint in cases:
            with self.subTest(query=query):
                result = client.check_node_status(query, timeout_ms=4000)
                self.assertTrue(result["ok"])
                self.assertEqual(result["node_name"], expected_name)
                self.assertEqual(result["matched_by"], expected_mode)
                self.assertEqual(result["interpreted_query"]["core_fingerprint"], expected_fingerprint)

    def test_multiple_best_matches_return_statuses_for_all(self) -> None:
        client = _FakeKumaApiClient()
        cases = [
            ("fra", ["fra9.joinserver.xyz", "MySQL-FRA9"]),
            ("mysql", ["MySQL-FRA9", "MySQL-RU-R1"]),
            ("hmfra1", ["HMFRA1-7950", "HMFRA1-R9"]),
        ]

        for query, expected_names in cases:
            with self.subTest(query=query):
                result = client.check_node_status(query, timeout_ms=4000)
                self.assertTrue(result["ok"])
                self.assertTrue(result["ambiguous"])
                self.assertEqual(result["match_count"], len(expected_names))
                self.assertEqual([match["node_name"] for match in result["matches"]], expected_names)
                self.assertEqual(result["matched_by_modes"], ["core_terms_subset"])

    def test_not_found_queries_return_completed_unknown_node_payload(self) -> None:
        client = _FakeKumaApiClient()
        cases = [
            ("unknown x21", "unknownx21"),
            ("panel fra", "panelfra"),
        ]

        for query, expected_fingerprint in cases:
            with self.subTest(query=query):
                result = client.check_node_status(query, timeout_ms=4000)
                self.assertTrue(result["ok"])
                self.assertFalse(result["found"])
                self.assertEqual(result["status"], "unknown_node")
                self.assertEqual(result["interpreted_query"]["core_fingerprint"], expected_fingerprint)
                self.assertIn("not found", result["detail"].lower())


class StructuredStatusBehaviorTests(unittest.TestCase):
    def test_connection_refused_is_a_conclusive_offline_observation(self) -> None:
        client = _FakeStatusApiClient(
            {"ok": False, "error": "dial tcp 203.0.113.7:25565: connection refused"}
        )

        result = client.get_minecraft_status("play.example.com", port=25565)

        self.assertEqual(result["status"], "offline")
        self.assertFalse(result["reachable"])
        self.assertTrue(result["observation_conclusive"])
        self.assertEqual(result["diagnostic"], "connection_refused")

    def test_timeout_is_completed_but_inconclusive(self) -> None:
        client = _FakeStatusApiClient({"ok": False, "error": "probe timed out"})

        result = client.get_minecraft_status("play.example.com", port=25565)

        self.assertEqual(result["tool_execution"], "completed")
        self.assertEqual(result["status"], "unconfirmed")
        self.assertFalse(result["observation_conclusive"])

    def test_upstream_failure_returns_structured_unavailable_result(self) -> None:
        client = _FakeStatusApiClient(error="upstream unavailable")

        result = client.get_minecraft_status("play.example.com", port=25565)

        self.assertEqual(result["tool_execution"], "completed")
        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(result["observation_conclusive"])

    def test_internal_service_id_is_rejected_without_upstream_request(self) -> None:
        client = _FakeStatusApiClient({"ok": True})

        result = client.get_minecraft_status("Y6Phe3Kg_547570", port=25565)

        self.assertEqual(result["status"], "invalid_input")
        self.assertEqual(result["error_code"], "invalid_public_endpoint")
        self.assertEqual(client.requests, 0)

    def test_bind_address_is_rejected_without_upstream_request(self) -> None:
        client = _FakeStatusApiClient({"ok": True})

        result = client.get_minecraft_status("0.0.0.0", port=25565)

        self.assertEqual(result["status"], "invalid_input")
        self.assertEqual(client.requests, 0)


if __name__ == "__main__":
    unittest.main()


class _TokenKumaApiClient(MCStatusApiClient):
    """Records what the Kuma requests carry; answers from canned payloads or fails with a given text."""

    def __init__(self, *, token: str | None, nodes: dict[str, Any] | None = None, error: str | None = None) -> None:
        super().__init__(base_url="https://example.invalid/api", kuma_api_base_url="https://kuma.invalid/api",
                         kuma_status_token=token)
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.nodes = nodes if nodes is not None else _FakeKumaApiClient()._nodes_payload
        self.error = error

    def _request_json_with_base(self, *, base_url: str, source_name: str, path: str, params: dict[str, Any],
                                timeout_ms: int | None = None) -> dict[str, Any]:
        self.calls.append((base_url, path, dict(params)))
        if self.error:
            raise MCStatusApiError(self.error)
        if path == "status-page/nodes":
            return self.nodes
        return _FakeKumaApiClient()._heartbeat_payload


class KumaStatusTokenTests(unittest.TestCase):
    TOKEN = "0123456789abcdef0123456789abcdef"

    def test_the_status_page_token_goes_with_every_kuma_request_and_never_into_the_result(self) -> None:
        client = _TokenKumaApiClient(token=self.TOKEN)
        result = client.check_node_status("x21", timeout_ms=4000)
        self.assertTrue(result["ok"])
        self.assertEqual(result["node_name"], "x21.oinserver.xyz")
        self.assertEqual([(path, params) for _, path, params in client.calls], [
            ("status-page/nodes", {"token": self.TOKEN}), ("status-page/heartbeat/nodes", {"token": self.TOKEN})])
        self.assertNotIn(self.TOKEN, repr(result))

    def test_without_a_token_no_parameter_is_sent(self) -> None:
        client = _TokenKumaApiClient(token=None)
        client.check_node_status("fra9", timeout_ms=4000)
        self.assertEqual([params for _, _, params in client.calls], [{}, {}])

    def test_an_empty_node_list_is_inconclusive_not_an_unknown_node(self) -> None:
        client = _TokenKumaApiClient(token=None, nodes={"publicGroupList": [{"name": "Nodes", "monitorList": []}]})
        result = client.check_node_status("x21", timeout_ms=4000)
        self.assertEqual((result["ok"], result["status"], result["error_code"], result["observation_conclusive"]),
                         (False, "unavailable", "kuma_empty_node_list", False))

    def test_an_error_that_echoes_the_token_is_masked(self) -> None:
        client = _TokenKumaApiClient(token=self.TOKEN, error=f"Kuma status API returned HTTP 403: bad token {self.TOKEN}")
        result = client.check_node_status("x21", timeout_ms=4000)
        self.assertEqual(result["error_code"], "kuma_unavailable")
        self.assertNotIn(self.TOKEN, repr(result))
        self.assertIn("***", result["detail"])

    def test_the_environment_configures_the_new_status_host_and_the_token(self) -> None:
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"KUMA_STATUS_TOKEN": self.TOKEN}, clear=False):
            os.environ.pop("KUMA_API_BASE_URL", None)
            client = MCStatusApiClient.from_environment()
        self.assertEqual(client.kuma_api_base_url, "https://hosting-minecraft.live/api")
        self.assertEqual(client.kuma_status_token, self.TOKEN)


class IncidentSummaryTests(unittest.TestCase):
    def page(self, **kw):
        return {**_FakeKumaApiClient()._nodes_payload, "problems": [], "monitorCount": 6, "fullList": True, **kw}

    def test_summary_is_scoped_and_fast(self):
        client = _TokenKumaApiClient(token="test", nodes=self.page())
        result = client.check_node_status("x21")
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(result["status"], "no_active_incident")
        self.assertFalse(result["incident_reported"])
        self.assertFalse(result["has_heartbeat"])
        self.assertIsNone(result["ping"])
        self.assertEqual(result["scope"], "current_incident_list")
        self.assertTrue(result["observation_conclusive"])
        self.assertFalse(client.check_node_status("hmfra1")["observation_conclusive"])
        self.assertFalse(client.check_node_status("zzzz9999")["observation_conclusive"])

    def test_incident_is_joined_by_monitor_id(self):
        page = self.page(problems=[{"id": 1, "name": "x21.oinserver.xyz", "since": "2026-12-29 08:15:00"}])
        client = _TokenKumaApiClient(token="test", nodes=page)
        self.assertEqual(client.check_node_status("x21")["status"], "down")
        self.assertTrue(client.check_node_status("x21")["incident_reported"])
        self.assertFalse(client.check_node_status("fra9")["incident_reported"])
        self.assertEqual(len(client.calls), 1)

    def test_incomplete_or_stale_pages_are_inconclusive(self):
        for changes in ({"fullList": False}, {"monitorCount": 7}, {"problems": [{}]}, {"problems": None},
                        {"maintenanceList": [{}]}, {"incidents": [{}]}, {"problems": [{"id": 1, "name": "x22"}]}):
            client = _TokenKumaApiClient(token="test", nodes=self.page(**changes))
            self.assertFalse(client.check_node_status("x21")["observation_conclusive"])
        client = _TokenKumaApiClient(token="test", nodes=self.page())
        client.check_node_status("x21")
        client._kuma_cache["status-page/nodes"] = (0, client.nodes)
        client.error = "timeout"
        self.assertFalse(client.check_node_status("x21")["observation_conclusive"])

    def test_legacy_history_uses_the_last_entry(self):
        client = _FakeKumaApiClient()
        client._heartbeat_payload["heartbeatList"]["1"].append({"status": 1, "ping": 5})
        self.assertEqual(client.check_node_status("x21")["ping"], 5)
