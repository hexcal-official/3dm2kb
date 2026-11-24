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

    prods = run(cad, "products", cad["path"].name)
    assert prods.returncode == 0, prods.stderr
    assert json.loads(prods.stdout)["product_count"] >= 1

    f_res = run(cad, "facts", cad["path"].name, "--product", "产品")
    assert f_res.returncode == 0, f_res.stderr
    assert json.loads(f_res.stdout)["fact_count"] >= 1

    cmp_res = run(cad, "compare", cad["path"].name, "--layer-path-a", "产品::桌板",
                  "--product-b", "产品")
    assert cmp_res.returncode == 0, cmp_res.stderr
    assert json.loads(cmp_res.stdout)["bboxes_overlap"] is True

    card_out = tmp_path / "product-card.md"
    kb_res = run(cad, "kb-card", cad["path"].name, "--product", "产品", "--output", str(card_out))
    assert kb_res.returncode == 0, kb_res.stderr
    assert card_out.is_file() and "## " in card_out.read_text(encoding="utf-8")
    assert run(cad, "kb-card", cad["path"].name, "--product", "产品", "--output", str(card_out)).returncode == 1
