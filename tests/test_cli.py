import json
import subprocess
import sys


def run(cad, *args):
    return subprocess.run([sys.executable, "-m", "threedm2kb", "--root", str(cad["root"]), *args],
                          text=True, capture_output=True, timeout=30)


def test_config_and_portable_export(cad, tmp_path):
    result = run(cad, "config")
    assert result.returncode == 0, result.stderr
    config = json.loads(result.stdout)["mcpServers"]["3dm2kb"]
    assert config["command"] == sys.executable
    assert config["args"][-1] == str(cad["root"])
    for format, suffix in [("json", ".json"), ("jsonl", ".jsonl"), ("markdown", ".md")]:
        output = tmp_path / ("knowledge" + suffix)
        result = run(cad, "export", cad["path"].name, "--output", str(output), "--format", format)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["chunk_count"] > 0
        if format == "json":
            package = json.loads(output.read_text())
            assert package["total"] == len(package["items"])
            assert package["next_offset"] is None
        previous = output.read_bytes()
        assert run(cad, "export", cad["path"].name, "--output", str(output), "--format", format).returncode == 1
        assert output.read_bytes() == previous
