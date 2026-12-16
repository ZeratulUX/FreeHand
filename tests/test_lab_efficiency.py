"""Experimental task budgets through the runtime, real provider dispatch and the web entry point."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from fake_providers import FakeChat
from fakes import FakeResponses, call, make_session, run_runner, say, transcript
from freehand import session
from freehand.suggestions import Suggestions
from freehand.ui import bash_parts
from freehand.runtime import compaction, efficiency
from freehand.runtime.agent import Agent
from test_web_e2e import CDPPage, _press, _type


@pytest.mark.parametrize("text, target", [("Check the docs", 15), ("word " * 80, 30), ("word " * 240, 50)])
def test_auto_targets_and_manual_reserve(tmp_path, text, target):
    budget = efficiency.Ledger(tmp_path / "task.json")
    budget.classify(text)
    assert budget.snapshot()["target"] == target
    budget.configure("mode", "15")
    for _ in range(10):
        budget.dispatch("main")
    with pytest.raises(efficiency.BudgetReached, match="review and tests"):
        budget.dispatch("title")
    for _ in range(5):
        budget.dispatch("main")
    with pytest.raises(efficiency.BudgetReached, match="15/15"):
        budget.dispatch("main")
    budget.configure("mode", "auto")
    assert budget.dispatch("main") == 16
    assert budget.snapshot()["target"] == max(target, 30)


def test_concurrent_agents_cannot_spend_the_same_call(tmp_path):
    path = tmp_path / "task.json"

    def submit_call(_):
        try:
            return efficiency.Ledger(path).dispatch("delegated")
        except efficiency.BudgetReached:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        charged = list(pool.map(submit_call, range(80)))
    assert sorted(n for n in charged if n) == list(range(1, 61))
    assert efficiency.Ledger(path).snapshot()["remaining"] == 0


def test_actual_runtime_stops_and_keeps_checkpoints_after_restarts(tmp_path):
    fake = FakeResponses([[call("bash", 1, command="printf test")] for _ in range(60)])
    try:
        root = make_session(tmp_path, fake.url, lab_efficiency=True)
        assert run_runner(root).returncode == 1
        assert len(fake.requests) == 60
        assert len({req["prompt_cache_key"] for req in fake.requests}) == 1
        state = root / ".state"
        assert json.loads((state / "lab-checkpoint-55.json").read_text())["budget"]["used"] == 55
        checkpoint = json.loads((state / "lab-checkpoint.json").read_text())
        assert checkpoint["budget"]["used"] == 60
        assert Path(checkpoint["transcript"]).exists() and Path(checkpoint["journal"]).exists()
        assert "not marked complete" in (root / "log" / "result.md").read_text()
        assert not Agent(root).provider.open_calls(transcript(root))
        assert run_runner(root).returncode == 1 and len(fake.requests) == 60
    finally:
        fake.close()


def test_link_survives_restart_and_fork(tmp_path, monkeypatch):
    original = Agent(session.create(tmp_path, interactive=True, overrides={"lab_efficiency": True}))
    original.start()
    original.lab.classify("one task")
    original.lab.dispatch("main")
    monkeypatch.setenv(efficiency.LINK_ENV, str(original.lab.path))
    child = Agent(tmp_path / "child")
    child.start()
    assert child.lab_purpose == "delegated"
    child.lab.dispatch(child.lab_purpose)
    monkeypatch.delenv(efficiency.LINK_ENV)
    assert Agent(child.h).lab_purpose == "delegated"
    fork = Agent(session.fork(original.h, items=[]))
    fork.start()
    assert fork.lab.path == original.lab.path
    assert fork.lab.snapshot()["calls"] == {"main": 1, "delegated": 1}
    assert fork.meta["session_id"] != original.meta["session_id"]


def test_repeated_output_warns_without_stopping_and_keeps_full_log(tmp_path):
    config = make_session(tmp_path, "http://127.0.0.1:1", lab_efficiency=True, tool_output_max_chars=512)
    agent = Agent(config)
    agent.start()
    command = "head -c 12000 /dev/zero | tr '\\0' A; echo useful-error >&2; exit 3"
    outputs = [agent.tool_bash({"command": command}, k) for k in range(1, 5)]
    assert all("useful-error" in out and "[exit 3," in out and "truncated" in out for out in outputs)
    assert all(len(out) < 900 for out in outputs)
    assert all(bash_parts(out)[2].startswith("exit 3") for out in outputs)
    assert ["Identical command" in out for out in outputs] == [False, False, True, False]
    assert all(agent.out_path(k).stat().st_size > 12000 for k in range(1, 5))
    assert agent.meta["bash_calls"] == 4


def test_provider_resend_is_another_call(tmp_path):
    fake = FakeChat([("error", 400, {"error": {"message": "stream_options not supported"}}), {"content": "ok"}])
    try:
        root = make_session(tmp_path, fake.url, provider="openai-chat", lab_efficiency=True)
        agent = Agent(root)
        agent.start()
        agent.lab.classify("small")
        assert agent.submit("request")[0] == "replied"
        assert len(fake.requests) == agent.lab.snapshot()["used"] == 2
    finally:
        fake.close()


def test_compaction_keeps_prefix_with_separate_cache_key_and_charges_usage(tmp_path):
    fake = FakeResponses([[say("Earlier work finished; pytest: 2 passed; Spec pending.")], [say("continued")]])
    try:
        root = make_session(tmp_path, fake.url, lab_efficiency=True, context_window=48000,
                            compaction={"enabled": True, "threshold_tokens": 2500, "keep_recent_tokens": 700})
        agent = Agent(root)
        agent.start()
        first = agent.provider.user([{"type": "input_text", "text": "Pinned instructions and task"}])
        older = agent.provider.user([{"type": "input_text", "text": "Old notes " + "x" * 20000}])
        recent = agent.provider.user([{"type": "input_text", "text": "Latest request " + "y" * 3000}])
        agent.items = [first, older, say("earlier progress"), recent]
        agent.save_transcript()
        before = agent.provider.body(agent, False)
        assert agent.run_turn(interactive=True) == ("replied", "continued")
        summary, main = fake.requests
        assert main["prompt_cache_key"] == before["prompt_cache_key"] != summary["prompt_cache_key"]
        assert main["instructions"] == before["instructions"] and main["tools"] == before["tools"]
        assert main["input"][0] == first and main["input"][-1] == recent
        assert "pytest: 2 passed" in compaction.text(main["input"][1]["content"])
        assert agent.lab.snapshot()["calls"] == {"compaction": 1, "main": 1}
        assert agent.lab.snapshot()["new_input"] == 201
        assert list(agent.out_dir.glob("compaction-*.json"))
    finally:
        fake.close()


def test_profile_auxiliaries_share_actual_calls_and_tokens(tmp_path):
    fake = FakeResponses([[say("Main answer")], [say("A mock title")], [say("Run the grouped tests")]])
    try:
        session.save_setting("api_base", fake.url)
        root = session.create(tmp_path, interactive=True, overrides={"lab_efficiency": True})
        agent = Agent(root)
        agent.start()
        assert agent.submit("Short task")[0] == "replied"
        assert session.auto_title(root, lab_path=agent.lab.path) == "A mock title"
        ready = threading.Event()
        suggestions = Suggestions(root / ".state" / "suggestion.json", lambda _: ready.set())
        suggestions.request("turn", agent.cfg, [{"type": "assistant", "text": "Ready"}], lab_path=agent.lab.path)
        assert ready.wait(10)
        assert agent.lab.snapshot()["calls"] == {"main": 1, "title": 1, "suggestion": 1}
        assert agent.lab.snapshot()["new_input"] == 303
        assert agent.lab.snapshot()["output"] == 150
    finally:
        fake.close()


def test_lab_entry_point_rejects_standard_profile(tmp_path, monkeypatch, capsys):
    from freehand.cli import main
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FREEHAND_LAB", "1")
    monkeypatch.setenv("FREEHAND_HOME", str(tmp_path / ".freehand" / "nested"))
    assert main(["web", "--json"]) == 2
    assert not (tmp_path / ".freehand").exists()
    assert "requires a separate FREEHAND_HOME" in capsys.readouterr().err


@pytest.mark.parametrize("same_profile", [False, True])
def test_lab_cli_only_inherits_a_ledger_in_its_profile(isolated_home, tmp_path, monkeypatch, same_profile):
    from freehand.cli import main
    path = (isolated_home if same_profile else tmp_path) / "task.json"
    monkeypatch.setenv("FREEHAND_LAB", "1")
    monkeypatch.setenv(efficiency.LINK_ENV, str(path))
    with pytest.raises(SystemExit) as exit:
        main(["--version"])
    assert exit.value.code == 0
    assert os.environ.get(efficiency.LINK_ENV) == (str(path) if same_profile else None)
    assert not path.exists()


@pytest.fixture
def chrome_page(chrome_binary):
    page = CDPPage(chrome_binary)
    try:
        yield page
    finally:
        page.close()


def test_lab_browser_live_counter_and_manual_limit(tmp_path, isolated_home, chrome_page):
    release = threading.Event()

    def delayed(_):
        release.wait(15)
        return [say("MOCK DATA — Offline B1 visual check")]

    fake = FakeResponses([delayed, [say("MOCK DATA — At the call limit")]])
    session.write_settings({"api_base": fake.url, "auth": "none", "session_titles": "off"})
    session.set_trust(tmp_path, True)
    proc = subprocess.Popen([sys.executable, "-m", "freehand", "web", "--json"], cwd=tmp_path,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env={**os.environ, "FREEHAND_LAB": "1"})
    try:
        chrome_page.navigate(json.loads(proc.stdout.readline())["url"])
        chrome_page.wait_for("Boolean(view.overview?.ready)")
        _type(chrome_page, "A short mock task")
        _press(chrome_page, "Enter", 13)
        chrome_page.wait_for("view.state?.busy && document.querySelector('#lab-count').textContent.includes('1/60')")
        chrome_page.wait_for("!document.querySelector('#lab-no-usage').hidden")
        release.set()
        chrome_page.wait_for("view.state && !view.state.busy")
        text = "id => document.getElementById(id).innerText.replace(/\\s+/g, ' ').trim()"
        chrome_page.wait_for(f"({text})('lab-tokens').includes('100 new input · 900 cached')")
        chrome_page.eval("document.querySelector('#more').click()")
        for action in ("More actions…", "Call budget…"):
            chrome_page.eval(f"[...document.querySelectorAll('.pop button')].find(b=>b.textContent==='{action}')"
                             ".click()")
        chrome_page.eval("[...document.querySelectorAll('dialog[open] .choices button')]"
                         ".find(b=>b.textContent==='Manual · 30').click()")
        chrome_page.wait_for("view.state.lab.mode === '30'")
        assert not chrome_page.eval("Boolean(document.querySelector('#lab-budget select'))")
        for status in ("Passed", "Changes needed", "Pending"):
            chrome_page.eval("document.querySelector('#more').click()")
            for action in ("More actions…", "Spec review…"):
                chrome_page.eval(f"[...document.querySelectorAll('.pop button')].find(b=>b.textContent==='{action}')"
                                 ".click()")
            chrome_page.eval(f"[...document.querySelectorAll('dialog[open] .choices button')]"
                             f".find(b=>b.textContent==='{status}').click()")
            chrome_page.wait_for(f"view.state.lab.spec === '{status.lower()}'")
            assert chrome_page.eval("view.state.lab.standards") == "not applicable"
        for width in (1280, 390):
            chrome_page.set_viewport(width, 844)
            assert chrome_page.eval("""(() => {
              const rect = s => document.querySelector(s).getBoundingClientRect();
              const footer = document.querySelector('#lab-budget');
              const x = rect('#input').left;
              return footer.children.length === 2 && footer.scrollWidth === footer.clientWidth
                && rect('#lab-budget').right <= innerWidth
                && [...footer.children].every(row => row.getBoundingClientRect().left === x)
                && getComputedStyle(document.querySelector('#lab-count strong')).backgroundImage.includes('gradient')
                && !document.querySelector('#hint').getClientRects().length;
            })()""")
        chrome_page.set_viewport(1280, 844)
        chrome_page.eval("document.querySelector('#more').click()")
        for action in ("More actions…", "Standards report…"):
            chrome_page.eval(f"[...document.querySelectorAll('.pop button')].find(b=>b.textContent==='{action}')"
                             ".click()")
        chrome_page.wait_for("document.querySelector('dialog[open]')?.innerText.includes('No usable Git baseline')")
        _press(chrome_page, "Escape", 27)
        ledger_path, = (isolated_home / "lab-tasks").glob("*.json")
        ledger = efficiency.Ledger(ledger_path)
        for _ in range(28):
            ledger.dispatch("delegated")
        # Seed the temporary mock ledger so the last fake response brings usage to the B1 reference figures.
        ledger.account(111_012 + 660_263 - 2_001, 660_263 - 1_800, 14_195 - 100)
        chrome_page.wait_for(f"({text})('lab-count').includes('29/30 calls · 1 left')")
        _type(chrome_page, "Continue the mock task")
        _press(chrome_page, "Enter", 13)
        chrome_page.wait_for(f"!view.state?.busy && ({text})('lab-count').includes('30/30 calls · 0 left')")
        assert chrome_page.eval("view.state.lab.standards") == "pending"
        assert chrome_page.eval(f"({text})('lab-tokens')") == (
            "111,012 new input · 660,263 cached · 14,195 output tokens · provider-reported usage only"
        )
        assert "Call limit reached" in chrome_page.eval("document.querySelector('#lab-alert').textContent")
        _type(chrome_page, "Try to exceed the mock budget")
        _press(chrome_page, "Enter", 13)
        chrome_page.wait_for("!view.state?.busy && document.querySelector('#log').innerText.includes("
                             "'Task call limit reached (30/30).')")
        assert len(fake.requests) == 2
        assert not chrome_page.exceptions
    finally:
        release.set()
        fake.close()
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def test_normal_web_gui_can_opt_in_and_back_out(tmp_path, chrome_page):
    fake = FakeResponses([[say("Normal reply")], [say("Efficiency reply")], [say("Restored reply")]])
    session.write_settings({"api_base": fake.url, "model": "fixture-model", "auth": "none", "session_titles": "off"})
    session.set_trust(tmp_path, False)
    env = dict(os.environ)
    env.pop("FREEHAND_LAB", None)
    with subprocess.Popen([sys.executable, "-m", "freehand", "web", "--json"], cwd=tmp_path, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc:
        try:
            chrome_page.navigate(json.loads(proc.stdout.readline())["url"])
            chrome_page.wait_for("Boolean(view.overview?.ready)")

            def reply(text, answer):
                _type(chrome_page, text)
                _press(chrome_page, "Enter", 13)
                chrome_page.wait_for(f"!view.state?.busy && log.textContent.includes({json.dumps(answer)})")

            def set_efficiency(on):
                chrome_page.eval("void openSettings('defaults')")
                selector = 'button[aria-label="Task efficiency for new conversations"]'
                button = f"document.querySelector({json.dumps(selector)})"
                before = json.dumps(str(not on).lower())
                after = json.dumps(str(on).lower())
                chrome_page.wait_for(f"{button}?.getAttribute('aria-checked') === {before}")
                chrome_page.eval(f"{button}.click()")
                chrome_page.wait_for(f"{button}?.getAttribute('aria-checked') === {after} && !{button}.disabled")
                chrome_page.eval('document.querySelector(".settings-close").click()')

            reply("Existing normal task", "Normal reply")
            old = chrome_page.eval("view.session")
            assert chrome_page.eval("document.querySelector('#lab-budget').hidden")
            set_efficiency(True)
            chrome_page.eval("clearSession()")
            reply("New efficient task", "Efficiency reply")
            assert chrome_page.eval("view.session") != old
            chrome_page.wait_for("document.querySelector('#lab-count').textContent.includes('1/60')")
            set_efficiency(False)
            assert not chrome_page.eval("document.querySelector('#lab-budget').hidden")
            chrome_page.eval("clearSession()")
            reply("New normal task", "Restored reply")
            assert chrome_page.eval("document.querySelector('#lab-budget').hidden")
            assert len(fake.requests) == 3
            assert not chrome_page.exceptions
        finally:
            fake.close()
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()


def test_browser_runs_standards_after_code_change_once(tmp_path, chrome_page):
    from test_auto_standards import init_repo, verdict
    project = tmp_path / "project"
    project.mkdir()
    init_repo(project)
    fake = FakeResponses([
        [call("bash", 1, command="printf 'VALUE = 2\\n' > values.py")],
        [call("bash", 2, command=f"{sys.executable} -m pytest -q test_code.py")],
        [say("Implemented and tested.")],
        [verdict("passed")],
        [say("No further changes.")],
    ])
    session.write_settings({"api_base": fake.url, "auth": "none", "session_titles": "off",
                            "lab_efficiency": True})
    session.set_trust(project, True)
    proc = subprocess.Popen([sys.executable, "-m", "freehand", "web", "--json"], cwd=project,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        chrome_page.navigate(json.loads(proc.stdout.readline())["url"])
        chrome_page.wait_for("Boolean(view.overview?.ready)")
        _type(chrome_page, "Change the value and test it")
        _press(chrome_page, "Enter", 13)
        chrome_page.wait_for("!view.state?.busy && view.state?.lab?.standards === 'passed'")
        assert chrome_page.eval("view.state.lab.calls.standards") == 1
        assert chrome_page.eval("view.state.lab.used") == 4
        assert chrome_page.eval("view.state.lab.spec") == "pending"
        assert len(fake.requests) == 4
        assert "exit 0, 1 passed" in chrome_page.eval("view.state.lab.standards_report")
        assert chrome_page.eval("document.querySelector('#lab-budget').children.length") == 2
        _type(chrome_page, "Explain the result, no edits")
        _press(chrome_page, "Enter", 13)
        chrome_page.wait_for("!view.state?.busy && view.state?.lab?.used === 5")
        assert chrome_page.eval("view.state.lab.standards") == "passed"
        assert chrome_page.eval("view.state.lab.calls.standards") == 1
        assert len(fake.requests) == 5
        assert not chrome_page.exceptions
    finally:
        fake.close()
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
