"""The node program, run in this process, when the port-forward can't start (row D11, part 2b1).
Every value is a fixed fake."""

import io
import json
import subprocess
import sys

import pytest

from dmf_init.approval.node_transport import PROGRAM


@pytest.mark.parametrize("error", [OSError("no sudo"), subprocess.SubprocessError("odd")])
def test_a_port_forward_that_cannot_start_exits_with_code_three_and_prints_nothing(
        monkeypatch, capsys, error):
    def run(args, **options):
        return subprocess.CompletedProcess(args, 0, "TOKEN-FAKE\n" if "create" in args
                                           else "9200\n", "")

    def popen(*args, **options):
        raise error

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"path": "/p", "body": {}}) + "\n"))
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(SystemExit) as stopped:
        exec(PROGRAM, {"__name__": "__main__"})
    assert stopped.value.code == 3
    out, err = capsys.readouterr()
    assert (out, err) == ("", "")


def test_a_terminate_that_fails_after_an_unmatched_line_still_exits_with_code_three(
        monkeypatch, capsys):
    class Forward:
        stdout = io.StringIO("not a forwarding line\n")

        def terminate(self):
            raise OSError("already gone")

    def run(args, **options):
        return subprocess.CompletedProcess(args, 0, "TOKEN-FAKE\n" if "create" in args
                                           else "9200\n", "")

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"path": "/p", "body": {}}) + "\n"))
    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **options: Forward())
    with pytest.raises(SystemExit) as stopped:
        exec(PROGRAM, {"__name__": "__main__"})
    assert stopped.value.code == 3
    assert capsys.readouterr() == ("", "")
