"""python tests/test_detect.py : checks trip detection on the invented sample, in both export formats."""
import json, subprocess, sys, tempfile
from pathlib import Path

root = Path(__file__).parent.parent
want = ["Porto", "United States", "Faro", "Morocco", "Japan"]
results = []
for extra in ([], ["--iphone"]):
    with tempfile.TemporaryDirectory() as d:
        run = lambda *a: subprocess.run([sys.executable, *map(str, a)], check=True, capture_output=True, text=True).stdout
        run(root / "tests/make_sample.py", f"{d}/T.json", *extra)
        run(root / "scripts/detect_trips.py", f"{d}/T.json", "--year", 2026, "--out", d)
        plan = json.loads(Path(d, "plan.json").read_text(encoding="utf-8")); tracks = Path(d, "tracks.json").read_text()
        names = [t["name"] for t in plan["trips"]]
        assert len(names) == 5, names
        assert [n for n in names if n in want] == [n for n in want if n in names] and len(set(names) & set(want)) >= 4, names
        assert plan["home"]["label"] == "Lisbon", plan["home"]
        assert "38.722, -9.139" not in tracks, "the exact home must not be written out"
        assert any(s["layover"] and "Frankfurt" in s["label"] for s in plan["trips"][4]["stops"]), plan["trips"][4]["stops"]
        assert 20000 < plan["trips"][4]["km"] < 26000, plan["trips"][4]["km"]
        results.append([(t["name"], t["dates"], t["km"]) for t in plan["trips"]])
assert [r[:2] for r in results[0]] == [r[:2] for r in results[1]], results
print("ok:", results[0])
