"""DHA spells a scheme two ways and decides the visit's scheme itself; these are the rules for both."""

from sha_claim.domain.schemes import (
    belongs_to_scheme,
    canonical_scheme,
    is_pomsf_scheme,
    scheme_base,
    scheme_family,
)


def test_canonical_scheme_folds_both_spellings() -> None:
    assert canonical_scheme("Public Officers Medical Scheme Fund") == "POMSF"
    assert canonical_scheme("Universal Health Coverage") == "UHC"
    assert canonical_scheme("POMSF") == "POMSF"
    assert canonical_scheme("shif") == "SHIF"
    assert canonical_scheme("") == "" and canonical_scheme(None) == ""
    # An unknown title is passed through rather than mangled into a wrong code.
    assert canonical_scheme("Some New Fund") == "Some New Fund"


def test_scheme_family_reads_the_code_prefix() -> None:
    assert scheme_family("PMF-12-004") == "POMSF"
    assert scheme_family("SHA-12-001") == "SHA"
    assert scheme_family("SHA-01-SC-01") == "SHA"
    assert scheme_family("weird") == "" and scheme_family(None) == ""


def test_only_the_pomsf_split_is_decidable() -> None:
    """DHA picks UHC vs SHIF itself, so a general code is allowed under either."""
    assert belongs_to_scheme("PMF-12-004", "POMSF")
    assert not belongs_to_scheme("PMF-12-004", "SHIF")
    assert not belongs_to_scheme("SHA-12-001", "POMSF")
    assert belongs_to_scheme("SHA-12-001", "UHC")
    assert belongs_to_scheme("SHA-12-001", "SHIF")
    assert belongs_to_scheme("UNKNOWN-1", "POMSF")  # never guess at an unfamiliar prefix


def test_a_suffixed_pomsf_variant_is_still_pomsf() -> None:
    """DHA: "POMSF has suffixed variants such as `POMSF-047`, so match `POMSF` as a prefix, never as
    exact string equality."

    `canonical_scheme` cannot answer this on its own: `POMSF-047` is neither a known title nor a short
    alphabetic code, so it falls through unchanged and every `== "POMSF"` test fails on it.
    """
    assert canonical_scheme("POMSF-047") == "POMSF-047", "the raw name survives, for display"
    assert scheme_base("POMSF-047") == "POMSF"
    assert is_pomsf_scheme("POMSF-047")
    assert is_pomsf_scheme("pomsf-047")
    assert is_pomsf_scheme("POMSF")
    assert is_pomsf_scheme("Public Officers Medical Scheme Fund")


def test_nothing_else_is_mistaken_for_pomsf() -> None:
    for scheme in ("SHIF", "UHC", "ECCIF", "PHC", "Universal Health Coverage", "", None):
        assert not is_pomsf_scheme(scheme), scheme


def test_a_pomsf_variant_member_is_billed_the_services_they_have() -> None:
    """The cost of the equality test, and the reason this is not cosmetic.

    Read as a general scheme, a `POMSF-047` member was refused every `PMF-*` intervention — the only
    ones their cover pays for — and offered `SHA-*` ones it does not.
    """
    assert belongs_to_scheme("PMF-12-004", "POMSF-047")
    assert not belongs_to_scheme("SHA-12-001", "POMSF-047")
