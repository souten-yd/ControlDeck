"""資料の URL の正規化（app.workflows.source_url.canonical_url）。

目的と根拠: 文献の台帳（reference_registry）とディープリサーチに同じ正規化が 2 つあった（2026-12-01 の重複の点検）。
1 つにまとめた。台帳の重複の鍵はこの結果のハッシュで保存済みなので、台帳の結果は前と 1 文字も変えない
（下の値は、まとめる前の台帳の関数の出力）。ディープリサーチでは scheme の無い値の末尾の / も落ちるようになった。
"""
import pytest

from app.workflows import deep_research, reference_registry
from app.workflows.source_url import canonical_url


@pytest.mark.parametrize("raw, expected", [
    ("HTTPS://Example.COM/a/b/?q=1#frag", "https://example.com/a/b?q=1"),
    ("https://x.org", "https://x.org/"),
    ("  http://A.b/c  ", "http://a.b/c"),
    ("foo/", "foo"),
    ("arxiv:2401.1", "arxiv:2401.1"),
    ("", ""),
    ("http://[::1", "http://[::1"),
    ("doi.org/10.1/X/", "doi.org/10.1/X"),
])
def test_same_result_as_the_registry_had(raw, expected):
    assert canonical_url(raw) == expected


def test_both_callers_use_the_one_function():
    assert reference_registry.canonical_url is canonical_url
    assert deep_research.canonical_url is canonical_url
    assert not hasattr(reference_registry, "_canonical_url")
    assert not hasattr(deep_research, "_canonical_url")
