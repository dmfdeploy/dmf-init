"""Case 37: a full approval and a refused one leave no secret in a log (D6's part).

The service never receives the page's PRF value. A body field that stands for one is sent
anyway, to show that nothing from a body reaches a log.
"""

import json
import logging

from approval_service_support import Harness, finish_response

PRF = "prf-output-0f1e2d3c4b5a69788796a5b4c3d2e1f0"


def test_neither_flow_leaves_a_secret_in_a_log(tmp_path, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    harness = Harness(tmp_path)
    try:
        approved, begun = harness.started()
        response = finish_response(begun)
        refused, begun_refused = harness.started()
        bad = finish_response(begun_refused, flags=0x01)
        secrets = [approved, refused, PRF, "copy-of-the-approver",
                   *response.values(), *bad.values()]
        body = json.dumps({"session": refused, "response": bad, "prf": PRF}).encode()
        assert harness.call("POST", "/v1/approve/finish", body).startswith(b"HTTP/1.1 404")
        assert harness.post("/v1/approve/finish", {"session": approved, "response": response})
        harness.post("/v1/approve/begin", {"session": "A" * 22, "prf": PRF})
        harness.internal("POST", "/v1/sessions", {"entry": "x", "prf": PRF})
        harness.call("GET", f"/?session={approved}")
        harness.call("GET", f"/{PRF}")
    finally:
        harness.close()
    seen = capfd.readouterr()
    logged = seen.out + seen.err + caplog.text
    counted = (tmp_path / "counter" / "attempts.jsonl").read_text()
    for secret in secrets:
        assert secret not in logged, secret[:8]
        assert secret not in counted, secret[:8]
    assert counted  # the refused attempts were recorded, with a source and a reason only
