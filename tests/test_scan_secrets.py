import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import scan_secrets

# Built at runtime so this file itself never contains a token-shaped string.
SAMPLES = {
    "GitHub classic token": "ghp_" + "Ab1" * 12,
    "GitHub fine-grained token": "github_pat_" + "11AB_" * 15,
    "Anthropic API key": "sk-" + "ant-" + "x" * 30,
    "AWS access key": "AKIA" + "ABCDEFGHIJ123456",
    "Private key": "-----BEGIN RSA " + "PRIVATE KEY-----",
    "Assigned GITHUB_TOKEN": "GITHUB_TOKEN=" + "z" * 30,
}


@pytest.mark.parametrize(("name", "sample"), SAMPLES.items())
def test_each_pattern_is_detected(name, sample):
    assert name in scan_secrets.scan_text(f"some text {sample} more")


def test_ordinary_text_is_clean():
    assert scan_secrets.scan_text("GITHUB_TOKEN=\nghp_short token expired") == []
