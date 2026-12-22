"""Pure extraction, TF-IDF scoring, search, diff matching and clustering tests for `quality.fleet_twins_index`."""

import pytest

from quality import fleet_twins_index as idx
from quality.fleet_twins_index import CodeUnit, ExtractedFile, ExtractedFunction, LanguageFamily, Scope

pytestmark = pytest.mark.integration


def py_certificate_source(func_name: str = "write_self_signed_certificate", *, doc: str = "", extra_var: str = "subject") -> bytes:
    docstring = f'    """{doc}"""\n' if doc else ""
    body = (
        f"def {func_name}(target_path, hostname, days=365):\n"
        f"{docstring}"
        "    # generate loopback TLS keypair and X509 certificate\n"
        "    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)\n"
        f"    {extra_var} = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])\n"
        "    builder = x509.CertificateBuilder()\n"
        f"    builder = builder.subject_name({extra_var})\n"
        f"    builder = builder.issuer_name({extra_var})\n"
        "    builder = builder.public_key(private_key.public_key())\n"
        "    builder = builder.serial_number(x509.random_serial_number())\n"
        "    builder = builder.not_valid_before(datetime.now(UTC))\n"
        "    builder = builder.not_valid_after(datetime.now(UTC) + timedelta(days=days))\n"
        "    cert_bytes = builder.sign(private_key, hashes.SHA256()).public_bytes(Encoding.PEM)\n"
        "    key_bytes = private_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())\n"
        "    target_path.write_bytes(cert_bytes + key_bytes)\n"
        "    return target_path\n"
    )
    return body.encode("utf-8")


def ts_account_source(func_name: str = "readSignedInAccount", extra_field: str = "displayName") -> bytes:
    return (
        f"export async function {func_name}(endpoint: string, token: string): Promise<Account | null> {{\n"
        "  // fetch signed in session account from identity provider\n"
        "  if (!endpoint || !token) {\n"
        "    return null;\n"
        "  }\n"
        "  const headers = { Authorization: `Bearer ${token}`, Accept: 'application/json' };\n"
        "  const response = await fetch(`${endpoint}/session/account`, { headers });\n"
        "  if (response.status === 401 || response.status === 403) {\n"
        "    return null;\n"
        "  }\n"
        "  if (!response.ok) {\n"
        "    throw new Error(`account request failed with ${response.status}`);\n"
        "  }\n"
        "  const payload = await response.json();\n"
        f"  const label = payload.{extra_field} ?? payload.email ?? 'anonymous';\n"
        "  return { accountId: payload.sub, label, roles: payload.roles ?? [] };\n"
        "}\n"
    ).encode()


def py_filler_source(topic: str, index: int) -> bytes:
    return (
        f"def handle_{topic}_{index}(record, store, options):\n"
        f"    alpha_{index} = store.fetch_{topic}_{index}(record.key_{index})\n"
        f"    beta_{index} = options.get('mode_{topic}_{index}', 'standard')\n"
        f"    gamma_{index} = [item for item in alpha_{index} if item.flag_{index}]\n"
        f"    delta_{index} = sum(item.weight_{index} for item in gamma_{index})\n"
        f"    epsilon_{index} = store.lookup_{topic}_{index}(beta_{index})\n"
        f"    zeta_{index} = epsilon_{index}.combine_{index}(delta_{index})\n"
        f"    eta_{index} = zeta_{index}.normalize_{index}(record.salt_{index})\n"
        f"    theta_{index} = eta_{index}.serialize_{index}(options)\n"
        f"    iota_{index} = store.persist_{topic}_{index}(theta_{index})\n"
        f"    kappa_{index} = iota_{index}.checksum_{index}()\n"
        f"    return kappa_{index}, delta_{index}\n"
    ).encode()


def unit_from(repo: str, path: str, source: bytes, *, package: str = "app") -> CodeUnit:
    extracted = idx.extract_file(path, source)
    assert not extracted.unread
    assert len(extracted.functions) == 1
    scope = idx.scope_of(path) or Scope.PROD
    return idx.materialize(extracted.functions[0], repo, package, path, scope)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        pytest.param("src/app/auth.py", Scope.PROD, id="python prod"),
        pytest.param("frontend/src/lib/account.ts", Scope.PROD, id="ts prod"),
        pytest.param("frontend/src/App.svelte", Scope.PROD, id="svelte prod"),
        pytest.param("tests/support/server.py", Scope.SUPPORT, id="tests support"),
        pytest.param("tests/e2e/support/helper.ts", Scope.SUPPORT, id="e2e support ts"),
        pytest.param("tests/conftest.py", Scope.SUPPORT, id="conftest"),
        pytest.param("tests/test_auth.py", None, id="regular python test excluded"),
        pytest.param("frontend/src/account.test.ts", None, id="vitest test excluded"),
        pytest.param("styles/main.css", None, id="unsupported css excluded"),
        pytest.param("README.md", None, id="markdown excluded"),
    ],
)
def test_scope_of_splits_prod_support_and_excludes_tests(path, expected):
    assert idx.scope_of(path) is expected


def test_python_extraction_strips_docstrings_and_rejects_stubs_and_low_token_functions():
    source = (
        "def single_line_doc():\n"
        '    """Short doc."""\n'
        "    return 1\n\n"
        "def multi_line_docstring_stub(\n"
        "    first: int, second: str,\n"
        ") -> None:\n"
        '    """Line one.\n'
        "    Line two.\n"
        "    Line three.\n"
        "    Line four.\n"
        "    Line five.\n"
        "    Line six.\n"
        "    Line seven.\n"
        "    Line eight.\n"
        "    Line nine.\n"
        "    Line ten.\n"
        '    """\n'
        "    ...\n\n"
        "def pass_stub():\n"
        "    pass\n\n"
        "def docstring_only():\n"
        '    """Only a docstring."""\n\n'
        "def single_char_low_tokens(a, b):\n"
        "    c = a + b\n"
        "    d = c + a\n"
        "    e = d + b\n"
        "    f = e + c\n"
        "    g = f + d\n"
        "    h = g + e\n"
        "    i = h + f\n"
        "    j = i + g\n"
        "    k = j + h\n"
        "    l = k + i\n"
        "    m = l + j\n"
        "    return m\n\n"
        + py_certificate_source(doc="Multi-line\ndocstring\nhere.").decode("utf-8")
        + "\n"
        + py_certificate_source("write_single_doc_cert", doc="Single line doc.").decode("utf-8")
    ).encode("utf-8")
    extracted = idx.extract_file("src/tls.py", source)
    assert not extracted.unread
    assert [f.symbol for f in extracted.functions] == ["write_self_signed_certificate", "write_single_doc_cert"]
    assert all(f.loc >= idx.MIN_BODY_LINES and f.lang is LanguageFamily.PYTHON for f in extracted.functions)


def test_script_extraction_covers_ts_svelte_filters_short_and_low_token_and_reports_unread():
    svelte = (
        '<script lang="ts">\n'
        "function shortFn() {\n  return 1;\n}\n"
        "function lowTokens(a, b) {\n"
        "  let c = a;\n  let d = b;\n  let e = c;\n  let f = d;\n  let g = e;\n"
        "  let h = f;\n  let i = g;\n  let j = h;\n  let k = i;\n  let l = j;\n  return k + l;\n"
        "}\n"
        + ts_account_source().decode("utf-8")
        + "</script>\n<div>markup</div>\n"
    ).encode("utf-8")
    extracted = idx.extract_file("src/Account.svelte", svelte)
    assert not extracted.unread
    assert [f.symbol for f in extracted.functions] == ["readSignedInAccount"]
    assert extracted.functions[0].lang is LanguageFamily.SCRIPT
    assert idx.extract_file("src/bad.py", b"def broken(:\n").unread is True
    assert idx.extract_file("src/bad.ts", b"\xff\xfe").unread is True
    assert idx.extract_file("styles/a.css", b"body { color: red; }\n") == ExtractedFile(())


def test_find_words_supports_exact_prefix_stem_and_handles_empty_or_unmatched():
    cert = unit_from("org/webauth", "tests/support/tls.py", py_certificate_source(), package="overnightworks-webauth")
    migrate = unit_from("org/skat", "src/migrate.py", py_filler_source("migrate_schema", 1))
    acct = unit_from("org/hopin", "frontend/src/account.ts", ts_account_source())
    corpus = [cert, migrate, acct]

    assert idx.find_words([], ["certificate"]) == []
    assert idx.find_words(corpus, ["a", "the"]) == []
    assert idx.find_words(corpus, ["unmatchedtokenxyz"]) == []

    prefix_hits = idx.find_words(corpus, ["self", "signed", "cert"])
    assert prefix_hits[0].unit == cert
    assert "certificate" in prefix_hits[0].shared

    stem_hits = idx.find_words(corpus, ["migration"])
    assert stem_hits[0].unit == migrate
    assert "migrate" in stem_hits[0].shared

    exact_hits = idx.find_words(corpus, ["key", "certificate", "builder"])
    assert exact_hits[0].unit == cert
    assert exact_hits[0].score > prefix_hits[0].score


def test_find_like_and_diff_units_exclude_self_and_flag_edited_twins():
    cert_a = unit_from("org/a", "src/tls.py", py_certificate_source("make_cert", extra_var="subject"))
    cert_b = unit_from("org/b", "src/cert.py", py_certificate_source("build_cert", extra_var="identity"))
    other = unit_from("org/c", "src/other.py", py_filler_source("billing", 1))
    ts_u = unit_from("org/b", "src/account.ts", ts_account_source())

    assert idx.find_like([cert_a], cert_a) == []
    like_hits = idx.find_like([cert_a, cert_b, other, ts_u], cert_a)
    assert [hit.unit for hit in like_hits] == [cert_b]

    assert idx.diff_units([cert_a, cert_b], []) == idx.DiffResult((), ())
    edited_a = unit_from("org/a", "src/tls.py", py_certificate_source("make_cert", extra_var="owner_subject"))
    new_func = unit_from("org/a", "src/new_tls.py", py_certificate_source("fresh_cert", extra_var="issuer_name"))
    unrelated = CodeUnit(
        "org/a", "app", "src/unrelated.py", "unmatched_fn", 1, 20, 15, LanguageFamily.PYTHON, Scope.PROD,
        (("zebra", 2), ("quartz", 2), ("velvet", 2), ("mango", 2)), (),
    )
    only_ts_changed = unit_from("org/a", "src/only.ts", ts_account_source("fetchAccount"))
    diff = idx.diff_units([cert_a, cert_b, other], [edited_a, new_func, unrelated, only_ts_changed])
    assert {m.changed.symbol for m in diff.matches} == {"make_cert", "fresh_cert"}
    assert [n.changed.symbol for n in diff.edited_twins] == ["make_cert"]
    assert [s.unit for s in diff.edited_twins[0].siblings] == [cert_b]


def test_scan_clusters_separates_prod_and_support_builds_components_and_deterministic_ids():
    prod_a = unit_from("org/a", "src/tls.py", py_certificate_source("make_cert_a"))
    prod_a_same = unit_from("org/a", "src/tls_copy.py", py_certificate_source("make_cert_a2"))
    prod_b = unit_from("org/b", "src/tls.py", py_certificate_source("make_cert_b", extra_var="subject_b"))
    prod_c = unit_from("org/c", "src/tls.py", py_certificate_source("make_cert_c", extra_var="subject_c"))
    support_a = unit_from("org/a", "tests/support/tls.py", py_certificate_source("sup_cert_a"))
    support_b = unit_from("org/b", "tests/support/tls.py", py_certificate_source("sup_cert_b"))
    ts_a = unit_from("org/a", "frontend/src/a.ts", ts_account_source("readAccountA"))
    ts_b = unit_from("org/b", "frontend/src/b.ts", ts_account_source("readAccountB", extra_field="fullName"))
    fillers = [unit_from(f"org/f{i}", f"src/f{i}.py", py_filler_source(f"topic{i}", i)) for i in range(12)]

    all_units = [prod_a, prod_a_same, prod_b, prod_c, support_a, support_b, ts_a, ts_b, *fillers]
    first = idx.scan_clusters(all_units)
    second = idx.scan_clusters(list(reversed(all_units)))
    assert first == second
    assert len(first) == 3
    assert first[0].scope is Scope.PROD
    assert first[0].lang is LanguageFamily.PYTHON
    assert first[0].repos == ("org/a", "org/b", "org/c")
    assert len(first[0].files) == 4
    assert first[0].loosest <= first[0].closest
    assert {c.scope for c in first} == {Scope.PROD, Scope.SUPPORT}
    assert all(len({u.scope for u in c.units}) == 1 for c in first)


def test_scoring_guards_reject_ratio_lex_unigrams_threshold_and_over_df_terms(monkeypatch):
    small = unit_from("org/a", "src/a.py", py_certificate_source("cert_a"))
    long_unit = CodeUnit(
        small.repo, small.package, small.path, "huge", 1, 100, small.loc * 3,
        small.lang, small.scope, small.lex, small.struct,
    )
    assert idx.find_like([long_unit], small) == []

    two_shared = CodeUnit(
        "org/b", "app", "src/b.py", "two_terms", 1, 20, small.loc, LanguageFamily.PYTHON, Scope.PROD,
        (("alpha", 2), ("beta", 2)), small.struct,
    )
    ref_two = CodeUnit(
        "org/a", "app", "src/a.py", "ref_two", 1, 20, small.loc, LanguageFamily.PYTHON, Scope.PROD,
        (("alpha", 2), ("beta", 2)), small.struct,
    )
    assert idx.find_like([two_shared], ref_two) == []
    assert idx.scan_clusters([two_shared, ref_two]) == []

    one_shared_a = CodeUnit("org/a", "app", "src/x.py", "one_a", 1, 20, 15, LanguageFamily.PYTHON, Scope.PROD, (("solo", 2), ("uniq_a", 2)), ())
    one_shared_b = CodeUnit("org/b", "app", "src/y.py", "one_b", 1, 20, 15, LanguageFamily.PYTHON, Scope.PROD, (("solo", 2), ("uniq_b", 2)), ())
    assert idx.scan_clusters([one_shared_a, one_shared_b]) == []

    low_struct = CodeUnit(
        "org/b", "app", "src/b.py", "low_struct", 1, 20, small.loc, LanguageFamily.PYTHON, Scope.PROD,
        (("one", 1), ("two", 1), ("three", 1), ("extra", 2)), (("If|Return", 1),),
    )
    extra_holder = CodeUnit(
        "org/c", "app", "src/c.py", "extra_holder", 1, 20, small.loc, LanguageFamily.PYTHON, Scope.PROD,
        (("extra", 2), ("other", 2)), (),
    )
    ref_struct = CodeUnit(
        "org/a", "app", "src/a.py", "ref_struct", 1, 20, small.loc, LanguageFamily.PYTHON, Scope.PROD,
        (("one", 1), ("two", 1), ("three", 1), ("other", 2)), (("While|Break", 1),),
    )
    assert idx.find_like([low_struct, extra_holder], ref_struct) == []

    monkeypatch.setattr(idx, "MAX_POSTING_LENGTH", 1)
    assert idx.scan_clusters([small, unit_from("org/b", "src/b.py", py_certificate_source("cert_b"))]) == []


def test_extracted_cache_encoding_roundtrips_and_rejects_malformed_payloads():
    fn = ExtractedFunction("f", 1, 15, 12, LanguageFamily.PYTHON, (("cert", 2),), (("Call|Name", 1),), "a" * 64)
    entry = ExtractedFile((fn,), unread=False)
    assert idx.decode_extracted(idx.encode_extracted(entry)) == entry
    for bad in [
        "not a dict",
        {"unread": "yes", "units": []},
        {"unread": False, "units": ["not a dict"]},
        {"unread": False, "units": [{"symbol": "f"}]},
        {
            "unread": False,
            "units": [{"symbol": "f", "start_line": 1, "end_line": 15, "loc": 12, "lang": "py", "lex": [], "struct": []}],
        },
    ]:
        assert idx.decode_extracted(bad) is None


def test_python_lex_uses_ast_names_only_weights_name_2x_and_handles_non_ascii_docstrings():
    source = (
        "def unique_certificate_title(target_path, hostname, **extra_kwargs):\n"
        '    """Zertifikat für Gerät."""; marker_after_umlaut = target_path.parent\n'
        '    prose_note = "prose_string_only_token ignored_literal_word"\n'
        "    private_key = rsa.generate_private_key(named_exponent=65537, **extra_kwargs)  # trailing_comment_only_token\n"
        "    def nested_helper_token():\n"
        "        return marker_after_umlaut\n"
        "    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])\n"
        "    builder = x509.CertificateBuilder()\n"
        "    builder = builder.subject_name(subject)\n"
        "    builder = builder.issuer_name(subject)\n"
        "    builder = builder.public_key(private_key.public_key())\n"
        "    builder = builder.serial_number(x509.random_serial_number())\n"
        "    cert_bytes = builder.sign(private_key, hashes.SHA256()).public_bytes(Encoding.PEM)\n"
        "    target_path.write_bytes(cert_bytes)\n"
        "    return nested_helper_token(), prose_note\n\n"
        "def prose_only_low_ast_tokens(a, b):\n"
        '    c = "alpha beta gamma delta epsilon zeta eta theta"  # iota kappa lambda\n'
        '    d = "mu nu xi omicron pi rho sigma tau upsilon"  # phi chi psi omega\n'
        "    e = a + b\n"
        "    f = e + a\n"
        "    g = f + b\n"
        "    h = g + e\n"
        "    i = h + f\n"
        "    j = i + g\n"
        "    k = j + h\n"
        "    l = k + i\n"
        "    m = l + j\n"
        "    return c, d, m\n\n"
        + py_certificate_source("multi_umlaut_doc", doc="Zeile eins für äöüß.\nZeile zwei über Gerät.").decode("utf-8")
    ).encode("utf-8")
    extracted = idx.extract_file("src/lex_check.py", source)
    assert not extracted.unread
    assert [f.symbol for f in extracted.functions] == ["unique_certificate_title", "multi_umlaut_doc"]
    lex_counts = dict(extracted.functions[0].lex)
    assert lex_counts["unique"] == 2
    assert lex_counts["title"] == 2
    assert {"marker", "umlaut", "named", "exponent", "nested", "helper"}.issubset(lex_counts)
    assert {"prose_string_only_token", "ignored", "literal", "trailing", "comment"}.isdisjoint(lex_counts)


def test_case_insensitive_repo_identity_excludes_self_in_diff_like_and_scan():
    cert_lower = unit_from("overnightworks/alpha", "src/tls.py", py_certificate_source("make_cert", extra_var="subject"))
    cert_upper = unit_from("OvernightWorks/alpha", "src/tls.py", py_certificate_source("make_cert", extra_var="owner_subject"))
    cert_same_repo_copy = unit_from("overnightworks/alpha", "src/tls_copy.py", py_certificate_source("make_cert_copy"))
    cert_beta = unit_from("overnightworks/beta", "src/cert.py", py_certificate_source("build_cert", extra_var="identity"))

    assert [hit.unit for hit in idx.find_like([cert_lower, cert_beta], cert_upper)] == [cert_beta]
    diff = idx.diff_units([cert_lower, cert_same_repo_copy], [cert_upper])
    assert [hit.unit for hit in diff.matches[0].hits] == [cert_same_repo_copy]
    assert diff.edited_twins == ()
    assert idx.scan_clusters([cert_lower, cert_upper, cert_same_repo_copy]) == []
