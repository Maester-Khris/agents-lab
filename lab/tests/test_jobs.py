"""One job per researcher, each with its own folders, and a request log that says which of the two asked."""
import sys

from conftest import LAB

K8S = LAB / "job" / "k8s"


def rendered(lane, db):
    return (K8S / "60-job.yaml").read_text().replace("__LANE__", lane).replace("__REDIS_DB__", db)


def test_each_lane_has_its_own_job_folders_and_redis_database():
    for lane, db in (("request-path", "0"), ("measurement", "1")):
        body = rendered(lane, db)
        assert f"name: research-{lane}," in body
        for want in (f"claimName: results-{lane}}}", f"claimName: workspace-{lane}}}", f"lane: {lane}",
                     f'{{name: LANE, value: "{lane}"}}', f"redis://redis:6379/{db}"):
            assert want in body, (lane, want)


def test_every_lane_name_gets_its_own_storage():
    template = (K8S / "11-lane-storage.yaml").read_text()
    for lane in ("request-path", "anything-else"):
        body = template.replace("__LANE__", lane)
        assert f"hostPath: {{path: /mnt/job/results-{lane}," in body
        assert f"name: results-{lane}," in body and f"name: workspace-{lane}," in body
        assert f"claimRef: {{namespace: __NAMESPACE__, name: results-{lane}}}" in body


def test_the_shared_storage_names_no_lane():
    body = (K8S / "10-storage.yaml").read_text()
    assert "name: control, namespace: __NAMESPACE__" in body
    assert "results-" not in body and "workspace-" not in body


def test_the_agent_says_which_lane_it_is():
    assert 'ANTHROPIC_CUSTOM_HEADERS="X-Lane: ${LANE' in (LAB / "job" / "pod" / "pod-agent").read_text()


def test_gate_log_names_only_known_lanes():
    sys.path.insert(0, str(LAB / "job" / "pod"))
    from omni_gate import log_line

    assert log_line(200, "/v1/messages", {"X-Lane": "request-path"}) == "OK 200 /v1/messages request-path"
    assert log_line(429, "/v1/messages", {"X-Lane": "measurement"}) == "OK 429 /v1/messages measurement"
    assert log_line(200, "/v1/chat/completions", {}) == "OK 200 /v1/chat/completions -"
    assert log_line(200, "/v1/messages", {"X-Lane": "x\nOK 200"}) == "OK 200 /v1/messages -"
