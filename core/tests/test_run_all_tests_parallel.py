"""tools/run_all_tests.py runs suites side by side, one run at a time.

By October 2026 the whole suite took an hour and a half on the machine it
is run on before every push, one suite after another, while that machine
had processors to spare and two sessions' runs often slowed each other.
These check what replaced that. Suites really overlap in time, a run that
runs out of time ends with everything it started, the parts CI splits the
suites into cover each suite once, a second run waits for the first one's
lock, a run of the same checkout is named rather than waited for, a run
whose checkout is not known yet is waited for, and --stop ends a run with
the processes it started. A test still running at its suite's limit, and
not yet failed, leaves every thread's stack in the output the run keeps.

On POSIX a suite out of time used to end the runner and every suite beside
it, and a test's cleanup ended the test's own pytest, because stop_tree
ended a whole process group. CI runs on Windows only, where none of that
could happen, so the checks for it were also run on Linux by hand when it
was fixed on 2026-10-03.

Since 2026-10-07 a run here is ordered by the time each suite took on this
machine's latest full run, kept beside the lock, as well as by
tools/suite_times.json. These check that the run holding the lock alone
reads and writes that record, that only a full run writes it, only with
the suites that passed as they do and never after a refusal, that a part
plans from the file alone, that a write
cut short leaves the record as it was, and which suites the summary names
as far behind the file.
"""
import concurrent.futures
import io
import json
import os
import re
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

rat = pytest.importorskip("run_all_tests")

TESTS_YML = REPO / ".github" / "workflows" / "tests.yml"


def ci_parts() -> int:
    """How many parts CI runs, by the matrix in tests.yml."""
    m = re.search(r"^\s*part:\s*\[([\d,\s]+)\]\s*$", TESTS_YML.read_text(encoding="utf-8"), re.M)
    assert m, "tests.yml has no part matrix"
    return len([p for p in m.group(1).split(",") if p.strip()])


def alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                             capture_output=True, text=True).stdout
        return str(pid) in out.split()
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def comes(done, looks: int, every: float) -> bool:
    """Whether done() comes true in `looks` looks, `every` seconds apart, the
    last of them after the last pause. The looks are counted rather than
    read off a clock. A CI runner stopped for about 53 s on 2026-10-12, and
    a machine that stops between two looks, or between a look and the
    verdict, then costs one look and never turns a thing that came into one
    that did not."""
    for _ in range(looks - 1):
        if done():
            return True
        time.sleep(every)
    return bool(done())


def gone(pid: int, within: float = 15.0) -> bool:
    return comes(lambda: not alive(pid), looks=int(within / 0.5) + 1, every=0.5)


def suite_with(root: Path, name: str, test: str) -> Path:
    d = root / name
    (d / "tests").mkdir(parents=True)
    (d / "tests" / "test_it.py").write_text(textwrap.dedent(test).lstrip("\n"), encoding="utf-8")
    return d


@pytest.fixture
def fake_run(tmp_path, monkeypatch):
    """main() over suites of our making, with output, times and the lock
    kept in tmp_path, never in the checkout or the machine's real lock."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(rat, "OUTPUT", tmp_path / "test-output")
    monkeypatch.setattr(rat, "TIMES", tmp_path / "times.json")
    monkeypatch.setattr(rat, "LOCK_DIR", tmp_path / "lock")
    monkeypatch.setattr(rat, "candidates", lambda: [])
    monkeypatch.setattr(rat, "python_for", lambda d, kind, spares, pin=None: (Path(sys.executable), []))
    # The release this interpreter holds, pinned, so a run here is not
    # refused for whichever Playwright runs these tests. The posix job's
    # holds none, and a trial of a new Playwright runs them on that one.
    (tmp_path / "pins.in").write_text(
        "playwright==%s\n" % (rat.asked(Path(sys.executable))["playwright"] or "1.64.1"), encoding="utf-8")
    monkeypatch.setattr(rat, "PIN_FILE", tmp_path / "pins.in")
    # The Chromium build this interpreter's Playwright was made for, in a
    # browsers folder of the test's own, so the run's check of it does not
    # depend on what this machine has installed.
    build = rat.asked(Path(sys.executable))["chromium"]
    if build:
        (tmp_path / "browsers" / ("chromium-" + build)).mkdir(parents=True)
        (tmp_path / "browsers" / ("chromium-" + build) / "INSTALLATION_COMPLETE").write_text("", encoding="utf-8")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "browsers"))

    def make(dirs: dict, times: dict = None):
        monkeypatch.setattr(rat, "suites", lambda quick: [(n, d, "app") for n, d in dirs.items()])
        (tmp_path / "times.json").write_text(json.dumps(times or {}), encoding="utf-8")
    return make


# Each suite's one test says it has started, then waits for the other two to
# say so before it ends. All three pass only when all three were running at
# once, however long each one's pytest took to start. They used to sleep four
# seconds and compare times instead, and on 2026-10-03 that failed under load,
# when one suite's pytest started more than four seconds after another's. Each
# says so in a file of its own, since lines that several processes append to
# one file can overwrite each other on Windows, which failed the old way too.
# The wait is counted in looks, as comes() counts them, and the verdict is a
# look after the last pause, so a machine that stops a while cannot leave a
# suite judging on a look from before the others started.
MEET = """
    import os, time
    def test_meet():
        folder, me = os.environ["STARTED_IN"], os.path.basename(os.getcwd())
        open(os.path.join(folder, me), "w").close()
        limit = float(os.environ["WAIT_SECONDS"])

        def missing():
            return [n for n in os.environ["WAIT_FOR"].split()
                    if not os.path.exists(os.path.join(folder, n))]
        for _ in range(round(limit / 0.05)):
            if not missing():
                break
            time.sleep(0.05)
        left = missing()
        assert not left, "%s waited %gs for %s, which never started" % (me, limit, " and ".join(left))
    """


def suites_that_meet(fake_run, tmp_path, monkeypatch, seconds):
    names = ("alpha", "beta", "gamma")
    (tmp_path / "started").mkdir()
    monkeypatch.setenv("STARTED_IN", str(tmp_path / "started"))
    monkeypatch.setenv("WAIT_FOR", " ".join(names))
    monkeypatch.setenv("WAIT_SECONDS", str(seconds))
    fake_run({n: suite_with(tmp_path / "s", n, MEET) for n in names})


def test_suites_run_side_by_side_and_each_is_reported_once(fake_run, tmp_path, monkeypatch, capsys):
    suites_that_meet(fake_run, tmp_path, monkeypatch, seconds=60)
    code = rat.main(["--jobs", "3"])
    out = capsys.readouterr().out
    assert code == 0, "the three suites were never all running at once\n" + out
    for n in ("alpha", "beta", "gamma"):
        said = [ln for ln in out.splitlines() if ln.split()[:2] == ["ok", n]]
        assert len(said) == 1 and "1 passed" in said[0], out
    assert "3 suites, 3 at a time, longest first" in out


def test_one_at_a_time_the_same_suites_fail(fake_run, tmp_path, monkeypatch, capsys):
    # What keeps the test above honest. One at a time, the first suite waits
    # for two that cannot start until it ends, and the second for the third.
    suites_that_meet(fake_run, tmp_path, monkeypatch, seconds=1)
    assert rat.main(["--jobs", "1"]) == 1
    out = capsys.readouterr().out
    assert "alpha waited 1s for beta and gamma, which never started" in out, out
    assert "beta waited 1s for gamma, which never started" in out, out
    assert sum(1 for ln in out.splitlines() if ln.split()[:2] == ["ok", "gamma"]) == 1, out


# What the plugin writes down when a canary of one test passes, for a core
# suite that is a stand-in. A run holding the core refuses to pass without it.
CANARY_PASSED = [{"outcome_of": "core/tests/test_failure_canary.py::test_it", "when": when, "outcome": "passed"}
                 for when in ("setup", "call", "teardown")]


def test_one_at_a_time_keeps_the_old_order(fake_run, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(rat, "run_suite", lambda d, py, timeout=rat.SUITE_LIMIT_S, **_: (
        seen.append(d.name) or ("1 passed", 0, list(CANARY_PASSED) if d.name == rat.CANARY_SUITE else [])))
    fake_run({n: tmp_path / n for n in ("core", "gui", "amazon")}, {"amazon": 500, "core": 5})
    assert rat.main(["--jobs", "1"]) == 0
    assert seen == ["core", "gui", "amazon"]


def test_side_by_side_the_longest_start_first():
    # A suite with no time yet counts as the middle one, 517 here, and a tie
    # goes by name, so the order never depends on the order handed in.
    times = {"target": 649, "statefarm": 517, "core": 425, "gui": 5}
    assert rat.longest_first(["gui", "core", "unknown", "target", "statefarm"], times) == \
        ["target", "statefarm", "unknown", "core", "gui"]


def test_tests_yml_names_one_number_of_parts():
    """The matrix, the job's name and the --shard it hands the runner say
    the same number of parts, so a part is never run twice or left out."""
    n = ci_parts()
    text = TESTS_YML.read_text(encoding="utf-8")
    assert re.search(r"^\s*part:\s*\[%s\]\s*$" % r",\s*".join(str(k) for k in range(1, n + 1)), text, re.M)
    assert "name: tests part ${{ matrix.part }} of %d\n" % n in text
    assert "--shard ${{ matrix.part }}/%d " % n in text
    assert len(re.findall(r"--shard \$\{\{ matrix\.part \}\}/\d+", text)) == 1


def test_the_parts_cover_every_suite_once_and_finish_close_together():
    n = ci_parts()
    times = rat.load_times(REPO / "tools" / "suite_times.json")
    names = sorted(times) + ["a_new_app"]
    parts = [rat.shard_of(names, times, k, n) for k in range(1, n + 1)]
    assert sorted(x for p in parts for x in p) == sorted(names)
    assert parts == [rat.shard_of(names, times, k, n) for k in range(1, n + 1)], "not the same parts twice"
    loads = [sum(rat.expected(x, times) for x in p) for p in parts]
    assert max(loads) <= sum(loads) / n + max(times.values())


def test_no_part_of_ci_plans_far_longer_than_the_others():
    """Whole, core was planned alone in part 1 and took 36 to 45 minutes of
    the job's 45 on CI while the other parts took 25 to 28, and two runs of
    12 were stopped at the limit. As two suites, and since 2026-10-18 as
    three, the file's own plan keeps every part within a tenth of the
    average, each core suite by a time of its own. A suite that grows past
    an average part is the next to split. A new app with no time yet is
    planned as a middling suite, as in the test above, so it needs no entry
    for its first push."""
    parts = ci_parts()
    times = rat.load_times(REPO / "tools" / "suite_times.json")
    names = [n for n, _d, _kind in rat.suites(False)] + ["a_new_app"]
    assert set(rat.CORE_PARTS) <= set(times), "each core suite is planned by a time of its own"
    loads = [sum(rat.expected(n, times) for n in rat.shard_of(names, times, k, parts))
             for k in range(1, parts + 1)]
    assert max(loads) <= 1.1 * sum(loads) / parts, loads
    assert max(rat.expected(n, times) for n in names) < sum(loads) / parts


def test_no_part_of_ci_plans_past_33_minutes_of_tests():
    """On the v0.70.0 tag part 1 of eight was cancelled at the job's 45
    minute limit with nothing failed, on main too, planned from a file whose
    times had fallen behind CI's own (core-censuses 1,224 s against 1,209 to
    1,915 on CI, kroger 278 against 465, gui 234 against 582). Refreshed
    from CI, the longest of eight parts planned 2,042 s of tests, about
    35 minutes a job, with no room for a slow runner. A part planned past 33 minutes of
    tests is the sign to run more parts, so refreshing the file from CI
    says so here rather than in a cancelled run."""
    parts = ci_parts()
    times = rat.load_times(REPO / "tools" / "suite_times.json")
    names = [n for n, _d, _kind in rat.suites(False)] + ["a_new_app"]
    loads = [sum(rat.expected(n, times) for n in rat.shard_of(names, times, k, parts))
             for k in range(1, parts + 1)]
    assert max(loads) <= 33 * 60, (parts, [round(x) for x in loads])


# What core-censuses took on CI, whole, on the 0.73.0 tag and main runs the
# file was refreshed from (46538868341 and 46551987177), the longest of them.
# Its two halves are planned by that time, divided as runs here divided it.
CENSUSES_ON_CI_S = 2113
CENSUS_HALVES = ("core-censuses-1", "core-censuses-2")


def test_the_file_times_every_suite_planned_and_no_other():
    """On 0.73.0 the file still said ing took 22 s against about 850 on CI
    and core-censuses 1,360 against 2,113, and two parts of ten ran out of
    their 45 minutes. Refreshed, every suite planned has a time of its own,
    no name is left over from a suite that is gone, and the two halves of
    the censuses together hold what the one took on CI, plus at most a
    second pytest start, about evenly."""
    times = rat.load_times(REPO / "tools" / "suite_times.json")
    planned = [n for n, _d, _kind in rat.suites(False)]
    assert set(times) <= set(planned), sorted(set(times) - set(planned))
    assert set(rat.CORE_PARTS) <= set(times)
    assert set(CENSUS_HALVES) < set(rat.CORE_PARTS)
    both = sum(times[n] for n in CENSUS_HALVES)
    assert CENSUSES_ON_CI_S <= both <= CENSUSES_ON_CI_S * 1.05, both
    for name in CENSUS_HALVES:
        assert 0.4 * both <= times[name] <= 0.6 * both, (name, times[name], both)
    assert times["ing"] >= 800, times["ing"]


def test_neither_half_of_the_censuses_is_the_next_to_split():
    """A suite past an average part is the next to split. Each half is well
    under one, and may run twice its own time before it is stopped as hung,
    never less than half an hour."""
    parts = ci_parts()
    times = rat.load_times(REPO / "tools" / "suite_times.json")
    names = [n for n, _d, _kind in rat.suites(False)]
    average = sum(rat.expected(n, times) for n in names) / parts
    for name in CENSUS_HALVES:
        assert times[name] < average, (name, times[name], average)
        assert rat.limit_of(name, times) == max(rat.SUITE_LIMIT_S, int(2 * times[name])) >= 1800


def test_the_canary_runs_in_exactly_one_part_of_ci():
    parts = ci_parts()
    assert parts == 12
    times = rat.load_times(REPO / "tools" / "suite_times.json")
    names = [n for n, _d, _kind in rat.suites(False)]
    holding = [k for k in range(1, parts + 1) if rat.CANARY_SUITE in rat.shard_of(names, times, k, parts)]
    assert len(holding) == 1, holding
    assert rat.canary_part(names, times, parts) == holding[0]


def test_tests_yml_keeps_twelve_parts_of_45_minutes_and_the_runners_own_checks():
    text = TESTS_YML.read_text(encoding="utf-8")
    part_job = text[text.index("\n  part:\n"):text.index("\n  posix:\n")]
    assert "timeout-minutes: 45\n" in part_job
    assert ci_parts() == 12
    assert len(re.findall(r"--shard \$\{\{ matrix\.part \}\}/12 ", text)) == 1
    posix = text[text.index("\n  posix:\n"):]
    assert "core/tests/test_run_all_tests_parallel.py core/tests/test_run_all_tests_tool.py" in posix


def test_a_part_runs_only_its_own_suites(fake_run, tmp_path, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(rat, "run_suite", lambda d, py, timeout=rat.SUITE_LIMIT_S, **_: (seen.append(d.name) or ("1 passed", 0, [])))
    times = {"a": 100, "b": 90, "c": 20, "d": 10}
    fake_run({n: tmp_path / n for n in times}, times)
    assert rat.main(["--shard", "1/2", "--jobs", "1"]) == 0
    assert sorted(seen) == sorted(rat.shard_of(list(times), times, 1, 2)) == ["a", "d"]
    assert "part 1 of 2, 2 suites" in capsys.readouterr().out


def test_a_bad_part_is_refused():
    for bad in ("0/4", "5/4", "two", "1/0"):
        with pytest.raises(SystemExit):
            rat.parse_shard(bad)


def test_a_suite_may_run_twice_its_time_and_never_less_than_half_an_hour():
    """core outgrew a limit that was the same for every suite, so each has
    its own. A short suite, or one with no time yet, has the floor."""
    times = {"core": 1500, "gui": 23}
    assert rat.limit_of("core", times) == 3000
    assert rat.limit_of("gui", times) == rat.SUITE_LIMIT_S == 1800
    assert rat.limit_of("a_new_app", times) == rat.SUITE_LIMIT_S


def test_each_suite_is_run_with_its_own_limit(fake_run, tmp_path, monkeypatch):
    given = {}
    monkeypatch.setattr(rat, "run_suite", lambda d, py, timeout=rat.SUITE_LIMIT_S, **_: (
        given.__setitem__(d.name, timeout) or ("1 passed", 0, [])))
    fake_run({n: tmp_path / n for n in ("long", "short", "new")}, {"long": 1500, "short": 5})
    assert rat.main(["--jobs", "2"]) == 0
    assert given == {"long": 3000, "short": 1800, "new": 1800}


# The suite's one test starts a process of its own, as a test that opens a
# browser does, says which processes are its pytest and that one, then sleeps
# for ten minutes, longer than anything here waits for it, so only the runner
# can end them. The numbers are written under another name and moved into
# place, so they are there whole or not at all, wherever the runner stops the
# suite.
SLEEPY = """
    import os, subprocess, sys, time
    def test_forever():
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        with open(%(part)r, "w") as f:
            f.write(" ".join(map(str, (os.getpid(), child.pid))))
        os.replace(%(part)r, %(pid)r)
        time.sleep(600)
    """

# How long a runner gets, once a suite is out of time, to end it and come back.
ENDS_WITHIN = 60


def end_tree(pid: int) -> None:
    """End a process and what it started, when the runner left them running.
    Not with rat.stop_tree, which is what is being checked."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def started(pid_file: Path) -> tuple:
    """The suite's pytest and the process its test started, once it has."""
    return tuple(int(p) for p in pid_file.read_text().split()) if pid_file.exists() else ()


def run_watched(d: Path, limit: int, pid_file: Path):
    """rat.run_suite, failing the test when it has not come back ENDS_WITHIN
    seconds after the suite's limit, and ending what it left. Without the
    watch a runner that never ends the suite waits for the suite to end by
    itself and then looks like one that did. With a stop_tree that did
    nothing, this test used to pass that way, two minutes late."""
    late = []

    def end_what_is_left():
        pid, child = started(pid_file) or (None, None)
        still = [p for p in (pid, child) if p and alive(p)]
        late.append("run_suite had not come back %ds after the suite's %ds limit%s"
                    % (ENDS_WITHIN, limit, ", and the suite's pytest was still running" if pid in still else ""))
        with rat._RUNNING_LOCK:
            running = [proc.pid for proc in rat._RUNNING]
        for p in running + still:
            end_tree(p)
    watch = threading.Timer(limit + ENDS_WITHIN, end_what_is_left)
    watch.daemon = True
    watch.start()
    try:
        came = rat.run_suite(d, Path(sys.executable), timeout=limit)
    finally:
        watch.cancel()
        watch.join()
    assert not late, late[0]
    return came


def test_a_suite_out_of_time_fails_and_ends_what_it_started(tmp_path):
    # A limit that ran out before the suite's test started proves nothing, so
    # it is tried again with a longer one, and the first run where the test
    # did start is the one judged. Beside a full run on 2026-10-03 a suite's
    # pytest took up to 11.6s to reach its first test, past the 10s this used
    # to allow.
    pid_file = tmp_path / "pid.txt"
    d = suite_with(tmp_path, "sleepy", SLEEPY % {"part": str(tmp_path / "pid.part"), "pid": str(pid_file)})
    for limit in (10, 30, 90):
        out, code, _ = run_watched(d, limit, pid_file)
        assert code == -1 and "timed out after %ds" % limit in out, out
        if pid_file.exists():
            break
    else:
        pytest.fail("the suite's test never started, even in %ds, so this proves nothing" % limit)
    pid, child = started(pid_file)
    pytest_ended, child_ended = gone(pid), gone(child)
    for p, ended in ((pid, pytest_ended), (child, child_ended)):
        if not ended:
            end_tree(p)
    assert pytest_ended, "the stopped suite's pytest is still running"
    assert child_ended, "the process the stopped suite's test started is still running"


def test_a_second_run_waits_for_the_first_ones_lock(tmp_path):
    first, second = rat.RunLock(tmp_path), rat.RunLock(tmp_path)
    assert first.try_take()
    assert not second.try_take()
    assert second.holder()["pid"] == os.getpid()
    first.release()
    assert second.try_take()
    second.release()


# A run's stand-in. It holds the lock and starts a child in a session of its
# own, as a browser a suite's test opens can be, so on POSIX the child is
# outside the run's process group and only following the tree reaches it.
HOLDER = """
    import subprocess, sys, time
    sys.path.insert(0, %r)
    import run_all_tests as r
    lock = r.RunLock(%r)
    assert lock.try_take()
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                             start_new_session=True)
    print(child.pid, flush=True)
    time.sleep(120)
    """


def start_holder(tmp_path):
    # In a process group of its own, as a shell starts a run.
    proc = subprocess.Popen([sys.executable, "-c", textwrap.dedent(HOLDER) % (str(REPO / "tools"), str(tmp_path))],
                            stdout=subprocess.PIPE, text=True, start_new_session=True)
    child = int(proc.stdout.readline())
    return proc, child


def test_the_lock_goes_with_its_process_however_it_ends(tmp_path):
    proc, child = start_holder(tmp_path)
    try:
        assert not rat.RunLock(tmp_path).try_take()
        proc.kill()
        proc.wait(timeout=30)
        # Windows lets go of a dead process's locks soon, not at once.
        lock = rat.RunLock(tmp_path)
        assert comes(lock.try_take, looks=41, every=0.5), "a killed run still held the lock"
        lock.release()
    finally:
        end_tree(child)


def test_stop_ends_this_checkouts_run_and_what_it_started(tmp_path, capsys):
    proc, child = start_holder(tmp_path)
    try:
        assert rat.stop_earlier(rat.RunLock(tmp_path)) == 0
        assert proc.wait(timeout=30) is not None
        assert gone(child), "the run's own child was left running"
        assert "stopped the run of this checkout" in capsys.readouterr().out
    finally:
        proc.kill()
        end_tree(child)


def test_a_run_of_the_same_checkout_is_named_not_waited_for(tmp_path, capsys):
    proc, child = start_holder(tmp_path)
    try:
        assert rat.take_turn(rat.RunLock(tmp_path), replace=False) == 3
        assert "--replace" in capsys.readouterr().out
        lock = rat.RunLock(tmp_path)
        assert rat.take_turn(lock, replace=True) is None, "--replace did not take over"
        assert gone(child), "the earlier run's own child was left running"
        lock.release()
    finally:
        proc.kill()
        end_tree(child)


def test_another_checkouts_run_is_left_alone(tmp_path, capsys):
    (tmp_path / "test-run.json").write_text(json.dumps({"pid": 1, "checkout": str(tmp_path / "elsewhere")}),
                                            encoding="utf-8")
    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent("""
        import msvcrt, os, sys, time
        f = open(os.path.join(%r, "test-run.lock"), "a+")
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        print("held", flush=True)
        time.sleep(120)
        """) % str(tmp_path)], stdout=subprocess.PIPE, text=True) if os.name == "nt" else None
    if holder is None:
        pytest.skip("the lock file here is Windows' own")
    try:
        assert holder.stdout.readline().strip() == "held"
        assert rat.stop_earlier(rat.RunLock(tmp_path)) == 1
        assert "left alone" in capsys.readouterr().out
    finally:
        holder.kill()


class Hurried:
    """The time module as the runner sees it, with every wait cut to a
    moment. A run waiting for the lock tries it every 5 s."""

    def __getattr__(self, name):
        return getattr(time, name)

    @staticmethod
    def sleep(seconds):
        time.sleep(min(seconds, 0.05))


def held_without_its_file(tmp_path):
    """The lock as it is for a moment each time it changes hands. The run
    giving it up removes its file before letting go, and the run taking it
    writes its own file just after taking hold, so the lock is held while
    no file says whose run holds it."""
    held = rat.RunLock(tmp_path)
    assert held.try_take()
    held.info.unlink()
    return held


@pytest.mark.parametrize("replace", [False, True], ids=["plain", "replace"])
def test_a_run_whose_checkout_is_unknown_is_waited_for(tmp_path, monkeypatch, capsys, replace):
    # A run waiting at that moment read no checkout, which os.path.abspath
    # took for the current folder. Started from its checkout's root, as land
    # starts it, the run said an earlier run of its own checkout was going,
    # pid None, and stopped with 3 (seen 2026-10-05). With --replace it said
    # it was stopping that run and stopped nothing.
    held = held_without_its_file(tmp_path)
    monkeypatch.chdir(rat.REPO)
    monkeypatch.setattr(rat, "time", Hurried())
    lock = rat.RunLock(tmp_path)
    read, real = [], lock.holder

    def holder():
        read.append(real())
        # Given up once the run has read it twice, so the run has waited
        # and read it again rather than stopped or gone ahead.
        if len(read) == 2:
            held.release()
        return read[-1]
    lock.holder = holder
    try:
        code = rat.take_turn(lock, replace=replace)
        out = capsys.readouterr().out
        assert code is None, out
        assert read == [{}, {}], read
        assert "this checkout" not in out and "same checkout" not in out and "None" not in out, out
        other = rat.RunLock(tmp_path)
        try:
            assert not other.try_take(), "the run went ahead without the lock"
        finally:
            other.release()
    finally:
        lock.release()
        held.release()


def test_stop_leaves_a_run_whose_checkout_is_unknown_alone(tmp_path, monkeypatch, capsys):
    # Met at that moment, --stop from the checkout's root said it had
    # stopped this checkout's run, pid None, and stopped nothing.
    held = held_without_its_file(tmp_path)
    monkeypatch.chdir(rat.REPO)
    try:
        code = rat.stop_earlier(rat.RunLock(tmp_path))
        out = capsys.readouterr().out
        assert code == 1 and "left alone" in out, out
        assert "this checkout" not in out and "None" not in out, out
    finally:
        held.release()


def test_a_run_lets_go_of_the_lock_only_once_its_file_is_gone(tmp_path):
    # Hence that moment with no file. Removed after letting go, the file
    # could be the next holder's, and that run would go unnamed to the end,
    # out of reach of --stop.
    lock = rat.RunLock(tmp_path)
    assert lock.try_take()
    file, there = lock.file, []

    class Watched:
        """The lock's file. Letting go of the lock goes through its number
        or its close, and each notes whether test-run.json is still there."""
        def __getattr__(self, name):
            if name in ("fileno", "close"):
                there.append(lock.info.exists())
            return getattr(file, name)
    lock.file = Watched()
    lock.release()
    assert there and not any(there), there
    assert file.closed


def test_stop_tree_ends_a_process_beside_its_caller_but_never_the_caller():
    # Started plainly, so on POSIX it is in this test's process group, as any
    # process a test starts is. stop_tree used to end that whole group, which
    # is this test's own pytest and, inside a run, the runner and every suite.
    proc = subprocess.Popen([sys.executable, "-c", textwrap.dedent("""
        import subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        print(child.pid, flush=True)
        time.sleep(120)
        """)], stdout=subprocess.PIPE, text=True)
    child = int(proc.stdout.readline())
    try:
        rat.stop_tree(proc.pid)
        assert proc.wait(timeout=30) is not None
        assert gone(child), "what it started was left running"
    finally:
        proc.kill()
        end_tree(child)


@pytest.mark.skipif(os.name == "nt", reason="taskkill pauses nothing")
def test_stop_tree_never_leaves_its_process_paused(monkeypatch):
    # stop_tree pauses the process before it reads the tree below it, so it
    # starts nothing more. A second Ctrl+C while the tree was read left a
    # suite paused for good and the runner waiting on it.
    def interrupted(pid):
        raise KeyboardInterrupt
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    monkeypatch.setattr(rat, "descendants", interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            rat.stop_tree(proc.pid)
        try:
            ended = proc.wait(timeout=30) == -signal.SIGKILL
        except subprocess.TimeoutExpired:
            ended = False
        assert ended, "the process was left paused, not ended"
    finally:
        proc.kill()


def test_a_suite_out_of_time_is_not_the_end_of_the_run(fake_run, tmp_path, monkeypatch, capsys):
    # The slow suite is stopped at 3s while the steady one is still starting
    # or asleep, and that one goes on to pass. On POSIX every suite is in the
    # runner's process group, and stopping the first suite out of time used
    # to end that group, which is the runner and every suite in it.
    fake_run({"slow": suite_with(tmp_path / "s", "slow", """
                  import time
                  def test_forever():
                      time.sleep(60)
                  """),
              "steady": suite_with(tmp_path / "s", "steady", """
                  import time
                  def test_a_while():
                      time.sleep(6)
                  """)})
    real = rat.run_suite
    monkeypatch.setattr(rat, "run_suite",
                        lambda d, py, timeout=rat.SUITE_LIMIT_S, **kw: real(d, py, timeout=3 if d.name == "slow" else timeout,
                                                                             **kw))
    assert rat.main(["--jobs", "2"]) == 1
    lines = capsys.readouterr().out.splitlines()
    out = "\n".join(lines)
    assert any(ln.split()[:2] == ["FAIL", "slow"] and "timed out after 3s" in ln for ln in lines), out
    assert any(ln.split()[:2] == ["ok", "steady"] and "1 passed" in ln for ln in lines), out
    assert "1 passed, 0 failed" in out, out


# A test still running when its suite ran out of time used to leave only the
# dots of the tests before it. On 2026-10-06 the homedepot suite sat in its
# 38th test for half an hour and nothing said where. Now pytest's faulthandler
# writes every thread's stack into the suite's output once a test has run
# stacks_after seconds, SOON in these tests. This suite's test starts a thread
# of its own, waits until its stacks are due, says so, then sleeps for ten
# minutes, so only the runner can end it.
SOON = 2
STUCK = """
    import os, threading, time
    def a_helper_that_waits(gate):
        gate.wait()
    def test_never_ends():
        gate = threading.Event()
        threading.Thread(target=a_helper_that_waits, args=(gate,), daemon=True).start()
        time.sleep(%(due)d)
        with open(%(part)r, "w") as f:
            f.write("due")
        os.replace(%(part)r, %(mark)r)
        time.sleep(600)
    """


def main_watched(argv, limit: int) -> int:
    """rat.main, failing the test when it has not come back ENDS_WITHIN
    seconds after a suite's limit, and ending what it left, as run_watched
    does for a single suite."""
    late = []

    def end_what_is_left():
        late.append("the run had not come back %ds after the suite's %ds limit" % (ENDS_WITHIN, limit))
        with rat._RUNNING_LOCK:
            running = [proc.pid for proc in rat._RUNNING]
        for p in running:
            end_tree(p)
    watch = threading.Timer(limit + ENDS_WITHIN, end_what_is_left)
    watch.daemon = True
    watch.start()
    try:
        code = rat.main(argv)
    finally:
        watch.cancel()
        watch.join()
    assert not late, late[0]
    return code


def printed_places(out: str, tmp_path: Path) -> list:
    """Which folders of this machine the printed lines name. The line saying
    where the whole output went is left out, since that folder is the
    test's own here and the checkout's at home."""
    lines = [ln for ln in out.splitlines() if not ln.strip().startswith("whole output in ")]
    text = "\n".join(lines).lower()
    return [p for p in {tmp_path, Path.home(), Path(sys.prefix), Path(sys.base_prefix)} if str(p).lower() in text]


def test_a_test_out_of_time_leaves_every_threads_stack_in_the_kept_output(fake_run, tmp_path, monkeypatch,
                                                                          capsys):
    mark = tmp_path / "due"
    fake_run({"stuck": suite_with(tmp_path / "s", "stuck", STUCK % {
        "due": SOON + 3, "part": str(tmp_path / "due.part"), "mark": str(mark)})})
    real, now = rat.run_suite, {}
    monkeypatch.setattr(rat, "run_suite",
                        lambda d, py, timeout=1800, **kw: real(d, py, timeout=now["limit"], stacks_after=SOON, **kw))
    # A limit that ran out before the stacks were due proves nothing, so it is
    # tried again with a longer one, as for the test that only sleeps above.
    for limit in (10, 30, 90):
        now["limit"] = limit
        assert main_watched(["--jobs", "1"], limit) == 1
        out = capsys.readouterr().out
        if mark.exists():
            break
    else:
        pytest.fail("the suite's test never reached the time its stacks were due, even in %ds" % limit)
    kept = (tmp_path / "test-output" / "stuck.log").read_text(encoding="utf-8")
    assert "Timeout (0:00:%02d)!" % SOON in kept, kept
    assert re.search(r'File ".*test_it\.py", line \d+ in test_never_ends\n', kept), kept
    assert re.search(r'File ".*test_it\.py", line \d+ in a_helper_that_waits\n', kept), kept
    assert kept.rstrip().endswith("timed out after %ds, the suite was stopped" % limit), kept
    lines = out.splitlines()
    assert any(ln.split()[:2] == ["FAIL", "stuck"] and "timed out after %ds" % limit in ln for ln in lines), out
    assert ("       every thread's stack, written once a test had run %ds, is in the whole output" % SOON
            in lines), out
    # The stacks name each file by its place on the machine, so none of them
    # is printed, only where they are.
    assert "File " not in out and "most recent call first" not in out, out
    assert not printed_places(out, tmp_path), out


SLOW = """
    import time
    def test_slow():
        time.sleep(%(seconds)d)
    """


def test_stacks_written_during_a_test_that_passed_leave_its_summary_alone(fake_run, tmp_path, monkeypatch,
                                                                          capsys):
    # The suite's errors are read in the order they were written. They used
    # to come after pytest's last line, which is read as the suite's summary,
    # so the summary would have been the end of a stack, with a place on the
    # machine in it, and the suite's tests not counted.
    fake_run({"slow": suite_with(tmp_path / "s", "slow", SLOW % {"seconds": SOON + 3})})
    real, seen = rat.run_suite, []

    def run_suite(d, py, timeout=1800, **kw):
        came = real(d, py, timeout=timeout, stacks_after=SOON, **kw)
        seen.append(came[0])
        return came
    monkeypatch.setattr(rat, "run_suite", run_suite)
    assert rat.main(["--jobs", "1"]) == 0
    out = capsys.readouterr().out
    lines = [ln for ln in seen[0].splitlines() if ln.strip()]
    at = [i for i, ln in enumerate(lines) if "Timeout (0:00:%02d)!" % SOON in ln]
    assert at, "no stacks were written, so this proves nothing\n" + seen[0]
    assert re.search(r"\b1 passed\b", lines[-1]) and at[-1] < len(lines) - 1, seen[0]
    assert any(ln.split()[:2] == ["ok", "slow"] and "1 passed" in ln for ln in out.splitlines()), out
    assert "1 passed, 0 failed" in out, out
    assert not printed_places(out, tmp_path), out


GONE = """
    import os, time
    def test_ends_its_own_pytest():
        time.sleep(%(seconds)d)
        os._exit(3)
    """


def test_a_suite_that_ended_after_its_stacks_were_written_prints_none_of_them(fake_run, tmp_path, monkeypatch,
                                                                              capsys):
    # pytest ends with no summary at all, so the last line of the output is
    # the end of a stack, and that line was the one printed for the suite.
    fake_run({"gone": suite_with(tmp_path / "s", "gone", GONE % {"seconds": SOON + 3})})
    real = rat.run_suite
    monkeypatch.setattr(rat, "run_suite",
                        lambda d, py, timeout=1800, **kw: real(d, py, timeout=timeout, stacks_after=SOON, **kw))
    assert rat.main(["--jobs", "1"]) == 1
    out = capsys.readouterr().out
    assert any(ln.split()[:2] == ["FAIL", "gone"] for ln in out.splitlines()), out
    assert "every thread's stack, written once a test had run %ds, is in the whole output" % SOON in out, out
    assert "File " not in out and "most recent call first" not in out, out
    assert not printed_places(out, tmp_path), out
    kept = (tmp_path / "test-output" / "gone.log").read_text(encoding="utf-8")
    assert re.search(r'File ".*test_it\.py", line \d+ in test_ends_its_own_pytest\n', kept), kept


def test_a_stack_is_taken_out_whole_and_what_was_around_it_kept():
    # A stack can start in the middle of a line of dots, Python 3.14 names a
    # thread in its header, and a crash writes stacks with no timeout first,
    # which on 3.14 end with the C stack, as it wrote them in WSL.
    timed_out = [
        "....Timeout (0:05:00)!",
        "Thread 0x00007f3a2b1c4640 [Thread-1 (serve_fo] (most recent call first):",
        '  File "/home/jane/work/selectors.py", line 415 in select',
        "  ...",
        "",
        "Current thread 0x000041b0 (most recent call first):",
        '  File "C:\\Users\\jane\\work\\test_x.py", line 5 in test_x',
        "  <no Python frame>",
        "..",
        "timed out after 1800s, the suite was stopped",
    ]
    assert rat.without_stacks(timed_out) == (
        ["....", "..", "timed out after 1800s, the suite was stopped"],
        "every thread's stack, written once a test had run 300s, is in the whole output")
    crashed = [
        ".",
        "Fatal Python error: Segmentation fault",
        "",
        "Stack (most recent call first):",
        '  File "/home/jane/work/test_x.py", line 9 in test_y',
        "Extension modules: greenlet._greenlet (total: 1)",
    ]
    assert rat.without_stacks(crashed) == (
        [".", "Fatal Python error: Segmentation fault", "", "Extension modules: greenlet._greenlet (total: 1)"],
        "every thread's stack is in the whole output")
    crashed_on_314 = [
        ".Fatal Python error: Segmentation fault",
        "",
        "Current thread 0x0000781e8e67c1c0 [python3] (most recent call first):",
        '  File "/home/jane/work/test_x.py", line 18 in test_crashes',
        '  File "<frozen runpy>", line 198 in _run_module_as_main',
        "",
        "Current thread's C stack trace (most recent call first):",
        '  Binary file "/home/jane/work/.venv/bin/python", at _Py_DumpStack+0x4a [0x47728a]',
        '  Binary file "/home/jane/work/.venv/bin/python" [0x5044d7]',
        '  Binary file "/usr/lib/x86_64-linux-gnu/libc.so.6", at pthread_kill+0x11c [0x781e8e4a61ac]',
        "  <truncated rest of calls>",
    ]
    assert rat.without_stacks(crashed_on_314) == (
        [".Fatal Python error: Segmentation fault", ""], "every thread's stack is in the whole output")
    assert rat.without_stacks(["...", "1 passed in 0.01s"]) == (["...", "1 passed in 0.01s"], None)


# A real run of two suites side by side, with signals as a run started at a
# terminal has them, whatever this test was started with.
RUN = """
    import signal, sys
    from pathlib import Path
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    sys.path.insert(0, %(tools)r)
    import run_all_tests as r
    here = Path(%(here)r)
    r.OUTPUT, r.TIMES, r.LOCK_DIR = here / "test-output", here / "times.json", here / "lock"
    r.candidates = lambda: []
    r.python_for = lambda d, kind, spares, pin=None: (Path(sys.executable), [])
    r.suites = lambda quick: [(n, here / n, "app") for n in ("sleepy", "drowsy")]
    raise SystemExit(r.main(["--jobs", "2"]))
    """


@pytest.mark.skipif(os.name == "nt", reason="Ctrl+C and a closed console reach every process there")
@pytest.mark.parametrize("name", ["SIGINT", "SIGHUP", "SIGTERM"], ids=["ctrl-c", "hangup", "term"])
def test_ctrl_c_a_closed_terminal_or_term_ends_every_suite_of_the_run(tmp_path, name):
    # Each is sent to the run's process group, as Ctrl+C, a closed terminal
    # and kill -TERM send it. Every suite is in that group, so each hears it
    # as the runner does. On 2026-10-03 suites were tried in sessions of
    # their own, which none of these reach. The runner then had to pass them
    # on, and lost suites when a closed terminal sent two HUPs 0.3ms apart.
    log = tmp_path / "run.log"
    pid_files = [tmp_path / (n + ".pid") for n in ("sleepy", "drowsy")]
    for f in pid_files:
        suite_with(tmp_path, f.stem, SLEEPY % {"part": str(f.with_suffix(".part")), "pid": str(f)})
    with open(log, "w") as out:
        run = subprocess.Popen([sys.executable, "-c", textwrap.dedent(RUN) % {"tools": str(REPO / "tools"),
                                                                              "here": str(tmp_path)}],
                               stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    procs = []
    try:
        comes(lambda: run.poll() is not None or all(f.exists() for f in pid_files),
              looks=451, every=0.2)
        assert all(f.exists() for f in pid_files), "the suites never started\n" + log.read_text()
        procs = [p for f in pid_files for p in started(f)]
        os.killpg(run.pid, getattr(signal, name))
        try:
            run.wait(timeout=60)
            still_going = False
        except subprocess.TimeoutExpired:
            still_going = True
        assert not still_going, "the run was still going 60s after %s\n%s" % (name, log.read_text())
        left = [p for p in procs if not gone(p)]
        assert not left, "after %s the suites' processes %s were still running\n%s" % (name, left, log.read_text())
    finally:
        # The whole run, and what it started, never with rat.stop_tree.
        try:
            os.killpg(run.pid, signal.SIGKILL)
        except OSError:
            pass
        for p in procs:
            end_tree(p)


def test_a_run_inside_a_test_takes_no_lock(fake_run, tmp_path, monkeypatch):
    def must_not_wait(lock, replace):
        raise AssertionError("a run inside a test waited for the machine's lock")
    monkeypatch.setattr(rat, "take_turn", must_not_wait)
    monkeypatch.setattr(rat, "run_suite", lambda d, py, timeout=rat.SUITE_LIMIT_S, **_: ("1 passed", 0, []))
    fake_run({"only": tmp_path / "only"})
    assert os.environ.get("PYTEST_CURRENT_TEST")
    assert rat.main(["--jobs", "2"]) == 0


def test_each_run_keeps_its_times_and_writes_them_only_when_asked(fake_run, tmp_path, monkeypatch):
    monkeypatch.setattr(rat, "run_suite", lambda d, py, timeout=rat.SUITE_LIMIT_S, **_: ("1 passed", 0, []))
    fake_run({"x": tmp_path / "x", "y": tmp_path / "y"}, {"x": 7})
    assert rat.main(["--jobs", "2"]) == 0
    assert set(json.loads((tmp_path / "test-output" / "times.json").read_text())) == {"x", "y"}
    assert json.loads((tmp_path / "times.json").read_text()) == {"x": 7}
    assert rat.main(["--jobs", "2", "--write-times"]) == 0
    assert set(json.loads((tmp_path / "times.json").read_text())) == {"x", "y"}


# -- which times order a run ---------------------------------------------------

def as_from_a_terminal(monkeypatch):
    """main() as a run started from a terminal makes it, taking the machine's
    lock, here the one in the folder fake_run points LOCK_DIR at, with two
    suites at a time as this machine's own number. Called in the test
    itself, since pytest names the test afresh in each phase."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv(rat.IN_RUN, raising=False)
    monkeypatch.setenv("PAPERPULL_TEST_JOBS", "2")


class Clock:
    """The time module as the runner sees it, where a suite takes the
    seconds the test gives it and nothing else moves the clock."""

    def __init__(self):
        self.now = 1_000_000.0

    def __getattr__(self, name):
        return getattr(time, name)

    def time(self):
        return self.now


class InOrder:
    """A ThreadPoolExecutor that does each task as it is handed in, so the
    order a run starts its suites in can be read."""

    def __init__(self, max_workers=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def map(self, fn, items):
        return [fn(item) for item in items]

    def submit(self, fn, *args):
        done = concurrent.futures.Future()
        try:
            done.set_result(fn(*args))
        except BaseException as e:
            done.set_exception(e)
        return done


def timed_suites(monkeypatch, took: dict, failing=(), empty=(), canary_ran=True):
    """Suites that take the seconds given, as the clock the run reads has
    it. Each one named in failing fails, each named in empty collects no
    test, and each given None runs out of its time. The core suite's canary
    passes when canary_ran. Hands back the order the run started them in
    and the limit each was given."""
    clock = Clock()
    monkeypatch.setattr(rat, "time", clock)
    monkeypatch.setattr(rat, "ThreadPoolExecutor", InOrder)
    started, limits = [], {}

    def run_suite(d, py, timeout=rat.SUITE_LIMIT_S, **_):
        started.append(d.name)
        limits[d.name] = timeout
        if took[d.name] is None:
            clock.now += timeout
            return "timed out after %ds, the suite was stopped" % timeout, -1, []
        clock.now += took[d.name]
        if d.name in failing:
            return "1 failed in %ds" % took[d.name], 1, []
        if d.name in empty:
            return "no tests ran in %ds" % took[d.name], 5, []
        canary = list(CANARY_PASSED) if d.name == rat.CANARY_SUITE and canary_ran else []
        return "1 passed in %ds" % took[d.name], 0, canary
    monkeypatch.setattr(rat, "run_suite", run_suite)
    return started, limits


def record_of(tmp_path) -> Path:
    return tmp_path / "lock" / rat.RECORD


def test_a_suite_that_grew_starts_first_on_the_next_run_here(fake_run, tmp_path, monkeypatch, capsys):
    # amfam's case on 2026-10-06. The file said 171s, the suite took 865s,
    # and the next run started it about 1066s in, last.
    took = {"grew": 865, "big": 780, "mid": 410, "small": 95}
    fake_run({n: tmp_path / n for n in took}, {"grew": 171, "big": 800, "mid": 400, "small": 100})
    as_from_a_terminal(monkeypatch)
    started, _ = timed_suites(monkeypatch, took)
    assert rat.main(["--jobs", "2"]) == 0
    assert started == ["big", "mid", "grew", "small"], "with no record yet, the file orders the run"
    out = capsys.readouterr().out
    assert "\n   grew             865s here, it says 171s\n" in out, out
    assert not any(ln.split()[:1] in (["big"], ["mid"], ["small"]) for ln in out.splitlines()), out
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == took

    started.clear()
    assert rat.main(["--jobs", "2"]) == 0
    assert started == ["grew", "big", "mid", "small"]
    assert "4 suites, 2 at a time, longest first, with this machine's times of " in capsys.readouterr().out


def test_a_run_here_takes_the_longer_of_the_record_and_the_file(fake_run, tmp_path, monkeypatch):
    # "shrank" was written short by a run of an older branch, where it had
    # fewer tests, and still starts first, while "grew" outgrew its entry and
    # starts before suites the file says are longer. A suite only the record
    # knows is placed by it. The limits follow the same times.
    took = dict.fromkeys(("grew", "shrank", "steady", "only_here"), 1)
    fake_run({n: tmp_path / n for n in took}, {"grew": 400, "shrank": 1300, "steady": 450})
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps({"grew": 1200, "shrank": 500, "steady": 450, "only_here": 1000}),
                                   encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    started, limits = timed_suites(monkeypatch, took)
    assert rat.main(["--jobs", "2"]) == 0
    assert started == ["shrank", "grew", "only_here", "steady"]
    assert limits == {"shrank": 2600, "grew": 2400, "only_here": 2000, "steady": 1800}


def test_a_run_that_holds_no_lock_neither_reads_nor_writes_the_record(fake_run, tmp_path, monkeypatch):
    # As every run inside a test, these tests' own included. The record a
    # test's run read would make its order depend on this machine, and a
    # record it wrote would hold the times of suites of a test's making.
    took = {"long": 100, "short": 1}
    fake_run({n: tmp_path / n for n in took}, {"long": 100, "short": 1})
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps({"short": 5000}), encoding="utf-8")
    started, limits = timed_suites(monkeypatch, took)
    assert os.environ.get("PYTEST_CURRENT_TEST")
    assert rat.main(["--jobs", "2"]) == 0
    assert started == ["long", "short"]
    assert limits == {"long": 1800, "short": 1800}
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == {"short": 5000}


def test_a_suite_that_failed_or_ran_out_of_time_keeps_the_time_it_had(fake_run, tmp_path, monkeypatch):
    # One stopped at its limit would have its limit doubled for the next
    # run, and one that broke at once would be started last. Both kinds of
    # file are kept the same way.
    took = {"passes": 300, "broke": 3, "hung": None, "new": 50}
    kept = {"broke": 500, "hung": 700}
    fake_run({n: tmp_path / n for n in took}, dict(kept))
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps(kept), encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    timed_suites(monkeypatch, took, failing=("broke",))
    assert rat.main(["--jobs", "2", "--write-times"]) == 1
    want = {"passes": 300, "broke": 500, "hung": 700, "new": 50}
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == want
    assert json.loads((tmp_path / "times.json").read_text(encoding="utf-8")) == want
    # Beside the run's output every suite's time stays as it went.
    assert json.loads((tmp_path / "test-output" / "times.json").read_text(encoding="utf-8")) == \
        {"passes": 300, "broke": 3, "hung": 1800, "new": 50}


def test_a_suite_that_ran_no_test_or_lacked_a_library_keeps_the_time_it_had(fake_run, tmp_path, monkeypatch):
    # A suite that collected nothing ends at once with an exit code that
    # passes it, and one run without a library it wanted skips what needs
    # it, so neither took as long as it takes.
    took = {"empty": 2, "lacking": 40, "full": 300}
    kept = {"empty": 400, "lacking": 600}
    fake_run({n: tmp_path / n for n in took}, dict(kept))
    monkeypatch.setattr(rat, "python_for", lambda d, kind, spares, pin=None: (
        Path(sys.executable), ["openpyxl"] if d.name == "lacking" else []))
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps(kept), encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    timed_suites(monkeypatch, took, empty=("empty",))
    assert rat.main(["--jobs", "2", "--write-times"]) == 0
    want = {"empty": 400, "lacking": 600, "full": 300}
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == want
    assert json.loads((tmp_path / "times.json").read_text(encoding="utf-8")) == want


@pytest.mark.parametrize("core_ran_nothing", [True, False], ids=["core-collected-nothing", "canary-gone"])
def test_a_run_refused_for_its_canary_keeps_no_times(fake_run, tmp_path, monkeypatch, capsys, core_ran_nothing):
    # Found in review on 2026-10-07. A core suite that collected nothing
    # passes by its exit code in a second or two, and one whose canary was
    # deleted or deselected passes by its own, while the run is refused.
    # Kept, either time would start core last. A refused run keeps no time
    # at all, since what refused it says the run was not as runs are.
    took = {"core": 2, "app": 300}
    kept = {"core": 900, "app": 250}
    fake_run({n: tmp_path / n for n in took}, dict(kept))
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps(kept), encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    timed_suites(monkeypatch, took, empty=("core",) if core_ran_nothing else (), canary_ran=False)
    assert rat.main(["--jobs", "2", "--write-times"]) == 1
    assert "THE PRIVACY CANARY DID NOT RUN." in capsys.readouterr().out
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == kept
    assert json.loads((tmp_path / "times.json").read_text(encoding="utf-8")) == kept


@pytest.mark.parametrize("pins, said", [
    ("playwright==1.64.0\n", "NOT EVERY SUITE RAN ON PLAYWRIGHT 1.64.0."),
    ("playwright>=1.51,<1.65\n", "CANNOT TELL WHICH PLAYWRIGHT CI RUNS, SO NO SUITE RAN."),
], ids=["another release", "no one release pinned"])
def test_a_run_refused_for_its_playwright_keeps_no_times(fake_run, tmp_path, monkeypatch, capsys, pins, said):
    # The interpreter is heard as holding 1.63.0, whatever it holds, so the
    # posix job's, which holds none, is held to a pin as well.
    took, kept = {"app": 300}, {"app": 250}
    fake_run({n: tmp_path / n for n in took}, dict(kept))
    monkeypatch.setitem(rat._ASKED, str(Path(sys.executable)), {
        "found": ["pytest", "paperpull_core", "pypdf", "playwright"], "playwright": "1.63.0",
        "chromium": None, "package": None, "failed": None})
    (tmp_path / "pins.in").write_text(pins, encoding="utf-8")
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps(kept), encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    timed_suites(monkeypatch, took)
    assert rat.main(["--jobs", "2", "--write-times"]) == 1
    assert said in capsys.readouterr().out
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == kept
    assert json.loads((tmp_path / "times.json").read_text(encoding="utf-8")) == kept


@pytest.mark.parametrize("flags", [["--quick"], ["--shard", "1/2"]], ids=["quick", "part"])
def test_a_quick_run_or_a_part_leaves_the_record_alone(fake_run, tmp_path, monkeypatch, flags):
    # Each runs a few suites, and a suite beside a few others is quicker
    # than beside sixty.
    took = {"a": 10, "b": 20}
    fake_run({n: tmp_path / n for n in took}, {"a": 100, "b": 90})
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps({"a": 100, "b": 90}), encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    timed_suites(monkeypatch, took)
    assert rat.main(["--jobs", "2"] + flags) == 0
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == {"a": 100, "b": 90}


@pytest.mark.parametrize("flags", [["--jobs", "1"], ["--jobs", "3"]], ids=["fewer", "more"])
def test_a_run_of_another_number_at_a_time_leaves_the_record_alone(fake_run, tmp_path, monkeypatch, flags):
    # The record holds runs as they go here. A suite beside one other is
    # quicker than beside five, and beside eight slower.
    took = {"a": 10, "b": 20}
    fake_run({n: tmp_path / n for n in took}, {"a": 100, "b": 90})
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps({"a": 100, "b": 90}), encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    timed_suites(monkeypatch, took)
    assert rat.main(flags) == 0
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == {"a": 100, "b": 90}
    assert rat.main([]) == 0, "at this machine's own number it is written"
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == took


def test_a_suite_timed_past_its_limit_keeps_the_time_it_had(fake_run, tmp_path, monkeypatch):
    # Only the clock moving, or the machine asleep while the suite ran, can
    # time a suite that passed past its limit. Kept, such a time made the
    # next limit as long, and one of more than 49.7 days ends a run on
    # Windows, since no wait can be that long.
    took = {"stepped": 5000, "fine": 100}
    fake_run({n: tmp_path / n for n in took}, {"fine": 90})
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps({"stepped": 300}), encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    _, limits = timed_suites(monkeypatch, took)
    assert rat.main(["--jobs", "2", "--write-times"]) == 0
    assert limits["stepped"] == 1800
    assert json.loads(record_of(tmp_path).read_text(encoding="utf-8")) == {"stepped": 300, "fine": 100}
    assert json.loads((tmp_path / "times.json").read_text(encoding="utf-8")) == {"fine": 100}


def test_a_part_plans_by_the_file_alone_whatever_the_record_says(fake_run, tmp_path, monkeypatch, capsys):
    # Every part works out the split for itself, on a machine of its own, so
    # a record one of them could see would give two parts different splits.
    entries = {"a": 100, "b": 90, "c": 20, "d": 10}
    fake_run({n: tmp_path / n for n in entries}, entries)
    record_of(tmp_path).parent.mkdir()
    record_of(tmp_path).write_text(json.dumps({"d": 500, "c": 1500}), encoding="utf-8")
    as_from_a_terminal(monkeypatch)
    started, limits = timed_suites(monkeypatch, dict.fromkeys(entries, 1))
    assert rat.main(["--shard", "1/2", "--jobs", "2"]) == 0
    assert sorted(started) == sorted(rat.shard_of(list(entries), entries, 1, 2)) == ["a", "d"]
    assert limits == {"a": 1800, "d": 1800}
    assert "with this machine's times" not in capsys.readouterr().out


def test_a_write_cut_short_leaves_the_record_as_it_was(tmp_path, monkeypatch):
    # A full disk, or a run ended while it wrote. Written in place, the
    # record would be left half written, and read as no record at all.
    record = tmp_path / rat.RECORD
    record.write_text(json.dumps({"a": 1}), encoding="utf-8")
    before = record.read_bytes()
    real_open = io.open

    class CutShort:
        """A file that takes half of what is written to it, then fails."""

        def __init__(self, f):
            self.f = f

        def write(self, text):
            self.f.write(text[:len(text) // 2])
            raise OSError("no space left on the device")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.f.close()
            return False

        def __getattr__(self, name):
            return getattr(self.f, name)

    def cut_short(file, mode="r", *args, **kwargs):
        f = real_open(file, mode, *args, **kwargs)
        return CutShort(f) if "w" in mode else f
    monkeypatch.setattr(io, "open", cut_short)
    try:
        with pytest.raises(OSError):
            rat.replace_times(record, {"a": 2, "b": 3})
    finally:
        monkeypatch.undo()
    assert record.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == [rat.RECORD], "a part of the write was left behind"


def test_a_record_held_open_for_a_moment_is_still_replaced(tmp_path, monkeypatch, capsys):
    # Windows refuses to replace a file another process holds open, as a
    # virus scan does for a moment after a file is written.
    monkeypatch.setattr(rat, "OUTPUT", tmp_path / "test-output")
    (tmp_path / "lock").mkdir()
    record = tmp_path / "lock" / rat.RECORD
    record.write_text(json.dumps({"a": 1}), encoding="utf-8")
    real_replace, refused = os.replace, []

    def held_twice(src, dst):
        if len(refused) < 2:
            refused.append(dst)
            raise PermissionError(13, "the file is in use")
        real_replace(src, dst)
    monkeypatch.setattr(rat.os, "replace", held_twice)
    monkeypatch.setattr(rat, "time", Hurried())
    rat.keep_times({"a": 2}, {"a": 2}, write=False, record=record)
    assert len(refused) == 2
    assert json.loads(record.read_text(encoding="utf-8")) == {"a": 2}
    assert capsys.readouterr().out == ""

    # Held for good, the record stays as it was, and the run says so by the
    # file's name alone, since its place could name the person.
    monkeypatch.setattr(rat.os, "replace", lambda src, dst: (_ for _ in ()).throw(PermissionError(13, "in use")))
    rat.keep_times({"a": 3}, {"a": 3}, write=False, record=record)
    assert json.loads(record.read_text(encoding="utf-8")) == {"a": 2}
    assert capsys.readouterr().out == "could not keep this run's times in %s, PermissionError\n" % rat.RECORD
    assert [p.name for p in (tmp_path / "lock").iterdir()] == [rat.RECORD]
    assert json.loads((tmp_path / "test-output" / "times.json").read_text(encoding="utf-8")) == {"a": 3}


def test_times_that_are_not_seconds_are_left_out(tmp_path):
    # Infinity would end the run, since a limit is a whole number of seconds,
    # and so would a time a limit could not wait for, far past a day.
    f = tmp_path / "times.json"
    f.write_text('{"a": 5, "b": "slow", "c": -1, "d": Infinity, "e": NaN, "f": true, "g": null, "h": 2.5, '
                 '"i": 86400, "j": 86401, "k": 1e308, "l": %s}' % ("9" * 400), encoding="utf-8")
    assert rat.load_times(f) == {"a": 5.0, "h": 2.5, "i": 86400.0}
    f.write_text("[1, 2]", encoding="utf-8")
    assert rat.load_times(f) == {}
    f.write_text('{"a": 5', encoding="utf-8")
    assert rat.load_times(f) == {}
    f.write_bytes(b'\xef\xbb\xbf{"a": 5}')
    assert rat.load_times(f) == {"a": 5.0}
    assert rat.load_times(tmp_path / "missing.json") == {}


# Two full runs of 2026-10-06 at 20:17 and 21:19, as (entry in the file the
# second ran with, seconds it took then). amfam and meijer had grown in a
# land between them, walmart a little.
ENTRY_AND_TOOK = {
    "core": (1284, 1270), "target": (832, 773), "statefarm": (769, 785), "bestbuy": (500, 483),
    "pge": (432, 441), "etrade": (338, 332), "applecard": (289, 299), "golden1": (287, 338),
    "newrez": (273, 281), "att": (263, 278), "apple": (252, 234), "homedepot": (158, 153),
    "github": (149, 154), "ally": (128, 120), "kroger": (116, 121), "tsp": (9, 6),
    "amfam": (171, 865), "meijer": (406, 815), "walmart": (336, 433),
}


def test_the_suites_far_behind_the_file_are_the_ones_that_grew():
    entries = {n: e for n, (e, _t) in ENTRY_AND_TOOK.items()}
    measured = {n: t for n, (_e, t) in ENTRY_AND_TOOK.items()}
    measured["newapp"] = 900
    # The new app counts as the middle entry, 287s, as it does in the order.
    assert rat.behind(measured, entries) == [("amfam", 865, 171), ("newapp", 900, None), ("meijer", 815, 406)]


def test_a_busy_machine_names_no_suite_as_behind():
    # Everything 1.8 times as slow, as on a busy night. Measured against the
    # file alone, core would be 1027s behind.
    entries = {n: e for n, (e, _t) in ENTRY_AND_TOOK.items() if n not in ("amfam", "meijer", "walmart")}
    assert rat.behind({n: 1.8 * e for n, e in entries.items()}, entries) == []
    slow = {n: 1.8 * e for n, e in entries.items()}
    slow["kroger"] = 1.8 * 116 * 3
    assert rat.behind(slow, entries) == [("kroger", slow["kroger"], 116)]


def test_the_default_is_a_quarter_of_the_processors_at_most_six(monkeypatch):
    monkeypatch.delenv("PAPERPULL_TEST_JOBS", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 24)
    assert rat.default_jobs() == 6
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    assert rat.default_jobs() == 1
    monkeypatch.setenv("PAPERPULL_TEST_JOBS", "3")
    assert rat.default_jobs() == 3
